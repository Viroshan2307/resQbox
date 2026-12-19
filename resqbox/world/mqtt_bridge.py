"""MQTT bridge for firmware units that cannot reach the server over HTTPS (e.g. the Wokwi simulator,
whose shared internet gateway the hosting edge may refuse), and the shared LoRa "air".

Crash box (one per room):
    resqbox/v1/<room>/up        "<hex>"      a signed packet over its satellite / mobile modem
                                "tx <hops> <hex>"  the same bytes from its own LoRa radio (newer firmware)
                                "hello" / "hello air"  asks for the time ("air": it has a LoRa radio)
                                "live" (every 10 s)  "hit" (impact: your car stops)  "armed"
    resqbox/v1/<room>/down      "ack <hex>"  station-signed confirmation (satellite / mobile downlink)
                                "time <unix>"  "rej <reason>"
                                "gps <lat> <lon> <km/h>"  your ★ car on the map, every second
                                "rx <hops> <hex>"  what its LoRa radio hears on the shared air

Volunteer unit <id> (8 hex digits, 5Exxxxxx):
    resqbox/v1/<room>/n/<id>/up    "vhello <km>"  joins, parked about <km> from your ★ car
                                   "live"  "tx <hops> <hex>"  (its LoRa radio)
                                   "gw <hex>"  upload over its mobile signal (gateway)
                                   "pos <lat> <lon>"  real board with its own GPS
    resqbox/v1/<room>/n/<id>/down  "time <unix>"
                                   "gps <lat> <lon> <km/h> <net 0/1> <LoRa range km> <max hops>"
                                   "rx <hops> <hex>"  "ack <hex>"  (station reply to its upload)

The air itself is the simulation's LoRa model (range by terrain, loss, hop limit, relays by the
map's vehicles), so units, the crash box and the map's cars all hear each other the same way.
Plain MQTT is fine: every packet carries its HMAC tag and the ground station checks it exactly
as on every other path. Enabled with RESQBOX_MQTT=1 (broker: RESQBOX_MQTT_HOST, default
broker.hivemq.com, port RESQBOX_MQTT_PORT, default 1883).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
import uuid

log = logging.getLogger("resqbox.mqtt")
TOPIC_UP = "resqbox/v1/+/up"
TOPIC_NODE_UP = "resqbox/v1/+/n/+/up"
NODE_RE = re.compile(r"[0-9a-fA-F]{8}")
ROOM_RE = re.compile(r"[A-Za-z0-9-]{3,24}")
HEX_RE = re.compile(r"[0-9a-fA-F]{2,256}")


def enabled() -> bool:
    """On by default when hosted on Render (it sets RENDER=true); RESQBOX_MQTT=1/0 forces it."""
    v = os.environ.get("RESQBOX_MQTT")
    return v == "1" if v is not None else bool(os.environ.get("RENDER"))


class MqttBridge:
    def __init__(self, get_world, loop: asyncio.AbstractEventLoop, host: str | None = None, port: int | None = None,
                 rooms: dict | None = None):
        import paho.mqtt.client as mqtt
        self.get_world = get_world
        self.rooms = rooms if rooms is not None else {}
        self.loop = loop
        self.host = host or os.environ.get("RESQBOX_MQTT_HOST", "broker.hivemq.com")
        self.port = int(port or os.environ.get("RESQBOX_MQTT_PORT", 1883))
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"resqbox-gs-{uuid.uuid4().hex[:8]}")
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(1, 30)
        self.received = 0
        self.boxes: dict[str, float] = {}     # room -> when its box last spoke (monotonic s)
        self.box_air: set[str] = set()        # rooms whose box has its own LoRa radio
        self.nodes: dict[tuple[str, int], list] = {}   # (room, id) -> [last seen, km asked for]
        self.last_box: dict[str, str] = {}    # room -> what happened to the box's last packet (for /healthz)
        self.errors: list[str] = []           # last few errors while handling a message (for /healthz)

    BOX_TIMEOUT_S = 300.0      # the box: stop sending it map GPS (a slow Wokwi run talks rarely)
    NODE_TIMEOUT_S = 600.0     # a unit stays on the map this long without a word (Wokwi slows background tabs)
    GPS_EVERY_S = 1.0

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        self.loop.call_later(self.GPS_EVERY_S, self._gps_tick)
        log.warning("MQTT bridge: %s:%s topic %s", self.host, self.port, TOPIC_UP)

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()

    # paho thread -------------------------------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        client.subscribe(TOPIC_UP, qos=0)
        client.subscribe(TOPIC_NODE_UP, qos=0)

    def _on_message(self, client, userdata, msg):
        parts = msg.topic.split("/")
        if len(parts) < 4 or not ROOM_RE.fullmatch(parts[2]):
            return
        text = msg.payload.decode("ascii", "replace").strip()[:600]
        if len(parts) == 4:
            self.loop.call_soon_threadsafe(self._safe, self._handle, parts[2], text)
        elif len(parts) == 6 and parts[3] == "n" and NODE_RE.fullmatch(parts[4]):
            self.loop.call_soon_threadsafe(self._safe, self._handle_node, parts[2], int(parts[4], 16), text)

    def _safe(self, fn, *args):
        """One bad message must never stop the others; say what went wrong (Render log, /healthz, map feed)."""
        try:
            fn(*args)
        except Exception as e:      # pragma: no cover (logged)
            log.exception("MQTT message %r failed", str(args[-1])[:60])
            self.errors = (self.errors + [f"{type(e).__name__}: {e}"[:160]])[-5:]
            world = self.rooms.get(args[0])
            if world is not None:
                world._feed("info", f"Server error while handling a Wokwi message: {type(e).__name__}: {e}"[:200])

    # event loop (same thread as the simulation) --------------------------------
    def _gps_tick(self):
        """Every second, tell each box that is on where its car is on the map."""
        try:
            self.push_gps()
        finally:
            self.loop.call_later(self.GPS_EVERY_S, self._gps_tick)

    def push_gps(self):
        now = time.monotonic()
        for room, seen in list(self.boxes.items()):
            if now - seen > self.BOX_TIMEOUT_S:
                del self.boxes[room]
                continue
            world = self.rooms.get(room)          # only a map someone has open
            if world is None:
                continue
            self._wire(world, room)
            fix = world.hardware_gps()
            if fix:
                self.client.publish(f"resqbox/v1/{room}/down", "gps %.6f %.6f %.1f" % fix)
        for (room, node), (seen, km, name) in list(self.nodes.items()):
            world = self.rooms.get(room)
            if now - seen > self.NODE_TIMEOUT_S:
                del self.nodes[(room, node)]
                if world is not None:
                    world.board_gone(node)
                continue
            if world is None:
                continue
            self._wire(world, room)
            if node not in world.vehicles:         # map was reset: the unit is still on, put it back
                world.add_board(node, km, name)
            fix = world.board_gps(node)
            if fix:
                self.client.publish(self._node_down(room, node), "gps %.6f %.6f %.1f %d %.1f %d" % fix)

    @staticmethod
    def _node_down(room: str, node: int) -> str:
        return f"resqbox/v1/{room}/n/{node:08X}/down"

    def _wire(self, world, room: str):
        """Give a room's world its links to the firmware units."""
        down = f"resqbox/v1/{room}/down"
        world.hw_air = room in self.box_air
        world.hw_push = lambda ack, down=down: self.client.publish(down, f"ack {ack.hex()}")
        world.air_push = lambda node, text, room=room: self.client.publish(
            f"resqbox/v1/{room}/down" if node is None else self._node_down(room, node), text)

    @staticmethod
    def _tx(text: str):
        """ "tx <hops> <hex>" -> (hops, bytes) or None."""
        f = text.split()
        if len(f) != 3 or not f[1].isdigit() or not HEX_RE.fullmatch(f[2]) or len(f[2]) % 2:
            return None
        return min(int(f[1]), 15), bytes.fromhex(f[2])

    def _handle_node(self, room: str, node: int, text: str):
        """A volunteer unit (firmware) in a room."""
        from .engine import BOARD_FIRST, BOARD_LAST
        if not BOARD_FIRST <= node <= BOARD_LAST:
            return
        down = self._node_down(room, node)
        if text.startswith("vhello"):
            f = text.split(None, 2)                  # vhello <km> [name, e.g. "Volunteer 1"]
            try:
                km = max(0.1, min(float(f[1]), 30.0)) if len(f) > 1 else 1.0
            except ValueError:
                km = 1.0
            name = re.sub(r"[^\w .\-]", "", f[2])[:24].strip() if len(f) > 2 else ""
            self.nodes[(room, node)] = [time.monotonic(), km, name]
            # A Wokwi tab that restarts gets a new id: drop its old copy. Same name = same tab; with no
            # name, an old unit with the same start distance that has gone quiet is taken to be it.
            from .engine import BOARD_ASLEEP_S
            now = time.monotonic()
            ghosts = [k for k, v in self.nodes.items() if k[0] == room and k[1] != node and v[2] == name
                      and (name or (abs(v[1] - km) < 1e-6 and now - v[0] > BOARD_ASLEEP_S))]
            for key in ghosts:
                del self.nodes[key]
                w = self.rooms.get(room)
                if w is not None:
                    w.board_gone(key[1], why="its Wokwi tab restarted with a new id")
            self.client.publish(down, f"time {int(time.time())}")
            world = self.rooms.get(room)
            if world is not None:
                self._wire(world, room)
                world.add_board(node, km, name)
                world.board_seen[node] = time.time()
            return
        if (room, node) not in self.nodes:
            self.client.publish(down, "who")          # server restarted: please say vhello again
            return
        self.nodes[(room, node)][0] = time.monotonic()
        world = self.rooms.get(room)
        if world is None:
            return
        if node not in world.vehicles:          # map was reset: put the unit back at once
            self._wire(world, room)
            world.add_board(node, self.nodes[(room, node)][1], self.nodes[(room, node)][2])
        if node not in world.vehicles:
            return
        world.board_seen[node] = time.time()
        self._wire(world, room)
        if text.startswith("tx "):
            t = self._tx(text)
            if t:
                world.board_tx(node, t[1], t[0])
        elif text == "vreset":
            world.board_reset(node)
        elif text.startswith("gw "):
            h = text[3:].strip()
            if HEX_RE.fullmatch(h) and len(h) % 2 == 0:
                world.board_upload(node, bytes.fromhex(h))
        elif text.startswith("pos "):
            try:
                lat, lon = (float(x) for x in text.split()[1:3])
            except ValueError:
                return
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                world.board_position(node, lat, lon)

    def _handle(self, room: str, text: str):
        down = f"resqbox/v1/{room}/down"
        if text.startswith("tx "):                  # the box's own LoRa radio
            t = self._tx(text)
            if not t or not self._signed_by_firmware_box(t[1]):
                return
            self.boxes[room] = time.monotonic()
            self.box_air.add(room)
            world = self.rooms.get(room)
            if world is not None:
                self._wire(world, room)
                world.hardware_air_tx(t[1], t[0])
            return
        if text in ("hello", "hello air", "live", "hit", "armed", "reset") or text.startswith("pos "):
            self.boxes[room] = time.monotonic()
            world = self.rooms.get(room)
            if text.startswith("hello"):
                if text == "hello air":
                    self.box_air.add(room)
                else:
                    self.box_air.discard(room)
                if world is not None:
                    self._wire(world, room)
                self.client.publish(down, f"time {int(time.time())}")
            elif text == "hit" and world is not None:
                world.hardware_hit()
            elif text == "armed" and world is not None:
                world.hardware_armed()
            elif text == "reset" and world is not None:
                world.reset()                      # RESET on the box = the map's Reset button
                world._feed("info", "RESET pressed on the Wokwi black box: the map starts again")
                self.push_gps()                    # volunteer units back on the map at once
            return                                 # "pos" (older firmware): the map is the world now
        if not HEX_RE.fullmatch(text) or len(text) % 2:
            return
        raw = bytes.fromhex(text)
        if not self._signed_by_firmware_box(raw):
            return
        self.received += 1
        self.boxes[room] = time.monotonic()
        try:
            world = self.get_world(room)
        except Exception:
            return
        self._wire(world, room)
        res = world.hardware_uplink(raw, via="MQTT", lora=not world.hw_air)
        self.last_box[room] = (f"{time.strftime('%H:%M:%S')} UTC {raw.hex()[:8]}.. "
                               + ("ok" if res.get("ok") else f"REJECTED: {res.get('reason', '?')}"))
        if res.get("ack_hex"):
            self.client.publish(down, f"ack {res['ack_hex']}")
        elif not res.get("ok"):
            self.client.publish(down, f"rej {res.get('reason', '')}"[:120])

    @staticmethod
    def _signed_by_firmware_box(raw: bytes) -> bool:
        from ..protocol import demo_key, peek_header, verify
        from .engine import HW_DEVICES
        try:
            _, dev, _, _ = peek_header(raw)
        except Exception:
            return False
        return dev in HW_DEVICES and verify(demo_key(dev), raw)
