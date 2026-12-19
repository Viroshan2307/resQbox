"""The simulation engine: one deterministic step function driving vehicles, crashes,
the LoRa channel, the satellite link, store-and-forward and ambulances, with the
real ground-station logic (GroundStation.ingest) in the loop.

Two clocks:
  * protocol time (cancel window, retries, satellite delay) runs in REAL seconds;
  * movement on the map is sped up by `speedup` so a 15-minute ambulance drive
    takes about a minute on screen. All ETAs are given in real-world minutes.
"""
from __future__ import annotations

import heapq
import itertools
import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import config
from ..detection import CrashDetector
from ..geo import bearing_deg, compass, distance_km
from ..ground_station import dispatch
from ..ground_station.core import GroundStation
from ..ground_station.store import Store
from ..lora_air import time_on_air
from ..protocol import (explain, Ack, AckStatus, CrashFlags, FlashAlert, FullReport, IntegrityError, PacketType,
                        VehicleType, decode, demo_key, flag_names, peek_header)
from ..satsim import SatChannel
from ..sensors import frontal_crash, pothole, rollover, two_wheeler_fall
from . import region
from .roads import DeadZone, Pos, RoadNetwork, Route, zone_along

CELL_LATENCY_S = 1.0          # alert over mobile data when there IS coverage
UPLOAD_LATENCY_S = 1.0        # store-and-forward upload once a vehicle reaches coverage
CONFIRM_REPEAT_S = 5.0        # carriers rebroadcast the station's confirmation this often...
CONFIRM_REPEAT_FOR_S = 120.0  # ...for this long
ANSWER_RESEND_S = 4.0         # a vehicle carrying the confirmation answers the box's resends at most this often
POPUP_TIMEOUT_S = 60.0
MAX_RETRIES = 60
AMBULANCE_KMH = 40.0          # average on a hill road (assumption), used for ETA and movement
SCENE_MIN = 10.0              # on-scene time before leaving for hospital (assumption)

# "Without resQbox" baseline, minutes. ASSUMPTIONS, shown on screen; replace with local data.
BASELINE_DISCOVERY_MIN = 15.0  # until a passer-by finds a crash on a quiet hill road
BASELINE_DRIVE_KMH = 40.0      # that passer-by drives to the nearest mobile signal
BASELINE_CALL_MIN = 3.0        # getting through to 108 and explaining the location

# Typical ground-level vehicle-to-vehicle LoRa range (433 MHz, small antennas). Ballparks,
# not guarantees: real range depends on antennas, height, spreading factor and terrain.
TERRAIN_RANGE_KM = {"hilly": 2.0, "mixed": 5.0, "open": 10.0}
ZONE_SIZES = {"small": 0.5, "medium": 0.75, "large": 1.0, "very_large": 1.3}
RELAY_HOLDOFF_S = 15.0        # a vehicle re-relays the same message at most this often
MAX_HOPS_DEFAULT = 3

CRASH_TYPES = {
    "impact": "Impact (frontal collision)",
    "rollover": "Rollover",
    "sudden_stop": "Sudden stop (hits a barrier)",
    "two_wheeler_fall": "Two-wheeler fall",
    "manual_sos": "Manual SOS button",
    "pothole": "Pothole (not a crash: detector test)",
}
VEHICLE_TYPE = {"car": VehicleType.CAR, "bus": VehicleType.BUS, "truck": VehicleType.TRUCK,
                "two_wheeler": VehicleType.TWO_WHEELER}
ROADS_CACHE = Path(__file__).parent / "roads_cache.json"

# Black boxes running the REAL ESP32 firmware (firmware/wokwi), e.g. in the Wokwi simulator.
# They post their signed packets over Wi-Fi to /api/device/uplink; the sim shows them on the
# map. Demo keys (protocol.demo_key), same as every other prototype device.
HW_DEVICES = {0xB0C5F001: "Wokwi black box (ESP32 firmware)"}
HW_CRASH_TYPE = "hardware"
BOARD_FIRST, BOARD_LAST = 0x5E000000, 0x5EFFFFFF   # ids of firmware volunteer units (Wokwi / ESP32)
MAX_BOARDS = 8
BOARD_DRIVE_KMH = 35.0     # a parked Wokwi unit's car drives at this speed when you press Drive on
BOARD_ASLEEP_S = 25.0     # a unit silent this long: its Wokwi tab is probably in the background
HW_LINK_S = 10.0          # the box counts as fitted in your car while it read the map GPS this recently


@dataclass
class Vehicle:
    id: int
    name: str
    kind: str
    pos: Pos
    direction: int
    speed_kmh: float
    is_user: bool = False
    state: str = "driving"          # driving | crashed | responding | on_scene
    path: list = field(default_factory=list)       # remaining (route, s_from, s_to) when responding
    carry: dict = field(default_factory=dict)      # (dev, msg) -> [raw packets] for store and forward
    uploaded: set = field(default_factory=set)
    confirmations: dict = field(default_factory=dict)   # (dev, msg) -> (ack raw, until_t, next_t)
    acks: dict = field(default_factory=dict)            # (dev, msg) -> [station confirmation, last answered t]
    lat: float = 0.0
    lon: float = 0.0
    heading: float = 0.0
    in_network: bool = True
    relayed: dict = field(default_factory=dict)        # message key -> last relay time
    relays_done: int = 0
    held: bool = False              # user parked it here with "Hold my car" (it stays put)
    board: bool = False             # a real firmware volunteer unit (Wokwi / ESP32) on the shared air
    board_km: float = 1.0           # a unit stays parked this far from your ★ car (its RQ_START_KM) ...
    board_follow: bool = True       # ... until you drag it somewhere yourself
    board_anchor: tuple | None = None   # where your car was when the unit was last parked near it
    board_name: str = ""            # RQ_UNIT_NAME from the unit's config.h, e.g. "Volunteer 1"


@dataclass
class Session:
    """One crash, as seen by the crashed vehicle's black box."""
    id: int
    vehicle_id: int
    device: int
    crash_type: str
    t_crash: float
    lat: float
    lon: float
    pos: Pos
    in_network: bool
    flags: int = 0
    peak_g: float = 0.0
    tilt: float = 0.0
    speed_before: float = 0.0
    detect_ms: int = 0
    state: str = "countdown"        # not_detected | countdown | cancelled | sending | confirmed | gave_up
    window_end: float = 0.0
    msg_id: int = 0
    retries: int = 0
    next_tx: float = 0.0
    t_sent: float | None = None
    t_station: float | None = None
    t_confirmed: float | None = None
    confirmed_via: str | None = None
    uploaded_by: str | None = None
    last_alert: bytes = b""             # exact bytes of the latest transmission (for the packet viewer)
    last_report: bytes = b""
    ack_raw: bytes = b""
    tx_log: list = field(default_factory=list)   # (t, retry, path, satellite fate) per transmission      # vehicle that carried the alert out and uploaded it over mobile network
    eta_min: int | None = None
    volunteers: list = field(default_factory=list)
    log: list = field(default_factory=list)
    alert_id: int | None = None
    baseline: dict = field(default_factory=dict)
    lora_off: bool = False          # the crashed box's LoRa radio is dead (antenna destroyed)
    hardware: bool = False          # a real firmware box (Wokwi/ESP32) sending over Wi-Fi: it runs its own
                                    # countdown and retries, the sim only shows it and relays its bytes


@dataclass
class Popup:
    vehicle_id: int
    session_id: int
    distance_km: float
    bearing: float
    created: float
    state: str = "pending"          # pending | accepted | declined | standby | no_answer
    hops: int = 0                   # 0 = heard the crashed box directly


@dataclass
class Ambulance:
    id: int
    base: str
    session_id: int
    segs: list                      # path to the scene
    hospital: str
    hospital_segs: list
    total_km: float
    hospital_km: float
    state: str = "to_scene"         # to_scene | on_scene | to_hospital | at_hospital
    done_km: float = 0.0
    scene_until: float = 0.0
    lat: float = 0.0
    lon: float = 0.0
    t_dispatch: float = 0.0


class World:
    def __init__(self, profile: str = "demo", seed: int | None = None, clock=time.time,
                 routes: dict[str, list] | None = None, use_cache: bool = True):
        self.profile = profile
        self.timers = config.TIMERS[profile]
        self.rng = random.Random(seed)
        self.clock = clock
        self.speedup = 15.0
        self.terrain = "mixed"
        self.lora_range_km = TERRAIN_RANGE_KM[self.terrain]
        self.max_hops = MAX_HOPS_DEFAULT
        self.zone_size = "medium"
        self.lora_sf = 9
        self.lora_loss = 0.02
        self.sat = SatChannel(loss=0.1, delay_min=3.0, delay_max=8.0, rng=random.Random(seed))
        self.sat_stats = {"up_sent": 0, "up_lost": 0, "down_sent": 0, "down_lost": 0, "waited_for_pass": 0}
        self.hw_push = None           # callable(raw ack): delivers a confirmation to a real firmware box
        self.air_push = None          # callable(node id or None for the crash box, text): the shared air
        self.hw_air = False           # the crash box has its own LoRa radio on the air (newer firmware)
        self.board_seen: dict[int, float] = {}   # unit id -> wall time of its last MQTT message
        self.hw_gps_t = None          # when the box last read its GPS from your car (None = never)
        self.road_source = "approximate (offline)"
        pts = routes
        if pts is None and use_cache and ROADS_CACHE.exists():
            try:
                pts = {k: [tuple(p) for p in v] for k, v in json.loads(ROADS_CACHE.read_text()).items()}
                self.road_source = "OpenStreetMap via OSRM (cached)"
            except (ValueError, OSError):
                pts = None
        self._build(pts or region.fallback_routes())
        self.reset()

    # ------------------------------------------------------------ setup
    def _build(self, pts: dict[str, list]):
        self.net = RoadNetwork([Route(rid, region.ROUTE_WAYPOINTS[rid][0], [tuple(p) for p in pts[rid]])
                                for rid in region.ROUTE_WAYPOINTS])
        self._build_zones()
        self.bases = [(n, self.net.locate(*p)) for n, p in region.AMBULANCE_BASES]
        self.hospitals = [(n, self.net.locate(*p), trauma) for n, p, trauma in region.HOSPITALS]

    def _build_zones(self):
        k = ZONE_SIZES[getattr(self, "zone_size", "medium")]
        self.zones = []
        for name, rid, f0, f1 in region.DEAD_ZONES:
            c, h = (f0 + f1) / 2, (f1 - f0) / 2 * k
            self.zones.append(zone_along(self.net.routes[rid], name, max(0.0, c - h), min(1.0, c + h),
                                         margin_km=max(0.4, 1.0 * k)))

    def set_zone_size(self, size: str):
        if size not in ZONE_SIZES:
            raise ValueError("size must be one of " + ", ".join(ZONE_SIZES))
        self.zone_size = size
        self._build_zones()
        if hasattr(self, "vehicles"):
            self._update_vehicle_geo()

    def set_terrain(self, terrain: str):
        if terrain not in TERRAIN_RANGE_KM:
            raise ValueError("terrain must be one of " + ", ".join(TERRAIN_RANGE_KM))
        self.terrain, self.lora_range_km = terrain, TERRAIN_RANGE_KM[terrain]

    def set_vehicle_count(self, n: int):
        """Number of vehicles other than the user's car (minimum 2)."""
        n = max(2, min(int(n), 30))
        others = [v for v in self.vehicles.values() if not v.is_user and not v.board]
        while len(others) < n:
            others.append(self.add_random_vehicle())
        removable = [v for v in reversed(others) if v.state == "driving" and not v.carry]
        while len(others) > n and removable:
            v = removable.pop(0)
            self.remove_vehicle(v.id)
            others.remove(v)
        return len(others)

    def set_lora_off(self, sid: int, off: bool):
        s = self.sessions[sid]
        s.lora_off = off
        self._blog(s, "LoRa radio OFF (antenna damaged): only satellite/mobile left" if off else "LoRa radio back ON")

    def set_roads(self, pts: dict[str, list], source: str, persist: bool = True):
        if any(s.state in ("countdown", "sending") for s in self.sessions.values()):
            raise RuntimeError("cannot change roads while a crash is in progress")
        self._build(pts)
        self.road_source = source
        if persist:
            try:
                ROADS_CACHE.write_text(json.dumps(pts))
            except OSError:
                pass
        self.reset()

    def reset(self):
        # The map starts again: the Wokwi volunteer boards forget their crashes too. Otherwise a
        # board keeps the old alert and, once it has mobile network, uploads it as a new crash.
        push = getattr(self, "air_push", None)
        if push:
            for v in getattr(self, "vehicles", {}).values():
                if v.board:
                    push(v.id, "forget")
        self.t = self.clock()
        self.events: list = []
        self._seq = itertools.count()
        self.gs = GroundStation(Store(), self.timers, send_downlink=self._downlink, clock=lambda: self.t, seed=False)
        self.gs.ambulance_planner = self._plan_ambulance
        self.vehicles: dict[int, Vehicle] = {}
        for vid, name, kind, rid, frac, d, spd, user in region.VEHICLES:
            self.add_vehicle(vid, name, kind, Pos(rid, self.net.routes[rid].length * frac), d, spd, user)
        for dev, name in HW_DEVICES.items():
            self.gs.register_device(dev, name, "car")
        self.sessions: dict[int, Session] = {}
        self.popups: dict[tuple[int, int], Popup] = {}
        self.ambulances: dict[int, Ambulance] = {}
        self.busy_bases: set[str] = set()
        self._sid = itertools.count(1)
        self._aid = itertools.count(1)
        self._next_extra = 0x56000200
        self.feed: list[tuple[float, str, str]] = []    # (t, kind, text) world event feed
        self.links: list = []                            # recent LoRa hops for the map
        self.sat_stats = {k: 0 for k in self.sat_stats}
        self._last_gs_tick = self.t
        self._update_vehicle_geo()

    def add_vehicle(self, vid, name, kind, pos, direction=1, speed=35, is_user=False) -> Vehicle:
        v = Vehicle(vid, name, kind, pos, direction, speed, is_user)
        self.vehicles[vid] = v
        self.gs.register_device(vid, name, kind)
        lat, lon = self.net.latlon(pos)
        self.gs.register_volunteer(vid, name, kind, lat, lon)
        return v

    def add_random_vehicle(self) -> Vehicle:
        rid = self.rng.choice(list(self.net.routes))
        kind, label = self.rng.choice([("car", "Car"), ("truck", "Lorry"), ("bus", "Private bus"),
                                       ("two_wheeler", "Two-wheeler")])
        vid = self._next_extra
        self._next_extra += 1
        v = self.add_vehicle(vid, f"{label} TN-28-X-{vid & 0xFFF:04d}", kind,
                             Pos(rid, self.net.routes[rid].length * self.rng.uniform(0.05, 0.95)),
                             self.rng.choice((-1, 1)), self.rng.uniform(25, 45))
        self._update_vehicle_geo()
        self._feed("info", f"{v.name} joined the road")
        return v

    def remove_vehicle(self, vid: int):
        v = self.vehicles.get(vid)
        if not v or v.is_user or v.state == "crashed":
            raise ValueError("cannot remove this vehicle")
        del self.vehicles[vid]
        for k in [k for k in self.popups if k[0] == vid]:
            del self.popups[k]

    # ------------------------------------------------------------ helpers
    def _feed(self, kind, text):
        self.feed.append((self.t, kind, text))
        del self.feed[:-200]

    def _at(self, delay, kind, **data):
        heapq.heappush(self.events, (self.t + delay, next(self._seq), kind, data))

    def in_network(self, lat, lon) -> bool:
        return not any(z.contains(lat, lon) for z in self.zones)

    def _update_vehicle_geo(self):
        for v in self.vehicles.values():
            r = self.net.routes[v.pos.route]
            v.lat, v.lon = r.point_at(v.pos.s)
            v.heading = r.heading_at(v.pos.s, v.direction)
            v.in_network = self.in_network(v.lat, v.lon)

    # ------------------------------------------------------------ main step
    def step(self, now: float | None = None):
        now = self.clock() if now is None else now
        dt = max(0.0, now - self.t)
        self.t = now
        self._move(dt)
        while self.events and self.events[0][0] <= now:
            _, _, kind, data = heapq.heappop(self.events)
            getattr(self, f"_ev_{kind}")(**data)
        self._sessions_tick()
        self._carriers_tick()
        self._ambulances_tick(dt)
        for p in self.popups.values():
            if p.state == "pending" and now - p.created > POPUP_TIMEOUT_S and not getattr(
                    self.vehicles.get(p.vehicle_id), "board", False):
                p.state = "no_answer"
        if now - self._last_gs_tick >= 1.0:
            self._last_gs_tick = now
            self.gs.tick()

    def _move(self, dt):
        km = lambda v: v.speed_kmh / 3600 * dt * self.speedup
        for v in self.vehicles.values():
            if v.state in ("crashed", "on_scene"):
                continue
            if v.state == "responding":
                left = km(v)
                while left > 0 and v.path:
                    rid, s0, s1 = v.path[0]
                    seg = abs(s1 - s0)
                    if left >= seg:
                        left -= seg
                        v.pos = Pos(rid, s1)
                        v.path.pop(0)
                        if v.path:
                            v.pos = Pos(v.path[0][0], v.path[0][1])
                    else:
                        d = 1 if s1 > s0 else -1
                        v.pos = Pos(rid, s0 + d * left)
                        v.direction = d
                        v.path[0] = (rid, v.pos.s, s1)
                        left = 0
                if not v.path:
                    v.state = "on_scene"
                    self._feed("volunteer", f"{v.name} reached the crash scene")
                continue
            if v.held:
                continue
            r = self.net.routes[v.pos.route]
            s = v.pos.s + v.direction * km(v)
            if s >= r.length or s <= 0:
                v.direction *= -1
                s = min(max(s, 0.0), r.length)
            v.pos = Pos(v.pos.route, s)
        self._update_vehicle_geo()
        for v in self.vehicles.values():
            if v.state != "crashed":
                was = getattr(v, "_was_online", None)
                if v.is_user and was is not None and was != v.in_network:
                    self._feed("network", ("Your car left the no-network zone: mobile signal back"
                                           if v.in_network else "Your car entered a NO-NETWORK zone: "
                                           "resQbox black box active (LoRa + satellite standby)"))
                v._was_online = v.in_network
                if v.in_network:
                    self.gs.db.x("UPDATE volunteers SET lat=?, lon=?, last_seen=? WHERE id=?", v.lat, v.lon, self.t, v.id)

    # ------------------------------------------------------------ user controls
    def move_vehicle(self, vehicle_id: int, lat: float, lon: float) -> dict:
        """Put a vehicle at the nearest point on the road to (lat, lon)."""
        v = self.vehicles.get(vehicle_id)
        if v is None:
            raise ValueError("unknown vehicle")
        if v.state != "driving":
            raise ValueError(f"{v.name} can't be moved while it is {v.state.replace('_', ' ')}")
        v.pos = self.net.locate(lat, lon)
        self._update_vehicle_geo()
        where = "inside a NO-NETWORK zone" if not v.in_network else "with mobile signal"
        self._feed("info", f"{v.name} moved on the map ({where})")
        if v.board:
            v.board_follow = False          # you put it there: it stays
        elif v.is_user:
            self._place_boards(v.lat, v.lon, "near your car")
        return {"lat": v.lat, "lon": v.lon, "in_network": v.in_network}

    def hold_vehicle(self, vehicle_id: int, held: bool):
        v = self.vehicles.get(vehicle_id)
        if v is None:
            raise ValueError("unknown vehicle")
        v.held = bool(held)
        if not v.held and v.state == "driving" and v.speed_kmh < 5:
            v.speed_kmh = getattr(v, "cruise_kmh", 0) or BOARD_DRIVE_KMH    # a parked unit pulls away at road speed
        self._feed("info", f"{v.name} {'is held where it is' if v.held else 'drives on'}")

    def packets(self, sid: int) -> dict:
        """The exact bytes the crashed box is sending, field by field."""
        s = self.sessions.get(sid)
        if s is None:
            raise ValueError("unknown crash")
        def pk(raw):
            return {"size": len(raw), "hex": raw.hex(" "), "fields": explain(raw)} if raw else None
        return {"session_id": s.id, "vehicle": self.vehicles[s.vehicle_id].name if s.vehicle_id in self.vehicles else "?",
                "state": s.state, "path": "mobile network" if s.in_network else "satellite + LoRa",
                "alert": pk(s.last_alert), "report": pk(s.last_report), "ack": pk(s.ack_raw),
                "transmissions": [{"t": round(t - s.t_crash, 1), "retry": r, "path": p, "fate": f}
                                  for t, r, p, f in s.tx_log]}

    # ------------------------------------------------------------ crash
    def crash(self, vehicle_id: int, crash_type: str) -> Session:
        v = self.vehicles.get(vehicle_id)
        if v is None:
            raise ValueError("unknown vehicle")
        if v.state == "crashed":
            raise ValueError("this vehicle has already crashed")
        if crash_type not in CRASH_TYPES:
            raise ValueError("unknown crash type")
        sid = next(self._sid)
        s = Session(sid, v.id, v.id, crash_type, self.t, v.lat, v.lon, Pos(v.pos.route, v.pos.s),
                    in_network=v.in_network, speed_before=v.speed_kmh)
        s.baseline = self._baseline(s)
        self.sessions[sid] = s
        if crash_type == "manual_sos":
            s.flags = int(CrashFlags.MANUAL_SOS)
            self._blog(s, "SOS button held for 3 s: manual alert")
        else:
            make = {"impact": lambda: frontal_crash(seed=sid, speed=v.speed_kmh, peak_g=9.0),
                    "sudden_stop": lambda: frontal_crash(seed=sid, speed=v.speed_kmh, peak_g=5.0),
                    "rollover": lambda: rollover(seed=sid, speed=v.speed_kmh),
                    "two_wheeler_fall": lambda: two_wheeler_fall(seed=sid, speed=v.speed_kmh),
                    "pothole": lambda: pothole(seed=sid, speed=v.speed_kmh)}[crash_type]
            tr = make()
            from ..sensors import replay
            det = CrashDetector()
            evt = replay(tr, det)
            if evt is None:
                s.state = "not_detected"
                self._blog(s, f"Sensors: max {det.max_g:.1f} g, tilt {det.tilt_deg:.0f}°. "
                              f"Detector says NOT a crash; nothing sent, vehicle drives on.")
                self._feed("info", f"{v.name}: {CRASH_TYPES[crash_type]} not flagged as a crash")
                return s
            # report rollover seen up to the end of the trace as well
            flags = evt.flags
            for smp in tr.imu:
                if smp.t > evt.t:
                    det.update(smp)
            if det.last_rollover_t is not None:
                flags |= CrashFlags.ROLLOVER
            s.flags, s.peak_g, s.tilt, s.detect_ms = int(flags), evt.peak_g, max(evt.tilt_deg, det.tilt_deg), evt.detect_ms
            self._blog(s, f"CRASH DETECTED: {', '.join(flag_names(flags))}; peak {evt.peak_g} g, "
                          f"tilt {s.tilt:.0f}°, {evt.detect_ms} ms after impact")
        v.state, v.speed_kmh = "crashed", 0.0
        s.state = "countdown"
        s.window_end = self.t + self.timers.cancel_window_s
        self._blog(s, f"Buzzer on, red LED flashing: {self.timers.cancel_window_s:.0f} s to cancel")
        net = "mobile signal available" if s.in_network else "NO mobile signal here: LoRa + satellite"
        self._feed("crash", f"CRASH: {v.name} ({CRASH_TYPES[crash_type]}), {net}")
        return s

    def cancel(self, sid: int):
        s = self.sessions[sid]
        if s.state != "countdown":
            raise ValueError("too late to cancel")
        s.state = "cancelled"
        self._blog(s, "Driver pressed CANCEL: event logged on the box, nothing sent")
        v = self.vehicles.get(s.vehicle_id)
        if v:
            v.state, v.speed_kmh = "driving", 30.0
        self._feed("info", f"{self.vehicles[s.vehicle_id].name}: alert cancelled by the driver")

    def send_now(self, sid: int):
        s = self.sessions[sid]
        if s.state != "countdown":
            raise ValueError("not in the cancel window")
        self._blog(s, "Driver pressed SEND NOW")
        self._start_sending(s)

    def _blog(self, s: Session, text: str):
        s.log.append((self.t, text))

    def _sessions_tick(self):
        for s in self.sessions.values():
            if s.hardware:
                continue        # the real box does its own countdown and resends
            if s.state == "countdown" and self.t >= s.window_end:
                self._blog(s, "Cancel window expired, nobody pressed Cancel")
                self._start_sending(s)
            elif s.state == "sending" and self.t >= s.next_tx:
                if s.retries >= MAX_RETRIES:
                    s.state = "gave_up"
                    self._blog(s, "Battery floor reached: retries stopped, LoRa beacon only")
                    continue
                s.retries += 1
                self._transmit(s)

    def _start_sending(self, s: Session):
        s.state = "sending"
        s.msg_id = (int(self.t * 10) + s.id) & 0xFFFF
        s.t_sent = self.t
        self._transmit(s)

    def _packets(self, s: Session) -> tuple[bytes, bytes]:
        key = demo_key(s.device)
        ts = int(s.t_sent)
        v = self.vehicles.get(s.vehicle_id)
        a = FlashAlert(s.device, s.msg_id, ts, s.lat, s.lon, CrashFlags(s.flags), s.retries & 0xFF, min(s.retries, 255))
        r = FullReport(s.device, s.msg_id, ts, s.peak_g, s.speed_before, int(s.tilt),
                       VEHICLE_TYPE.get(v.kind if v else "car", VehicleType.UNKNOWN), 2 if not v or v.kind != "bus" else 30,
                       False, max(15, 100 - s.retries), 0, s.detect_ms, s.retries & 0xFF, min(s.retries, 255))
        return a.encode(key), r.encode(key)

    def _transmit(self, s: Session):
        alert, report = self._packets(s)
        s.next_tx = self.t + self.timers.retry_s
        heard = 0 if s.lora_off else self._lora_broadcast(s.lat, s.lon, [alert, report], exclude=s.vehicle_id)
        if s.in_network:
            for raw in (alert, report):
                self._at(CELL_LATENCY_S, "station_rx", raw=raw, path="mobile network")
            via = "mobile network"
        else:
            via = "satellite"
            fates = []
            for raw in (alert, report):
                self.sat_stats["up_sent"] += 1
                wait = self.sat.wait_for_pass(self.t)
                d = self.sat.transmit(len(raw), self.t)
                if d is None:
                    self.sat_stats["up_lost"] += 1
                    fates.append("blocked" if self.sat.blocked else "lost")
                else:
                    if wait > 0:
                        self.sat_stats["waited_for_pass"] += 1
                    self._at(d, "station_rx", raw=raw, path="satellite")
                    fates.append(f"arrives in {d:.0f} s")
            wait = self.sat.wait_for_pass(self.t)
            if self.sat.blocked:
                via = "satellite (BLOCKED)"
            elif wait > 0:
                via = f"satellite (queued, next pass in {wait:.0f} s)"
        s.last_alert, s.last_report = alert, report
        fate = ("alert " + fates[0] + ", report " + fates[1]) if not s.in_network else "sent over mobile network"
        s.tx_log.append((self.t, s.retries, "mobile network" if s.in_network else "satellite", fate))
        del s.tx_log[:-12]
        tag = "Alert sent" if s.retries == 0 else f"Resend #{s.retries}"
        lora = "LoRa OFF" if s.lora_off else f"LoRa heard directly by {heard} vehicle(s) within {self.lora_range_km:g} km"
        self._blog(s, f"{tag}: {lora}; {via}")

    # ------------------------------------------------------------ LoRa
    def _lora_broadcast(self, lat, lon, packets: list[bytes], exclude: int | None = None, hops: int = 0) -> int:
        """Broadcast from (lat, lon). `hops` is how many relays the packets have already been
        through; it travels in the radio frame header, outside the signed packet (as in mesh
        protocols), so relays can count hops without being able to alter the alert."""
        n = 0
        is_alert = peek_header(packets[0])[0] is PacketType.ALERT
        for v in self.vehicles.values():
            if v.id == exclude:
                continue
            if distance_km(lat, lon, v.lat, v.lon) > self.lora_range_km:
                continue
            if self.rng.random() < self.lora_loss:
                continue
            if v.state == "crashed":
                s = next((x for x in self.sessions.values() if x.vehicle_id == v.id and x.lora_off), None)
                if s is not None:
                    continue          # its radio is dead
            n += 1
            if is_alert:
                self.links.append((self.t, (lat, lon), (v.lat, v.lon), hops))
            for raw in packets:
                self._at(time_on_air(len(raw), self.lora_sf), "lora_rx", vid=v.id, raw=raw, hops=hops)
        del self.links[:-200]
        return n

    def _maybe_relay(self, v: Vehicle, raw: bytes, hops: int):
        """Multi-hop: rebroadcast what we heard so it reaches vehicles beyond the sender's range."""
        if v.state == "crashed" or hops + 1 >= self.max_hops:
            return
        ptype, dev, msg, _ = peek_header(raw)
        key = (ptype, dev, msg, raw[11] if ptype is PacketType.ACK else 0)
        if self.t - v.relayed.get(key, -1e9) < RELAY_HOLDOFF_S:
            return
        v.relayed[key] = self.t
        v.relays_done += 1
        self._at(self.rng.uniform(0.3, 1.0), "lora_relay", vid=v.id, raw=raw, hops=hops + 1)

    def _ev_lora_relay(self, vid: int, raw: bytes, hops: int):
        v = self.vehicles.get(vid)
        if v is not None:
            self._lora_broadcast(v.lat, v.lon, [raw], exclude=vid, hops=hops)

    def _ev_lora_rx(self, vid: int, raw: bytes, hops: int = 0):
        v = self.vehicles.get(vid)
        if v is None:
            return
        if v.board:                 # a real volunteer unit: its own firmware decides (relay, Accept, upload)
            if self.air_push:
                self.air_push(v.id, f"rx {hops} {raw.hex()}")
            ptype, dev, msg, _ = peek_header(raw)
            s = self._session_by(dev, msg) if ptype is PacketType.ALERT else None
            if s and (vid, s.id) not in self.popups and v.state != "crashed":
                # show on the map that the unit heard it; it is answered on the board's own ACCEPT button
                a = decode(raw, None)
                self.popups[(vid, s.id)] = Popup(vid, s.id, round(distance_km(v.lat, v.lon, a.lat, a.lon), 2),
                                                 bearing_deg(v.lat, v.lon, a.lat, a.lon), self.t, hops=hops)
            return
        if v.is_user and self.hw_air and self.air_push:
            self.air_push(None, f"rx {hops} {raw.hex()}")     # the real box in your car hears it too
        self._maybe_relay(v, raw, hops)
        ptype, dev, msg, _ = peek_header(raw)
        if ptype in (PacketType.ALERT, PacketType.REPORT):
            if v.state == "crashed":
                return
            lst = v.carry.setdefault((dev, msg), [])
            if not any(peek_header(p)[0] == ptype for p in lst):
                lst.append(raw)
            if ptype is PacketType.ALERT:
                self._answer_resend(v, dev, msg)
                s = self._session_by(dev, msg)
                if s and (vid, s.id) not in self.popups and v.kind != "ambulance":
                    a = decode(raw, None)
                    p = Popup(vid, s.id, round(distance_km(v.lat, v.lon, a.lat, a.lon), 2),
                              bearing_deg(v.lat, v.lon, a.lat, a.lon), self.t, hops=hops)
                    if any(q.session_id == s.id and q.state == "accepted" for q in self.popups.values()):
                        p.state = "standby"
                    self.popups[(vid, s.id)] = p
        elif ptype is PacketType.ACK:
            k = decode(raw, None)
            s = self._session_by(dev, msg)
            if s and s.vehicle_id == vid:       # the crashed box hearing something about itself
                self._box_ack(s, raw, via="LoRa")
            elif k.status == AckStatus.DISPATCHED:
                v.acks.setdefault((dev, msg), [raw, -1e9])   # carry it: answer the box's next resend with it
            elif k.status == AckStatus.VOLUNTEER_ACCEPTED:
                s2 = self._session_by(k.responder_id, msg)
                if v.state != "crashed":
                    # every equipped vehicle that hears an Accept carries it too, so the
                    # station learns a volunteer is coming even if that volunteer stays in the dead zone
                    lst = v.carry.setdefault((k.responder_id, msg), [])
                    if raw not in lst:
                        lst.append(raw)
                if s2 and s2.vehicle_id == vid:
                    if dev not in s2.volunteers:
                        s2.volunteers.append(dev)
                        name = self.vehicles[dev].name if dev in self.vehicles else f"{dev:08X}"
                        self._blog(s2, f"AMBER LED: volunteer {name} accepted over LoRa, help is coming")
                else:
                    p = self.popups.get((vid, s2.id)) if s2 else None
                    if p and p.state == "pending":
                        p.state = "standby"

    def _answer_resend(self, v: Vehicle, dev: int, msg: int):
        """The box is still resending although this vehicle carries the station's confirmation for it
        (the gateway that got it is far away, outside the dead zone): pass the confirmation back."""
        a = v.acks.get((dev, msg))
        if a is None and (dev, msg) in v.confirmations:
            a = v.acks[(dev, msg)] = [v.confirmations[(dev, msg)][0], -1e9]
        if a is None or v.state == "crashed" or self.t - a[1] < ANSWER_RESEND_S:
            return
        a[1] = self.t
        s = self._session_by(dev, msg)
        if s and s.state == "sending":
            self._feed("relay", f"{v.name} heard {self.vehicles[s.vehicle_id].name} still resending and passes it "
                                f"the station's confirmation over LoRa")
        self._at(self.rng.uniform(0.2, 0.6), "lora_relay", vid=v.id, raw=a[0], hops=0)

    def _session_by(self, dev, msg) -> Session | None:
        for s in self.sessions.values():
            if s.device == dev and s.msg_id == msg and s.state in ("sending", "confirmed", "gave_up"):
                return s
        return None

    def answer_popup(self, vid: int, sid: int, accept: bool):
        p = self.popups.get((vid, sid))
        ok = ("pending", "standby", "asking") if vid in self.vehicles and self.vehicles[vid].board else ("pending", "standby")
        if p is None or p.state not in ok:
            raise ValueError("no open request for this vehicle")
        if self.vehicles[vid].board:
            # a real unit signs its own Accept: the map asks the board, the board sends it over LoRa
            s = self.sessions[sid]
            v = self.vehicles[vid]
            if self.air_push:
                self.air_push(vid, f"{'accept' if accept else 'decline'} {s.device:08X} {s.msg_id}")
            p.state = "asking" if accept else "declined"
            quiet = time.time() - self.board_seen.get(vid, time.time()) > BOARD_ASLEEP_S
            self._feed("volunteer", f"{v.name}: {'Accept' if accept else 'Decline'} pressed on the map, sent to its Wokwi board"
                                    + (" (it signs the Accept and sends it over LoRa)" if accept else "")
                                    + (". Its Wokwi tab is quiet: open it, or the board can't answer" if quiet else ""))
            return
        v, s = self.vehicles[vid], self.sessions[sid]
        if not accept:
            p.state = "declined"
            self._feed("volunteer", f"{v.name} declined")
            return
        p.state = "accepted"
        ack = Ack(vid, s.msg_id, int(self.t), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=s.device).encode(demo_key(vid))
        v.carry.setdefault((s.device, s.msg_id), []).append(ack)
        self._lora_broadcast(v.lat, v.lon, [ack], exclude=vid)
        km, segs = self.net.path(v.pos, s.pos)
        v.state, v.path = "responding", segs
        v.speed_kmh = max(v.speed_kmh, 35.0)
        self._feed("volunteer", f"{v.name} ACCEPTED: driving {km:.1f} km to the crash")

    # ------------------------------------------------------------ store and forward
    def _carriers_tick(self):
        for v in self.vehicles.values():
            if v.board:
                continue            # firmware units carry, upload and rebroadcast by themselves
            if v.in_network and v.state != "crashed":
                for key, packets in v.carry.items():
                    for raw in sorted(packets, key=lambda p: p[0]):
                        if raw not in v.uploaded:
                            v.uploaded.add(raw)
                            self._at(UPLOAD_LATENCY_S, "station_rx", raw=raw, path=f"relay:{v.name}", carrier=v.id)
            for key, (raw, until, nxt) in list(v.confirmations.items()):
                if self.t > until:
                    del v.confirmations[key]
                elif self.t >= nxt:
                    v.confirmations[key] = (raw, until, self.t + CONFIRM_REPEAT_S)
                    self._lora_broadcast(v.lat, v.lon, [raw], exclude=v.id)

    # ------------------------------------------------------------ ground station
    def _ev_station_rx(self, raw: bytes, path: str, carrier: int | None = None):
        res = self.gs.ingest(raw, path)
        ptype, dev, msg, _ = peek_header(raw)
        s = self._session_by(dev, msg) if ptype is not PacketType.ACK else None
        if s and s.hardware and not res.get("ok") and ptype is PacketType.ALERT:
            self._hw_rejected(res)
        if s and res.get("ok") and ptype is PacketType.ALERT:
            if s.t_station is None:
                s.t_station = self.t
                s.alert_id = res.get("alert_id")
                how = path.split(':')[0]
                if carrier is not None and carrier in self.vehicles:
                    how = f"mobile network, uploaded by {self.vehicles[carrier].name}"
                self._feed("station", f"Ground station received the alert via {how} "
                                      f"{self.t - s.t_crash:.0f} s after the crash")
        if carrier is not None and res.get("ack_hex"):
            v = self.vehicles.get(carrier)
            if v is not None:
                ack = bytes.fromhex(res["ack_hex"])
                _, d2, m2, _ = peek_header(ack)
                s3 = self._session_by(d2, m2)
                if s3 is not None and s3.uploaded_by is None:
                    s3.uploaded_by = v.name
                    self._blog(s3, f"Alert uploaded to the ground station over mobile network by {v.name}")
                if v.board:
                    if self.air_push:
                        self.air_push(v.id, f"ack {ack.hex()}")     # the unit rebroadcasts it over LoRa itself
                elif (d2, m2) not in v.confirmations:
                    v.confirmations[(d2, m2)] = (ack, self.t + CONFIRM_REPEAT_FOR_S, self.t)
                    self._feed("relay", f"{v.name} got the station's confirmation and broadcasts it over LoRa")

    def _downlink(self, raw: bytes):
        _, dev, msg, _ = peek_header(raw)
        s = self._session_by(dev, msg)
        if s is None:
            return
        if s.in_network:
            self._at(CELL_LATENCY_S, "box_rx", sid=s.id, raw=raw, via="mobile network")
            return
        self.sat_stats["down_sent"] += 1
        d = self.sat.transmit(len(raw), self.t)
        if d is None:
            self.sat_stats["down_lost"] += 1
        else:
            self._at(d, "box_rx", sid=s.id, raw=raw, via="satellite")

    def _ev_box_rx(self, sid: int, raw: bytes, via: str):
        self._box_ack(self.sessions[sid], raw, via)

    def _box_ack(self, s: Session, raw: bytes, via: str):
        try:
            ack = decode(raw, demo_key(s.device))
        except IntegrityError:
            return     # not signed with our key (e.g. a volunteer's Accept): handled elsewhere
        if ack.status != AckStatus.DISPATCHED or s.state != "sending":
            return
        s.state, s.t_confirmed, s.eta_min = "confirmed", self.t, ack.eta_min
        s.ack_raw = raw
        if s.hardware and self.hw_push and not (self.hw_air and via == "LoRa"):
            self.hw_push(raw)       # satellite / mobile downlink to the real ESP32 (its LoRa hears LoRa itself)
        s.confirmed_via = "satellite" if via == "satellite" else (
            "mobile network" if via == "mobile network" else (
                f"LoRa relay (uploaded by {s.uploaded_by})" if s.uploaded_by else "LoRa relay"))
        self._blog(s, f"GREEN LED + tone: station confirmed via {s.confirmed_via}. "
                      f"Ambulance dispatched, ETA {ack.eta_min} min. Resending stopped.")
        self._feed("confirm", f"{self.vehicles[s.vehicle_id].name} got the station's confirmation "
                              f"({s.confirmed_via}), {self.t - s.t_crash:.0f} s after the crash")

    # ------------------------------------------------------------ real firmware (Wokwi / ESP32)
    def hardware_uplink(self, raw: bytes, via: str = "HTTPS", lora: bool = True) -> dict:
        """A packet from a black box running the real firmware (Wokwi / ESP32).

        The box sits in YOUR car (★). Its exact signed bytes are put on the simulated air at
        the car's position and travel like any other box's: over the mobile network if the
        car has signal, otherwise over the simulated satellite (delay, loss, blocking) and
        LoRa to nearby vehicles (relay, carry, upload). The ground station verifies them on
        arrival. The real box learns it is confirmed only when the simulated confirmation
        reaches the car (satellite downlink or a LoRa relay): pushed at once over MQTT
        (hw_push), or in the reply to its next resend.
        `via` is how the bytes reached this server (MQTT / HTTPS), not a radio path.
        lora=False: the box has its own LoRa radio on the shared air (hardware_air_tx), so this
        uplink stands for its satellite / mobile modem only."""
        path = f"wifi:Wokwi box ({via})"
        try:
            ptype, dev, msg, _ = peek_header(raw)
        except Exception:
            return self.gs.ingest(raw, path)            # logs the rejection
        key = self.gs.keys.get(dev)
        if dev not in HW_DEVICES or key is None:
            return self._hw_rejected(self.gs.reject(raw, path, f"device {dev:08X} is not a registered firmware box"))
        try:
            pkt = decode(raw, key)
        except (IntegrityError, ValueError):
            return self._hw_rejected(self.gs.ingest(raw, path))   # logs "bad integrity tag" / malformed
        if ptype is PacketType.ACK:
            return self.gs.reject(raw, path, "a black box does not send confirmations")
        s = next((x for x in self.sessions.values() if x.hardware and x.device == dev and x.msg_id == msg), None)
        if s is None:
            if ptype is not PacketType.ALERT:
                return {"ok": True, "note": "report before its alert: waiting for the alert"}
            s = self._hardware_session(pkt)
        if ptype is PacketType.ALERT:
            s.last_alert, s.retries = raw, pkt.retry
        else:
            s.last_report = raw
            s.peak_g, s.tilt, s.detect_ms = pkt.peak_g, pkt.tilt_deg, pkt.detect_ms
            s.speed_before = pkt.speed_before_kmh
        if s.state == "sending":
            self._hw_transmit(s, raw, ptype, lora)
        res = {"ok": True, "session_id": s.id, "state": s.state,
               "path": "mobile network" if s.in_network else "satellite + LoRa"}
        if s.state == "confirmed" and s.ack_raw:
            res["ack_hex"] = s.ack_raw.hex()
        return res

    def _hw_rejected(self, res: dict) -> dict:
        """Say on the map why a packet from the Wokwi box was not taken (otherwise it looks like nothing happened)."""
        if not res.get("ok"):
            self._feed("info", f"Ground station REJECTED a packet from the Wokwi black box: {res.get('reason', '?')}")
        return res

    def _hw_transmit(self, s: Session, raw: bytes, ptype: PacketType, lora: bool = True):
        """Same radio paths as _transmit(), for one packet the real box sent."""
        heard = 0 if (s.lora_off or not lora) else self._lora_broadcast(s.lat, s.lon, [raw], exclude=s.vehicle_id)
        if s.in_network:
            self._at(CELL_LATENCY_S, "station_rx", raw=raw, path="mobile network")
            fate, via = "sent over mobile network", "mobile network"
        else:
            self.sat_stats["up_sent"] += 1
            wait = self.sat.wait_for_pass(self.t)
            d = self.sat.transmit(len(raw), self.t)
            if d is None:
                self.sat_stats["up_lost"] += 1
                fate = "blocked" if self.sat.blocked else "lost"
            else:
                if wait > 0:
                    self.sat_stats["waited_for_pass"] += 1
                self._at(d, "station_rx", raw=raw, path="satellite")
                fate = f"arrives in {d:.0f} s"
            via = "satellite (BLOCKED)" if self.sat.blocked else "satellite"
        if ptype is PacketType.ALERT:
            s.tx_log.append((self.t, s.retries, "mobile network" if s.in_network else "satellite", fate))
            del s.tx_log[:-12]
            tag = "Alert sent" if s.retries == 0 else f"Resend #{s.retries}"
            lora_txt = ("LoRa OFF" if s.lora_off else "LoRa: from the ESP32's own radio" if not lora
                        else f"LoRa heard directly by {heard} vehicle(s)")
            self._blog(s, f"{tag} by the ESP32: {lora_txt}; {via} ({fate})")


    # ------------------------------------------------------------ the shared air (real firmware radios)
    # Firmware units (the Wokwi crash box's LoRa and Wokwi volunteer units, later real ESP32 boards)
    # transmit onto the SAME simulated LoRa channel as the map's vehicles: range by terrain, loss,
    # hop count, relays. What a unit hears is sent down to it ("rx"); its firmware decides the rest.
    def hardware_air_tx(self, raw: bytes, hops: int = 0) -> bool:
        """The crash box's own LoRa radio transmitted these bytes (from your ★ car)."""
        v = self._user_car()
        if v is None:
            return False
        try:
            ptype, dev, msg, _ = peek_header(raw)
        except Exception:
            return False
        s = next((x for x in self.sessions.values() if x.hardware and x.device == dev and x.msg_id == msg), None)
        if s is not None and s.lora_off:
            return False                       # "LoRa off" on the map: the box's radio is dead
        if s is None and ptype is PacketType.ALERT and v.state == "driving":
            self._place_boards(v.lat, v.lon, "around the crash")    # SOS without an impact
        heard = self._lora_broadcast(v.lat, v.lon, [raw], exclude=v.id, hops=max(0, int(hops)))
        if s is not None and ptype is PacketType.ALERT:
            self._blog(s, f"ESP32 LoRa radio: heard directly by {heard} vehicle(s) within {self.lora_range_km:g} km")
        return True

    def board_id_ok(self, node: int) -> bool:
        return BOARD_FIRST <= node <= BOARD_LAST

    def add_board(self, node: int, km: float = 1.0, name: str = "") -> Vehicle | None:
        """A firmware volunteer unit joins: a parked car on a road about `km` (straight line)
        from your ★ car. Drag it or press Drive like any vehicle."""
        if not self.board_id_ok(node):
            return None
        if node in self.vehicles:
            return self.vehicles[node]
        if name:   # the same Wokwi tab restarted (new id, same name): its old copy goes
            for old in [x.id for x in self.vehicles.values() if x.board and x.board_name == name]:
                self.board_gone(old, why="restarted with a new id")
        if sum(1 for x in self.vehicles.values() if x.board) >= MAX_BOARDS:
            return None
        me = self._user_car()
        pos = self._road_point_at_distance(me.lat, me.lon, km) if me else Pos(next(iter(self.net.routes)), 0.5)
        label = f"{name} ({node:08X})" if name else f"Volunteer unit {node:08X}"     # the id on its screen
        v = self.add_vehicle(node, label, "car", pos, 1, 0.0)
        v.board, v.held, v.board_km, v.board_name = True, True, km, name
        v.board_anchor = (me.lat, me.lon) if me else None
        self._update_vehicle_geo()
        self._feed("volunteer", f"{v.name} (real ESP32 firmware) joined {distance_km(me.lat, me.lon, v.lat, v.lon):.1f} km "
                                f"from your car" if me else f"{v.name} (real ESP32 firmware) joined")
        return v

    def _road_point_at_distance(self, lat, lon, km) -> Pos:
        best, err = None, 1e9
        for rid, r in self.net.routes.items():
            steps = max(2, int(r.length / 0.05))
            for i in range(steps + 1):
                sp = r.length * i / steps
                la, lo = r.point_at(sp)
                e = abs(distance_km(lat, lon, la, lo) - km)
                if e < err:
                    best, err = Pos(rid, sp), e
        return best

    def _place_boards(self, lat, lon, where: str):
        """Volunteer units stay parked their RQ_START_KM from your ★ car (wherever you move it, and
        where it crashes), so a crash is always heard by the units that are meant to be near it.
        A unit you dragged yourself, or one that is driving to help, stays where it is."""
        moved = []
        for v in self.vehicles.values():
            if v.board and v.board_follow and v.state == "driving":
                if v.board_anchor and distance_km(lat, lon, *v.board_anchor) < 0.05:
                    continue                    # already parked around this spot
                v.board_anchor = (lat, lon)
                v.pos = self._road_point_at_distance(lat, lon, v.board_km)
                v.held, v.path = True, []
                moved.append(f"{v.board_name or v.name} {v.board_km:g} km")
        if moved:
            self._update_vehicle_geo()
            self._feed("volunteer", f"Volunteer units parked {where}: " + ", ".join(moved))
            if self.air_push:     # tell the boards at once, so the crash they hear next shows the right distance
                for v in self.vehicles.values():
                    if v.board and v.board_anchor == (lat, lon):
                        self.air_push(v.id, "gps %.6f %.6f %.1f %d %.1f %d" % self.board_gps(v.id))

    def board_reset(self, node: int):
        """RESET on a volunteer unit: it forgets its crashes, and its car parks again its
        RQ_START_KM from your ★ car, ready for the next one."""
        v = self.vehicles.get(node)
        if v is None or not v.board:
            return False
        for k in [k for k in self.popups if k[0] == node]:
            del self.popups[k]
        v.carry.clear()
        v.state, v.path, v.held, v.board_follow = "driving", [], True, True
        v.speed_kmh = 0.0
        me = self._user_car()
        if me is not None:
            v.pos = self._road_point_at_distance(me.lat, me.lon, v.board_km)
            v.board_anchor = (me.lat, me.lon)
        self._update_vehicle_geo()
        self._feed("volunteer", f"{v.name} was reset and parks {v.board_km:g} km from your car")
        return True

    def board_gone(self, node: int, why: str = "its Wokwi simulation stopped"):
        v = self.vehicles.get(node)
        if v is not None and v.board:
            del self.vehicles[node]
            for k in [k for k in self.popups if k[0] == node]:
                del self.popups[k]
            self.board_seen.pop(node, None)
            self._feed("volunteer", f"{v.name} left ({why})")

    def board_position(self, node: int, lat: float, lon: float):
        """A real unit with its own GPS (not Wokwi) reports where it is."""
        v = self.vehicles.get(node)
        if v is not None and v.board and v.state == "driving":
            v.pos = self.net.locate(lat, lon)
            self._update_vehicle_geo()

    def board_gps(self, node: int):
        """What a Wokwi unit's GPS reads, plus what the world tells its radio:
        (lat, lon, km/h, has mobile network, LoRa range km, max hops)."""
        v = self.vehicles.get(node)
        if v is None or not v.board:
            return None
        moving = v.state in ("driving", "responding") and not (v.held and v.state == "driving")
        return (v.lat, v.lon, v.speed_kmh if moving else 0.0, int(v.in_network), self.lora_range_km, self.max_hops)

    def board_tx(self, node: int, raw: bytes, hops: int = 0) -> bool:
        """A unit's LoRa radio transmitted (its own Accept, or a relay of what it heard)."""
        v = self.vehicles.get(node)
        if v is None or not v.board:
            return False
        try:
            ptype, dev, msg, _ = peek_header(raw)
            pkt = decode(raw, None)
        except Exception:
            return False
        if ptype is PacketType.ACK and dev == node and pkt.status == AckStatus.VOLUNTEER_ACCEPTED:
            try:
                decode(raw, demo_key(node))    # its own Accept must carry its own tag
            except IntegrityError:
                return False
            s = self._session_by(pkt.responder_id, msg)
            if s is not None and v.state == "driving":
                km, segs = self.net.path(v.pos, s.pos)
                v.state, v.path, v.held = "responding", segs, False
                v.speed_kmh = max(v.speed_kmh, 35.0)
                p0 = self.popups.get((node, s.id))
                how = "on the map (signed by its board)" if p0 is not None and p0.state == "asking" else "on its button"
                self._feed("volunteer", f"{v.name} ACCEPTED {how}: driving {km:.1f} km to the crash")
            if s is not None:
                p = self.popups.get((node, s.id))
                if p is None:          # accepted a crash it heard only through a relay the map skipped
                    p = self.popups[(node, s.id)] = Popup(node, s.id, round(distance_km(v.lat, v.lon, s.lat, s.lon), 2),
                                                          bearing_deg(v.lat, v.lon, s.lat, s.lon), self.t)
                p.state = "accepted"
        if hops > 0 and dev != node:          # the unit relayed what it heard
            key = (ptype, dev, msg, raw[11] if ptype is PacketType.ACK else 0)
            first = key not in v.relayed
            v.relayed[key] = self.t
            v.relays_done += 1
            if first and ptype is PacketType.ALERT:
                self._feed("relay", f"{v.name} relayed the crash alert over LoRa (hop {hops})")
        self._lora_broadcast(v.lat, v.lon, [raw], exclude=node, hops=max(0, int(hops)))
        return True

    def board_upload(self, node: int, raw: bytes) -> bool:
        """A unit with mobile signal uploads what it carries to the ground station (gateway)."""
        v = self.vehicles.get(node)
        if v is None or not v.board or not v.in_network:
            return False
        self._at(UPLOAD_LATENCY_S, "station_rx", raw=raw, path=f"relay:{v.name}", carrier=v.id)
        return True

    # ------------------------------------------------------------ the Wokwi box lives in your ★ car
    # The MAP is the world. Your ★ car is placed, held and driven on the map as usual, and the box
    # fitted in it reads its GPS from the car (hardware_gps, sent down to it every second). So a
    # Wokwi crash happens wherever you put the car: inside a red zone it goes out by satellite + LoRa.
    def _user_car(self):
        return next((x for x in self.vehicles.values() if x.is_user), None)

    def hardware_gps(self):
        """GPS fix for the box fitted in your ★ car: (lat, lon, km/h), or None if there is no car.
        A held or crashed car reports 0 km/h (it is standing still)."""
        v = self._user_car()
        if v is None:
            return None
        if self.hw_gps_t is None:
            self._feed("info", f"Real ESP32 black box (Wokwi) fitted in {v.name}: it reads its GPS from the map")
        self.hw_gps_t = self.t
        moving = v.state == "driving" and not v.held
        return v.lat, v.lon, (v.speed_kmh if moving else 0.0)

    def hardware_linked(self) -> bool:
        return self.hw_gps_t is not None and self.t - self.hw_gps_t < HW_LINK_S

    def hardware_hit(self) -> bool:
        """The box felt an impact: a real crash stops the car. Your ★ car halts where it is, so the
        box then sees its GPS speed drop to 0 (the sudden-stop vote). Unsigned; it only stops the car."""
        v = self._user_car()
        if v is None or v.state != "driving":
            return False
        self._place_boards(v.lat, v.lon, "around the crash")
        if v.held:
            return False
        v.held = True
        self._feed("crash", f"{v.name}: the Wokwi black box felt an impact, the car stops here")
        return True

    def hardware_armed(self) -> bool:
        """The box was reset and is armed again: your ★ car, if the box had crashed it and that crash
        is over, is back on the road (held; press Drive to go on)."""
        v = self._user_car()
        if v is None or v.state != "crashed":
            return False
        mine = [x for x in self.sessions.values() if x.vehicle_id == v.id]
        if not mine or not all(x.hardware for x in mine) or any(x.state in ("countdown", "sending") for x in mine):
            return False
        v.state, v.held, v.path = "driving", True, []
        v.speed_kmh = v.speed_kmh or getattr(v, "cruise_kmh", 40.0)
        self._feed("info", f"{v.name}: black box re-armed, the car is back on the road (press Drive to go on)")
        return True

    def _hardware_session(self, a: FlashAlert) -> Session:
        """The firmware box is fitted in YOUR car (the ★ vehicle): the crash happens to that car,
        where it is on the map (the box reads its GPS from it; if the box is running on its own
        GPS instead, the car is moved to the packet's position). If your car has already crashed (or there
        is none), a separate car stands in for the box. A new crash from the box (after it was
        re-armed) happens to your car again."""
        dev = a.device_id
        pos = self.net.locate(a.lat, a.lon)
        hw_crashed = {x.vehicle_id for x in self.sessions.values() if x.hardware}
        v = next((x for x in self.vehicles.values()
                  if x.is_user and (x.state != "crashed" or x.id in hw_crashed)), None)
        was_driving = v is not None and v.state == "driving"
        if v is None:
            v = self.vehicles.get(dev) or self.add_vehicle(dev, HW_DEVICES[dev], "car", pos, 1, 0.0)
        label = f"{v.name} (real ESP32 black box)" if v.is_user else HW_DEVICES[dev]
        self.gs.register_device(dev, label, v.kind)      # the station's alert names your car
        for p in [k for k in self.popups if k[0] == v.id]:
            del self.popups[p]
        v.cruise_kmh = v.speed_kmh or getattr(v, "cruise_kmh", 40.0)
        if not (v.is_user and (self.hardware_linked() or self.hw_air)):
            # Box not reading the map: put the car where its own GPS says. A box on the shared air
            # always reads the map, even when a slow Wokwi run has not asked for a fix lately;
            # moving the car then put the crash far from the cars around it (LoRa heard by 0).
            v.pos = pos
        v.state, v.speed_kmh, v.held, v.path = "crashed", 0.0, True, []
        self._update_vehicle_geo()
        if was_driving:
            self._place_boards(v.lat, v.lon, "around the crash")   # where the crash really is
        sid = next(self._sid)
        s = Session(sid, v.id, dev, HW_CRASH_TYPE, self.t, a.lat, a.lon, Pos(v.pos.route, v.pos.s),
                    in_network=v.in_network, flags=int(a.flags), msg_id=a.msg_id,
                    state="sending", t_sent=self.t, hardware=True, speed_before=0.0)
        s.baseline = self._baseline(s)
        self.sessions[sid] = s
        self._blog(s, f"Real ESP32 black box (Wokwi): {', '.join(flag_names(a.flags))} at {a.lat:.5f}, {a.lon:.5f}. "
                      f"Countdown and resends run on the ESP32")
        self._feed("crash", f"CRASH: {v.name} (real ESP32 firmware in Wokwi)"
                            + ("" if s.in_network else ", inside a NO-network zone"))
        return s

    # ------------------------------------------------------------ ambulances
    def _plan_ambulance(self, alert: dict) -> dict:
        crash = self.net.locate(alert["lat"], alert["lon"])
        free = [(n, p) for n, p in self.bases if n not in self.busy_bases] or self.bases
        base, bpos = min(free, key=lambda b: self.net.path(b[1], crash)[0])
        km, segs = self.net.path(bpos, crash)
        sev = alert.get("severity")
        cands = [h for h in self.hospitals if h[2]] if sev == "high" else self.hospitals
        hosp, hpos, _ = min(cands, key=lambda h: self.net.path(crash, h[1])[0])
        hkm, hsegs = self.net.path(crash, hpos)
        s = self._session_by(alert["device_id"], alert["msg_id"])
        amb = Ambulance(next(self._aid), base, s.id if s else 0, segs, hosp, hsegs, km, hkm, t_dispatch=self.t)
        amb.lat, amb.lon = self.net.latlon(bpos)
        self.ambulances[amb.id] = amb
        self.busy_bases.add(base)
        eta = max(1, round(km / AMBULANCE_KMH * 60))
        self._feed("ambulance", f"Ambulance dispatched (mock) from {base}: {km:.1f} km, ETA {eta} min, "
                                f"then to {hosp}")
        return {"base": base, "road_km": round(km, 1), "eta_min": eta, "hospital": hosp}

    def _ambulances_tick(self, dt):
        for a in self.ambulances.values():
            step = AMBULANCE_KMH / 3600 * dt * self.speedup
            if a.state == "to_scene":
                a.done_km = min(a.total_km, a.done_km + step)
                a.lat, a.lon = self._along(a.segs, a.done_km)
                if a.done_km >= a.total_km:
                    a.state, a.scene_until = "on_scene", self.t + SCENE_MIN * 60 / self.speedup
                    a.done_km = 0.0
                    self._feed("ambulance", f"Ambulance {a.id} on scene")
            elif a.state == "on_scene" and self.t >= a.scene_until:
                a.state = "to_hospital"
            elif a.state == "to_hospital":
                a.done_km = min(a.hospital_km, a.done_km + step)
                a.lat, a.lon = self._along(a.hospital_segs, a.done_km)
                if a.done_km >= a.hospital_km:
                    a.state = "at_hospital"
                    self.busy_bases.discard(a.base)
                    self._feed("ambulance", f"Ambulance {a.id} reached {a.hospital}")

    def _along(self, segs, km):
        for rid, s0, s1 in segs:
            seg = abs(s1 - s0)
            if km <= seg:
                return self.net.routes[rid].point_at(s0 + (1 if s1 >= s0 else -1) * km)
            km -= seg
        rid, _, s1 = segs[-1]
        return self.net.routes[rid].point_at(s1)

    # ------------------------------------------------------------ minutes saved
    def _baseline(self, s: Session) -> dict:
        """Without resQbox: someone has to find the crash, drive to a signal and call."""
        to_signal = 0.0
        if not s.in_network:
            r = self.net.routes[s.pos.route]
            best = None
            for d in (-1, 1):
                k = s.pos.s
                while 0 <= k <= r.length:
                    if self.in_network(*r.point_at(k)):
                        dist = abs(k - s.pos.s)
                        best = dist if best is None else min(best, dist)
                        break
                    k += d * 0.2
            to_signal = best if best is not None else 10.0
        drive_min = to_signal / BASELINE_DRIVE_KMH * 60
        return {"discovery_min": BASELINE_DISCOVERY_MIN, "to_signal_km": round(to_signal, 1),
                "drive_min": round(drive_min, 1), "call_min": BASELINE_CALL_MIN,
                "total_min": round(BASELINE_DISCOVERY_MIN + drive_min + BASELINE_CALL_MIN, 1)}

    def outcome(self, s: Session) -> dict:
        amb = next((a for a in self.ambulances.values() if a.session_id == s.id), None)
        resq_alert_min = (s.t_station - s.t_crash) / 60 if s.t_station else None
        out = {"baseline": s.baseline, "resq_alert_min": round(resq_alert_min, 2) if resq_alert_min is not None else None}
        if resq_alert_min is not None:
            out["minutes_saved"] = round(s.baseline["total_min"] - resq_alert_min, 1)
        if amb:
            amb_min = amb.total_km / AMBULANCE_KMH * 60
            hosp_min = amb.hospital_km / AMBULANCE_KMH * 60
            rest = amb_min + SCENE_MIN + hosp_min
            out["golden_hour"] = {
                "ambulance_min": round(amb_min, 1), "scene_min": SCENE_MIN, "to_hospital_min": round(hosp_min, 1),
                "with_resqbox_min": round((resq_alert_min or 0) + rest, 1),
                "without_min": round(s.baseline["total_min"] + rest, 1), "hospital": amb.hospital}
        return out

    # ------------------------------------------------------------ snapshot
    def _eta_live(self, s: Session):
        """The box counts down the ETA it was sent, the same way the station does, so both match."""
        amb = next((a for a in self.ambulances.values() if a.session_id == s.id), None)
        if s.state != "confirmed" or amb is None:
            return None
        if amb.state == "to_scene":
            return round(max(0.0, amb.total_km - amb.done_km) / AMBULANCE_KMH * 60, 1)
        return 0.0

    def _popup_km(self, p: Popup) -> float:
        """How far the helper is from the crash now (it shrinks while an accepted helper drives there)."""
        v, s = self.vehicles.get(p.vehicle_id), self.sessions.get(p.session_id)
        if v is None or s is None or p.state != "accepted":
            return p.distance_km
        return round(distance_km(v.lat, v.lon, s.lat, s.lon), 2)

    def _carry_state(self, p: Popup) -> dict:
        v, s = self.vehicles[p.vehicle_id], self.sessions[p.session_id]
        pk = v.carry.get((s.device, s.msg_id), [])
        alert_raw = [r for r in pk if peek_header(r)[0] is PacketType.ALERT]
        carry = "uploaded" if alert_raw and all(r in v.uploaded for r in alert_raw) else (
            "carrying" if alert_raw else "none")
        relaying = any(k[1] == s.device and k[2] == s.msg_id for k in v.relayed)
        return {"carry": carry, "relaying": relaying, "in_network": v.in_network}

    def static_snapshot(self) -> dict:
        return {
            "region": region.REGION_NAME, "center": region.CENTER, "road_source": self.road_source,
            "routes": [{"id": r.id, "name": r.name, "points": r.points} for r in self.net.routes.values()],
            "waypoints": {k: v[1] for k, v in region.ROUTE_WAYPOINTS.items()},
            "zones": [{"name": z.name, "polygon": z.polygon} for z in self.zones],
            "bases": [{"name": n, "lat": self.net.latlon(p)[0], "lon": self.net.latlon(p)[1]} for n, p in self.bases],
            "hospitals": [{"name": n, "lat": self.net.latlon(p)[0], "lon": self.net.latlon(p)[1], "trauma": t}
                          for n, p, t in self.hospitals],
            "crash_types": CRASH_TYPES, "hw_crash_type": "Real ESP32 firmware (Wokwi)", "terrains": TERRAIN_RANGE_KM, "zone_sizes": list(ZONE_SIZES),
            "assumptions": {"discovery_min": BASELINE_DISCOVERY_MIN, "drive_kmh": BASELINE_DRIVE_KMH,
                            "call_min": BASELINE_CALL_MIN, "ambulance_kmh": AMBULANCE_KMH, "scene_min": SCENE_MIN},
        }

    def snapshot(self) -> dict:
        user = next((v for v in self.vehicles.values() if v.is_user), None)
        wait = self.sat.wait_for_pass(self.t)
        return {
            "t": self.t, "speedup": self.speedup,
            "user_in_network": user.in_network if user else True,
            "vehicles": [{"id": v.id, "name": v.name, "kind": v.kind, "lat": v.lat, "lon": v.lon,
                          "heading": v.heading, "state": v.state, "in_network": v.in_network, "is_user": v.is_user, "board": v.board,
                          "asleep": v.board and time.time() - self.board_seen.get(v.id, time.time()) > BOARD_ASLEEP_S,
                          "speed": v.speed_kmh, "held": v.held, "carrying": len(v.carry), "relaying": len(v.confirmations)}
                         for v in self.vehicles.values()],
            "sessions": [{**{k: getattr(s, k) for k in (
                "id", "vehicle_id", "crash_type", "t_crash", "lat", "lon", "in_network", "peak_g", "tilt", "state",
                "window_end", "msg_id", "retries", "t_sent", "t_station", "t_confirmed", "confirmed_via", "eta_min",
                "alert_id", "uploaded_by", "hardware")},
                          "vehicle": self.vehicles[s.vehicle_id].name if s.vehicle_id in self.vehicles else "?",
                          "flags": flag_names(s.flags), "volunteers": [self.vehicles[x].name for x in s.volunteers
                                                                       if x in self.vehicles],
                          "log": s.log[-14:], "outcome": self.outcome(s),
                          "remaining": max(0.0, s.window_end - self.t) if s.state == "countdown" else 0,
                          "lora_off": s.lora_off, "eta_live": self._eta_live(s)}
                         for s in self.sessions.values()],
            "popups": [{"vehicle_id": p.vehicle_id, "session_id": p.session_id, "state": p.state,
                        "vehicle": self.vehicles[p.vehicle_id].name if p.vehicle_id in self.vehicles else "?",
                        "crash_vehicle": self.vehicles[self.sessions[p.session_id].vehicle_id].name,
                        "distance_km": self._popup_km(p), "bearing": round(p.bearing), "compass": compass(p.bearing),
                        "vehicle_state": self.vehicles[p.vehicle_id].state if p.vehicle_id in self.vehicles else "?",
                        "flags": flag_names(self.sessions[p.session_id].flags), "hops": p.hops,
                        "board": bool(getattr(self.vehicles.get(p.vehicle_id), "board", False)),
                        **self._carry_state(p)}
                       for p in self.popups.values() if p.vehicle_id in self.vehicles],
            "ambulances": [{"id": a.id, "base": a.base, "hospital": a.hospital, "state": a.state, "lat": a.lat,
                            "lon": a.lon, "session_id": a.session_id,
                            "eta_min": round(max(0.0, a.total_km - a.done_km) / AMBULANCE_KMH * 60, 1)
                            if a.state == "to_scene" else None,
                            "path": self.net.polyline(a.segs if a.state == "to_scene" else a.hospital_segs, 0.2)}
                           for a in self.ambulances.values()],
            "sat": {"loss": self.sat.loss, "blocked": self.sat.blocked, "satellites": self.sat.satellites,
                    "in_view": (not self.sat.blocked) and wait == 0, "next_pass_s": round(wait),
                    "pass_window_s": self.sat.pass_window_s, "period_s": round(self.sat.pass_period()),
                    "delay": [self.sat.delay_min, self.sat.delay_max], "stats": self.sat_stats},
            "lora": {"range_km": self.lora_range_km, "sf": self.lora_sf, "terrain": self.terrain,
                     "max_hops": self.max_hops},
            "zone_size": self.zone_size,
            "links": [(round(self.t - t, 1), a, b, h) for (t, a, b, h) in self.links if self.t - t < 6],
            "feed": self.feed[-40:],
        }
