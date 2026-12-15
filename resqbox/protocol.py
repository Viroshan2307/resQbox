"""resQbox wire format.

Every packet starts with the same 11-byte header and ends with an 8-byte
integrity tag (HMAC-SHA256 over everything before it, truncated to 8 bytes,
keyed with the sending/receiving device's key). All integers are big-endian.

Header (11 bytes):
    type       u8    0x01 flash alert, 0x02 full report, 0x03 ack
    device_id  u32   the black box the packet is about
    msg_id     u16   unique per crash event (retries reuse it)
    time       u32   unix seconds when the packet was first built

FLASH ALERT (type 0x01) = 30 bytes
    header(11) lat_e7 i32 | lon_e7 i32 | flags u8 | seq u8 | retry u8 | tag(8)

FULL REPORT (type 0x02) = 33 bytes
    header(11) peak_g_x100 u16 | speed_before_kmh_x10 u16 | tilt_deg u8 |
    vehicle_type u8 | occupants u8 | hazardous_cargo u8 | battery_pct u8 |
    min_speed_after_kmh u8 | detect_ms u16 | seq u8 | retry u8 | tag(8)

ACK (type 0x03) = 25 bytes
    header(11, msg_id = the alert being acknowledged) status u8 |
    eta_min u8 | responder_id u32 | tag(8)
"""
from __future__ import annotations

import hashlib
import hmac
import struct
from dataclasses import dataclass, field, asdict
from enum import IntEnum, IntFlag

TAG_LEN = 8
HEADER_FMT = ">BIHI"          # type, device_id, msg_id, time
HEADER_LEN = struct.calcsize(HEADER_FMT)  # 11

ALERT_BODY_FMT = ">iiBBB"     # lat_e7, lon_e7, flags, seq, retry
REPORT_BODY_FMT = ">HHBBBBBBHBB"  # see FullReport
ACK_BODY_FMT = ">BBI"         # status, eta_min, responder_id

ALERT_LEN = HEADER_LEN + struct.calcsize(ALERT_BODY_FMT) + TAG_LEN    # 30
REPORT_LEN = HEADER_LEN + struct.calcsize(REPORT_BODY_FMT) + TAG_LEN  # 33
ACK_LEN = HEADER_LEN + struct.calcsize(ACK_BODY_FMT) + TAG_LEN        # 25


class PacketType(IntEnum):
    ALERT = 0x01
    REPORT = 0x02
    ACK = 0x03


class CrashFlags(IntFlag):
    NONE = 0
    IMPACT = 0x01
    ROLLOVER = 0x02
    SUDDEN_STOP = 0x04
    GPS_STALE = 0x08      # position is the last good fix, not a live one
    MANUAL_SOS = 0x10     # occupant pressed SOS instead of auto-detect


class AckStatus(IntEnum):
    RECEIVED = 1             # ground station has it
    DISPATCHED = 2           # ambulance dispatched, eta_min valid
    VOLUNTEER_ACCEPTED = 3   # a nearby volunteer is coming (sent over LoRa)
    VOLUNTEER_STANDBY = 4    # someone else accepted; other volunteers stand by


class VehicleType(IntEnum):
    UNKNOWN = 0
    TWO_WHEELER = 1
    CAR = 2
    BUS = 3
    TRUCK = 4
    AUTO_RICKSHAW = 5


class IntegrityError(ValueError):
    """Tag did not match: packet is forged, corrupted or from an unknown key."""


def compute_tag(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()[:TAG_LEN]


def _seal(key: bytes, body: bytes) -> bytes:
    return body + compute_tag(key, body)


def verify(key: bytes, raw: bytes) -> bool:
    if len(raw) <= TAG_LEN:
        return False
    return hmac.compare_digest(compute_tag(key, raw[:-TAG_LEN]), raw[-TAG_LEN:])


def peek_header(raw: bytes) -> tuple[PacketType, int, int, int]:
    """Read type, device_id, msg_id, time without checking the tag."""
    if len(raw) < HEADER_LEN + TAG_LEN:
        raise ValueError(f"packet too short ({len(raw)} bytes)")
    t, dev, msg, ts = struct.unpack_from(HEADER_FMT, raw, 0)
    return PacketType(t), dev, msg, ts


@dataclass
class FlashAlert:
    device_id: int
    msg_id: int
    time: int
    lat: float
    lon: float
    flags: CrashFlags
    seq: int = 0
    retry: int = 0
    type: PacketType = field(default=PacketType.ALERT, init=False)

    def encode(self, key: bytes) -> bytes:
        body = struct.pack(HEADER_FMT, PacketType.ALERT, self.device_id, self.msg_id, self.time)
        body += struct.pack(ALERT_BODY_FMT, round(self.lat * 1e7), round(self.lon * 1e7),
                            int(self.flags), self.seq & 0xFF, min(self.retry, 255))
        out = _seal(key, body)
        assert len(out) == ALERT_LEN
        return out

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = "alert"
        d["flags"] = flag_names(self.flags)
        return d


@dataclass
class FullReport:
    device_id: int
    msg_id: int
    time: int
    peak_g: float
    speed_before_kmh: float
    tilt_deg: int
    vehicle_type: VehicleType
    occupants: int
    hazardous_cargo: bool
    battery_pct: int
    min_speed_after_kmh: int
    detect_ms: int            # impact-to-decision time inside the box
    seq: int = 0
    retry: int = 0
    type: PacketType = field(default=PacketType.REPORT, init=False)

    def encode(self, key: bytes) -> bytes:
        body = struct.pack(HEADER_FMT, PacketType.REPORT, self.device_id, self.msg_id, self.time)
        body += struct.pack(
            REPORT_BODY_FMT,
            min(round(self.peak_g * 100), 0xFFFF),
            min(round(self.speed_before_kmh * 10), 0xFFFF),
            max(0, min(int(self.tilt_deg), 180)),
            int(self.vehicle_type),
            min(self.occupants, 255),
            1 if self.hazardous_cargo else 0,
            max(0, min(self.battery_pct, 100)),
            max(0, min(int(self.min_speed_after_kmh), 255)),
            min(self.detect_ms, 0xFFFF),
            self.seq & 0xFF,
            min(self.retry, 255),
        )
        out = _seal(key, body)
        assert len(out) == REPORT_LEN
        return out

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = "report"
        d["vehicle_type"] = VehicleType(self.vehicle_type).name.lower()
        return d


@dataclass
class Ack:
    device_id: int
    msg_id: int
    time: int
    status: AckStatus
    eta_min: int = 0
    responder_id: int = 0     # 0 = ground station, else volunteer node id
    type: PacketType = field(default=PacketType.ACK, init=False)

    def encode(self, key: bytes) -> bytes:
        body = struct.pack(HEADER_FMT, PacketType.ACK, self.device_id, self.msg_id, self.time)
        body += struct.pack(ACK_BODY_FMT, int(self.status), min(self.eta_min, 255), self.responder_id)
        out = _seal(key, body)
        assert len(out) == ACK_LEN
        return out

    def to_dict(self) -> dict:
        d = asdict(self)
        d["type"] = "ack"
        d["status"] = AckStatus(self.status).name.lower()
        return d


Packet = FlashAlert | FullReport | Ack

_EXPECTED_LEN = {PacketType.ALERT: ALERT_LEN, PacketType.REPORT: REPORT_LEN, PacketType.ACK: ACK_LEN}


def decode(raw: bytes, key: bytes | None) -> Packet:
    """Decode a packet. If key is given the tag is checked first (IntegrityError on mismatch).
    Pass key=None only to inspect an untrusted packet (e.g. to log a rejected one)."""
    ptype, dev, msg, ts = peek_header(raw)
    if len(raw) != _EXPECTED_LEN[ptype]:
        raise ValueError(f"{ptype.name} must be {_EXPECTED_LEN[ptype]} bytes, got {len(raw)}")
    if key is not None and not verify(key, raw):
        raise IntegrityError(f"bad integrity tag on {ptype.name} from device {dev:#010x}")
    body = raw[HEADER_LEN:-TAG_LEN]
    if ptype is PacketType.ALERT:
        lat, lon, flags, seq, retry = struct.unpack(ALERT_BODY_FMT, body)
        return FlashAlert(dev, msg, ts, lat / 1e7, lon / 1e7, CrashFlags(flags), seq, retry)
    if ptype is PacketType.REPORT:
        (g, spd, tilt, vt, occ, cargo, batt, minspd, dms, seq, retry) = struct.unpack(REPORT_BODY_FMT, body)
        return FullReport(dev, msg, ts, g / 100, spd / 10, tilt, VehicleType(vt), occ, bool(cargo),
                          batt, minspd, dms, seq, retry)
    status, eta, responder = struct.unpack(ACK_BODY_FMT, body)
    return Ack(dev, msg, ts, AckStatus(status), eta, responder)


def flag_names(flags: int) -> list[str]:
    return [f.name.lower() for f in CrashFlags if f and f.value & flags]


def demo_key(device_id: int) -> bytes:
    """Deterministic per-device key for the prototype ONLY.
    Real devices get a random 32-byte key provisioned at the factory."""
    return hashlib.sha256(b"resqbox-demo-key:" + device_id.to_bytes(4, "big")).digest()


# ---------------------------------------------------------------- byte-level breakdown
_HEADER_FIELDS = [("type", 1, "packet type"), ("device_id", 4, "device ID"),
                  ("msg_id", 2, "message ID"), ("time", 4, "unix time")]
_BODY_FIELDS = {
    PacketType.ALERT: [("lat_e7", 4, "latitude ×10⁷"), ("lon_e7", 4, "longitude ×10⁷"), ("flags", 1, "crash flags"),
                       ("seq", 1, "sequence"), ("retry", 1, "retry count")],
    PacketType.REPORT: [("peak_g_x100", 2, "peak g ×100"), ("speed_before_x10", 2, "speed before ×10 (km/h)"),
                        ("tilt_deg", 1, "tilt (°)"), ("vehicle_type", 1, "vehicle type"), ("occupants", 1, "occupants"),
                        ("hazardous_cargo", 1, "hazardous cargo"), ("battery_pct", 1, "battery %"),
                        ("min_speed_after", 1, "speed after (km/h)"), ("detect_ms", 2, "detection time (ms)"),
                        ("seq", 1, "sequence"), ("retry", 1, "retry count")],
    PacketType.ACK: [("status", 1, "status"), ("eta_min", 1, "ETA (min)"), ("responder_id", 4, "responder ID")],
}


def explain(raw: bytes) -> list[dict]:
    """Split a packet into its fields, for showing exactly what goes over the air:
    [{"name", "label", "offset", "size", "hex", "value"}...]. The last entry is the HMAC tag."""
    ptype = PacketType(raw[0])
    out, off = [], 0
    for name, size, label in _HEADER_FIELDS + _BODY_FIELDS[ptype]:
        chunk = raw[off:off + size]
        val = int.from_bytes(chunk, "big", signed=name in ("lat_e7", "lon_e7"))
        shown: object = val
        if name == "type":
            shown = ptype.name
        elif name in ("device_id", "responder_id"):
            shown = f"{val:08X}"
        elif name in ("lat_e7", "lon_e7"):
            shown = f"{val / 1e7:.7f}°"
        elif name == "flags":
            shown = ", ".join(flag_names(CrashFlags(val))) or "none"
        elif name == "peak_g_x100":
            shown = f"{val / 100:.2f} g"
        elif name == "speed_before_x10":
            shown = f"{val / 10:.1f} km/h"
        elif name == "vehicle_type":
            shown = VehicleType(val).name.lower() if val in VehicleType._value2member_map_ else val
        elif name == "hazardous_cargo":
            shown = "yes" if val else "no"
        elif name == "status":
            shown = AckStatus(val).name.lower() if val in AckStatus._value2member_map_ else val
        out.append({"name": name, "label": label, "offset": off, "size": size, "hex": chunk.hex(" "), "value": shown})
        off += size
    out.append({"name": "tag", "label": "HMAC-SHA256 tag (8 B)", "offset": off, "size": len(raw) - off,
                "hex": raw[off:].hex(" "), "value": "signed with the box's key"})
    return out
