"""MQTT bridge for black boxes that cannot reach the server over HTTPS (e.g. the Wokwi simulator,
whose shared internet gateway the hosting edge may refuse).

The box publishes each signed packet, as hex text, to a public MQTT broker:
    resqbox/v1/<room>/up        payload: "<hex>"    a signed packet
                                         "hello"    asks for the time (and says the box is on)
                                         "live"     the box is still on (every 10 s)
                                         "hit"      the box felt an impact: your car stops on the map
                                         "armed"    the box was reset: your crashed car may drive again
and listens on
    resqbox/v1/<room>/down      payload: "ack <hex>"  (station-signed confirmation)
                                         "time <unix seconds>"
                                         "rej <reason>"
                                         "gps <lat> <lon> <km/h>"  every second: the box's GPS is
                                                   your ★ car on the map (the map is the world)

Plain MQTT is fine here: every packet carries its HMAC tag and the ground station checks it
exactly as on every other path, so anyone can publish to the topic but nobody can forge an
alert or a confirmation. Enabled with RESQBOX_MQTT=1 (broker: RESQBOX_MQTT_HOST, default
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

    BOX_TIMEOUT_S = 60.0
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

    def _on_message(self, client, userdata, msg):
        parts = msg.topic.split("/")
        if len(parts) != 4 or not ROOM_RE.fullmatch(parts[2]):
            return
        text = msg.payload.decode("ascii", "replace").strip()
        self.loop.call_soon_threadsafe(self._handle, parts[2], text)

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
            fix = world.hardware_gps() if world is not None else None
            if fix:
                self.client.publish(f"resqbox/v1/{room}/down", "gps %.6f %.6f %.1f" % fix)

    def _handle(self, room: str, text: str):
        down = f"resqbox/v1/{room}/down"
        if text in ("hello", "live", "hit", "armed") or text.startswith("pos "):
            self.boxes[room] = time.monotonic()
            world = self.rooms.get(room)
            if text == "hello":
                self.client.publish(down, f"time {int(time.time())}")
            elif text == "hit" and world is not None:
                world.hardware_hit()
            elif text == "armed" and world is not None:
                world.hardware_armed()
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
        world.hw_push = lambda ack, down=down: self.client.publish(down, f"ack {ack.hex()}")
        res = world.hardware_uplink(raw, via="MQTT")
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
