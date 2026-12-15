"""Tiny asyncio UDP helpers shared by the simulators and virtual nodes."""
from __future__ import annotations

import asyncio
import json
from typing import Callable


class UDPEndpoint(asyncio.DatagramProtocol):
    def __init__(self, on_datagram: Callable[[bytes, tuple], None]):
        self.on_datagram = on_datagram
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.on_datagram(data, addr)

    def error_received(self, exc):  # e.g. ICMP port unreachable when a node is down
        pass

    def send(self, data: bytes, addr: tuple) -> None:
        if self.transport is not None:
            self.transport.sendto(data, addr)


async def open_udp(on_datagram, local=("127.0.0.1", 0)) -> UDPEndpoint:
    loop = asyncio.get_running_loop()
    _, proto = await loop.create_datagram_endpoint(lambda: UDPEndpoint(on_datagram), local_addr=local)
    return proto


async def udp_request(addr: tuple, payload: dict, timeout: float = 1.0) -> dict | None:
    """Send one JSON datagram and wait for one JSON reply (control ports)."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()

    def got(data, _addr):
        if not fut.done():
            fut.set_result(data)

    ep = await open_udp(got)
    try:
        ep.send(json.dumps(payload).encode(), addr)
        return json.loads(await asyncio.wait_for(fut, timeout))
    except (asyncio.TimeoutError, ValueError):
        return None
    finally:
        ep.transport.close()
