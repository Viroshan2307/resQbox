"""Ground station logic: validate, de-duplicate, store, dispatch, confirm, escalate.

Transport-agnostic: `ingest(raw, path)` is called by the satellite terminal
(UDP from the simulator), by the HTTP relay endpoint (volunteer store-and-
forward) and by a LoRa gateway. `send_downlink` is injected so tests can run
without sockets.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Awaitable, Callable

from .. import config
from ..log import Log
from ..protocol import (Ack, AckStatus, FlashAlert, FullReport, IntegrityError, PacketType,
                        decode, demo_key, peek_header, flag_names)
from . import dispatch
from .store import Store

log = Log("GROUND-STN", "green")

MAX_FUTURE_S = 300          # packet timestamps further ahead than this are rejected
MAX_AGE_S = 24 * 3600       # store-and-forward copies older than a day are rejected


class GroundStation:
    def __init__(self, store: Store, timers: config.Timers,
                 send_downlink: Callable[[bytes], None] | None = None,
                 clock: Callable[[], float] = time.time, seed: bool = True):
        self.db = store
        self.timers = timers
        self.send_downlink = send_downlink or (lambda raw: None)
        self.clock = clock
        self.listeners: set[Callable[[], Awaitable[None] | None]] = set()
        self.keys: dict[int, bytes] = {}
        self.pending_reports: dict[tuple[int, int], dict] = {}
        self.loop: asyncio.AbstractEventLoop | None = None
        # Optional hook (used by the interactive world): plan the ambulance for an alert.
        # Called as planner(alert_dict) -> {"base", "road_km", "eta_min", "hospital"?}.
        self.ambulance_planner: Callable[[dict], dict] | None = None
        if seed:
            self._seed()

    # ---------------------------------------------------------------- setup
    def _seed(self):
        for dev, label, vehicle in config.DEVICES:
            self.register_device(dev, label, vehicle)
        for vid, name, kind, lat, lon in config.VOLUNTEERS:
            self.db.x("INSERT OR IGNORE INTO volunteers(id,name,kind,lat,lon,last_seen) VALUES (?,?,?,?,?,NULL)",
                      vid, name, kind, lat, lon)
            self.keys[vid] = demo_key(vid)

    def register_volunteer(self, vid: int, name: str, kind: str, lat: float, lon: float, key: bytes | None = None):
        self.db.x("INSERT OR REPLACE INTO volunteers(id,name,kind,lat,lon,last_seen) VALUES (?,?,?,?,?,NULL)",
                  vid, name, kind, lat, lon)
        self.keys[vid] = key or demo_key(vid)

    def register_device(self, dev: int, label: str, vehicle: str, key: bytes | None = None):
        self.db.x("INSERT OR REPLACE INTO devices(id,label,vehicle) VALUES (?,?,?)", dev, label, vehicle)
        self.keys[dev] = key or demo_key(dev)

    def changed(self):
        for cb in list(self.listeners):
            try:
                asyncio.get_running_loop()
                in_loop = True
            except RuntimeError:
                in_loop = False
            if in_loop:
                r = cb()
                if asyncio.iscoroutine(r):
                    asyncio.ensure_future(r)
            elif self.loop is not None:   # called from a worker thread
                self.loop.call_soon_threadsafe(lambda cb=cb: asyncio.ensure_future(cb()) if asyncio.iscoroutinefunction(cb) else cb())

    # ---------------------------------------------------------------- ingest
    def reject(self, raw: bytes, path: str, reason: str):
        self.db.x("INSERT INTO rejected(ts,path,reason,hex) VALUES (?,?,?,?)", self.clock(), path, reason, raw.hex())
        self.db.event(None, "rejected", f"Rejected packet via {path}: {reason}")
        log.bad(f"REJECTED via {path}: {reason}")
        self.changed()
        return {"ok": False, "reason": reason}

    def ingest(self, raw: bytes, path: str) -> dict:
        """Handle one raw packet that arrived over `path` (satellite | relay | gateway)."""
        try:
            ptype, dev, msg, ts = peek_header(raw)
        except Exception as e:
            return self.reject(raw, path, f"malformed: {e}")
        key = self.keys.get(dev)
        if key is None:
            return self.reject(raw, path, f"unknown device {dev:08X}")
        try:
            pkt = decode(raw, key)
        except IntegrityError:
            return self.reject(raw, path, f"bad integrity tag (claims device {dev:08X})")
        except ValueError as e:
            return self.reject(raw, path, f"malformed: {e}")
        now = self.clock()
        if ts > now + MAX_FUTURE_S:
            return self.reject(raw, path, f"timestamp {ts - now:.0f}s in the future")
        if ts < now - MAX_AGE_S:
            return self.reject(raw, path, "stale (older than 24 h)")

        if isinstance(pkt, FlashAlert):
            res = self._on_alert(pkt, path, now)
        elif isinstance(pkt, FullReport):
            res = self._on_report(pkt, path, now)
        else:
            res = self._on_volunteer_ack(pkt, path, now)
        self.changed()
        return res

    def _reception(self, alert_id, ptype, path, retry, now, dup):
        self.db.x("INSERT INTO receptions(alert_id,ptype,path,retry,received_at,duplicate) VALUES (?,?,?,?,?,?)",
                  alert_id, ptype, path, retry, now, int(dup))

    def _on_alert(self, a: FlashAlert, path: str, now: float) -> dict:
        existing = self.db.alert_by_key(a.device_id, a.msg_id)
        if existing:
            self._reception(existing["id"], "alert", path, a.retry, now, True)
            self.db.update_alert(existing["id"], last_copy_at=now)
            self.db.event(existing["id"], "duplicate",
                          f"Duplicate copy via {path} (retry {a.retry}) merged, not a new crash")
            log.info(f"alert #{existing['id']} duplicate via {path} retry={a.retry}")
            # The box is still resending, so it has not heard our confirmation: send it again.
            if path == "satellite" or existing["acks_sent"] == 0:
                self._confirm(existing)
            return {"ok": True, "alert_id": existing["id"], "duplicate": True,
                    **self._relay_confirmation(existing["id"], path)}

        flags = flag_names(a.flags)
        cur = self.db.x(
            "INSERT INTO alerts(device_id,msg_id,crash_time,lat,lon,flags,first_seen,first_path,last_copy_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)", a.device_id, a.msg_id, a.time, a.lat, a.lon, json.dumps(flags), now, path, now)
        aid = cur.lastrowid
        self._reception(aid, "alert", path, a.retry, now, False)
        dev = self.db.one("SELECT * FROM devices WHERE id=?", a.device_id)
        self.db.event(aid, "alert", f"CRASH ALERT from {dev['label']} via {path}: {', '.join(flags)} "
                                    f"at {a.lat:.5f}, {a.lon:.5f} ({now - a.time:.0f}s after it was sent)")
        log.good(f"NEW ALERT #{aid} from {a.device_id:08X} via {path} at {a.lat:.5f},{a.lon:.5f} flags={flags}")

        report = self.pending_reports.pop((a.device_id, a.msg_id), None)
        if report:
            self.db.update_alert(aid, report=report)
            self.db.event(aid, "report", "Full report had arrived just before the alert; attached")
        self._dispatch(aid, report)
        return {"ok": True, "alert_id": aid, "duplicate": False, **self._relay_confirmation(aid, path)}

    def _dispatch(self, aid: int, report: dict | None):
        alert = self.db.alert(aid)
        alert["flags"] = json.loads(alert["flags"])
        sev = dispatch.severity(report, alert["flags"])
        alert.update(severity=sev)
        hospital = None
        if self.ambulance_planner:
            plan = self.ambulance_planner(alert)
            base, road_km, eta, hospital = plan["base"], plan["road_km"], plan["eta_min"], plan.get("hospital")
        else:
            base, road_km, eta = dispatch.nearest_ambulance(alert["lat"], alert["lon"])
        now = self.clock()
        self.db.update_alert(aid, eta_min=eta, ambulance_base=base, severity=sev, dispatched_at=now)
        alert.update(severity=sev)
        for svc in ("112", "108", "1033"):
            self.mock_handoff(aid, svc, dispatch.handoff_payload(svc, alert, report, eta, base))
        self.db.event(aid, "dispatch", f"Ambulance dispatched (mock) from {base}, {road_km} km by road, ETA {eta} min"
                                       + (f"; receiving hospital: {hospital}" if hospital else ""))
        self._confirm(self.db.alert(aid))
        # Notify the nearest volunteer straight away; escalation handles the rest.
        self._notify_next_volunteer(aid)

    def mock_handoff(self, aid: int, service: str, payload: dict):
        self.db.x("INSERT INTO handoffs(alert_id,service,ts,payload) VALUES (?,?,?,?)",
                  aid, service, self.clock(), json.dumps(payload))
        self.db.event(aid, "handoff", f"Handed off to {service} ({dispatch.SERVICES[service]}) [MOCK]")
        log.info(f"MOCK hand-off -> {service}: alert #{aid}")

    def _ack_bytes(self, alert: dict) -> bytes:
        ack = Ack(alert["device_id"], alert["msg_id"], int(self.clock()), AckStatus.DISPATCHED,
                  eta_min=alert["eta_min"] or 0, responder_id=0)
        return ack.encode(self.keys[alert["device_id"]])

    def _relay_confirmation(self, aid: int, path: str) -> dict:
        """For copies that came over the ground (volunteer relay or LoRa gateway), hand the
        carrier the station-signed confirmation. The carrier broadcasts it over LoRa, so the
        car gets it even when its satellite path is blocked. The carrier cannot forge or alter
        it: it is signed with the crashed box's own key."""
        if not (path.startswith("relay") or path.startswith("gateway") or path.startswith("wifi")):
            return {}
        alert = self.db.alert(aid)
        if path.startswith("wifi"):
            # a box that reached us directly (Wi-Fi / mobile data): the confirmation goes back in the reply
            note = (f"Confirmation returned to the box in the reply to its {path.split(':')[0]} upload "
                    f"(\"received, ambulance dispatched, ETA {alert['eta_min']} min\")")
            if not self.db.one("SELECT id FROM events WHERE alert_id=? AND kind='ack' AND text=?", aid, note):
                self.db.event(aid, "ack", note)
            return {"ack_hex": self._ack_bytes(alert).hex()}
        carriers = {e["text"] for e in self.db.all("SELECT text FROM events WHERE alert_id=? AND kind='ack'", aid)}
        note = (f"Confirmation handed to {path} to broadcast back to the vehicle over LoRa "
                f"(\"received, ambulance dispatched, ETA {alert['eta_min']} min\")")
        if note not in carriers:
            self.db.event(aid, "ack", note)
        return {"ack_hex": self._ack_bytes(alert).hex()}

    def _confirm(self, alert: dict):
        self.send_downlink(self._ack_bytes(alert))
        self.db.update_alert(alert["id"], acks_sent=(alert["acks_sent"] or 0) + 1)
        self.db.event(alert["id"], "ack", f"Confirmation sent to the vehicle over satellite "
                                          f"(\"received, ambulance dispatched, ETA {alert['eta_min']} min\")")

    def _on_report(self, r: FullReport, path: str, now: float) -> dict:
        rep = r.to_dict()
        existing = self.db.alert_by_key(r.device_id, r.msg_id)
        if not existing:
            self.pending_reports[(r.device_id, r.msg_id)] = rep
            log.info(f"report for {r.device_id:08X}/{r.msg_id} arrived before its alert, held")
            return {"ok": True, "held": True}
        self._reception(existing["id"], "report", path, r.retry, now, existing["report"] is not None)
        if existing["report"] is None:
            flags = json.loads(existing["flags"])
            sev = dispatch.severity(rep, flags)
            self.db.update_alert(existing["id"], report=rep, severity=sev)
            self.db.event(existing["id"], "report",
                          f"Full report via {path}: {rep['peak_g']:.1f} g peak, {rep['speed_before_kmh']:.0f} km/h before, "
                          f"tilt {rep['tilt_deg']}°, {rep['vehicle_type']}, {rep['occupants']} occupant(s)"
                          f"{', HAZARDOUS CARGO' if rep['hazardous_cargo'] else ''}. Severity hint: {sev}")
            alert = self.db.alert(existing["id"])
            alert["flags"] = flags
            self.mock_handoff(existing["id"], "108", dispatch.handoff_payload(
                "108", alert, rep, alert["eta_min"], alert["ambulance_base"]) | {"update": "full report"})
        return {"ok": True, "alert_id": existing["id"]}

    def _on_volunteer_ack(self, ack: Ack, path: str, now: float) -> dict:
        # A volunteer node's Accept, signed with the volunteer's own key, carried here
        # by store-and-forward. header.device_id is the VOLUNTEER; the crash it accepted
        # is identified by (responder_id = crashed box id, msg_id).
        vol = self.db.one("SELECT * FROM volunteers WHERE id=?", ack.device_id)
        alert = self.db.alert_by_key(ack.responder_id, ack.msg_id)
        if not vol or ack.status != AckStatus.VOLUNTEER_ACCEPTED:
            return {"ok": True, "ignored": True}
        if not alert:
            return {"ok": True, "ignored": True, "reason": "unknown alert"}
        return self.volunteer_accepted(alert["id"], vol["id"], f"{path} (signed Accept from the volunteer node)",
                                       accepted_at=ack.time)

    def volunteer_accepted(self, aid: int, vid: int, how: str, accepted_at: float | None = None) -> dict:
        alert = self.db.alert(aid)
        vol = self.db.one("SELECT * FROM volunteers WHERE id=?", vid)
        if alert["volunteer_id"]:
            if alert["volunteer_id"] != vid:
                self.db.event(aid, "volunteer", f"{vol['name']} also accepted; told to stand by")
            return {"ok": True, "alert_id": aid, "already": True}
        self.db.update_alert(aid, volunteer_id=vid, accepted_at=accepted_at or self.clock(), accepted_path=how)
        d = dispatch.rank_volunteers([vol], alert["lat"], alert["lon"])[0]["distance_km"]
        self.db.event(aid, "volunteer", f"Volunteer {vol['name']} ACCEPTED ({d} km away), via {how}")
        log.good(f"alert #{aid}: volunteer {vol['name']} accepted via {how}")
        self.changed()
        return {"ok": True, "alert_id": aid}

    # ------------------------------------------------------------ escalation
    def _notify_next_volunteer(self, aid: int) -> bool:
        alert = self.db.alert(aid)
        notified = json.loads(alert["notified"] or "[]")
        ranked = dispatch.rank_volunteers(self.db.all("SELECT * FROM volunteers"), alert["lat"], alert["lon"])
        for v in ranked:
            if v["id"] not in notified:
                notified.append(v["id"])
                self.db.update_alert(aid, notified=notified)
                self.db.event(aid, "notify", f"Notified volunteer #{len(notified)}: {v['name']}, "
                                             f"{v['distance_km']} km {v['compass']} of the crash (mock app push / SMS)")
                return True
        return False

    def tick(self):
        """Run escalation timers. Called every second."""
        now = self.clock()
        t = self.timers
        changed = False
        for a in self.db.all("SELECT * FROM alerts WHERE resolved_at IS NULL"):
            age = now - a["first_seen"]
            if a["volunteer_id"] is None:
                n = len(json.loads(a["notified"] or "[]"))
                ranked_total = self.db.one("SELECT COUNT(*) AS n FROM volunteers")["n"]
                if age >= n * t.next_volunteer_s and 0 < n < ranked_total:
                    self.db.event(a["id"], "escalate",
                                  f"No volunteer accepted in {t.next_volunteer_s:g}s, moving down the list")
                    self._notify_next_volunteer(a["id"])
                    changed = True
            if a["escalated_at"] is None and a["volunteer_id"] is None and age >= t.dispatcher_flag_s:
                self.db.update_alert(a["id"], escalated_at=now)
                self.db.event(a["id"], "escalate",
                              f"FLAGGED TO HUMAN DISPATCHER: no volunteer has accepted after {t.dispatcher_flag_s:g}s")
                log.bad(f"alert #{a['id']} flagged to human dispatcher")
                changed = True
        if changed:
            self.changed()

    def resolve(self, aid: int, note: str = "Closed by dispatcher"):
        self.db.update_alert(aid, resolved_at=self.clock())
        self.db.event(aid, "resolved", note)
        self.changed()

    # -------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        alerts = []
        vols = self.db.all("SELECT * FROM volunteers")
        for a in self.db.all("SELECT * FROM alerts ORDER BY id DESC LIMIT 50"):
            a["flags"] = json.loads(a["flags"])
            a["notified"] = json.loads(a["notified"] or "[]")
            a["report"] = json.loads(a["report"]) if a["report"] else None
            a["device_id_hex"] = f"{a['device_id']:08X}"
            dev = self.db.one("SELECT * FROM devices WHERE id=?", a["device_id"])
            a["device_label"] = dev["label"] if dev else "?"
            a["events"] = self.db.all("SELECT ts,kind,text FROM events WHERE alert_id=? ORDER BY id", a["id"])
            a["receptions"] = self.db.all("SELECT ptype,path,retry,received_at,duplicate FROM receptions "
                                          "WHERE alert_id=? ORDER BY id", a["id"])
            a["handoffs"] = [dict(h, payload=json.loads(h["payload"])) for h in
                             self.db.all("SELECT service,ts,payload FROM handoffs WHERE alert_id=? ORDER BY id", a["id"])]
            a["ranked_volunteers"] = dispatch.rank_volunteers(vols, a["lat"], a["lon"])
            alerts.append(a)
        return {
            "now": self.clock(),
            "alerts": alerts,
            "volunteers": vols,
            "ambulance_bases": [{"name": n, "lat": la, "lon": lo} for n, la, lo in config.AMBULANCE_BASES],
            "rejected": self.db.all("SELECT * FROM rejected ORDER BY id DESC LIMIT 20"),
            "system_events": self.db.all("SELECT ts,kind,text FROM events WHERE alert_id IS NULL ORDER BY id DESC LIMIT 20"),
            "timers": self.timers.__dict__,
        }
