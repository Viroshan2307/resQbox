"""Road geometry: polylines with distance along them, a tiny road graph for routing
between routes that share an endpoint, and no-network zones as polygons."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..geo import bearing_deg, distance_km

JOIN_KM = 0.15   # route endpoints closer than this are the same junction


@dataclass
class Route:
    id: str
    name: str
    points: list[tuple[float, float]]           # (lat, lon)
    cum: list[float] = field(default_factory=list)   # km from the start to each point

    def __post_init__(self):
        self.recompute()

    def recompute(self):
        self.cum = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            self.cum.append(self.cum[-1] + distance_km(*a, *b))

    @property
    def length(self) -> float:
        return self.cum[-1]

    def point_at(self, s: float) -> tuple[float, float]:
        s = min(max(s, 0.0), self.length)
        lo, hi = 0, len(self.cum) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.cum[mid] <= s:
                lo = mid
            else:
                hi = mid
        seg = self.cum[hi] - self.cum[lo]
        f = 0.0 if seg <= 0 else (s - self.cum[lo]) / seg
        (a1, o1), (a2, o2) = self.points[lo], self.points[hi]
        return (a1 + f * (a2 - a1), o1 + f * (o2 - o1))

    def heading_at(self, s: float, direction: int = 1) -> float:
        a = self.point_at(s)
        b = self.point_at(s + 0.05 * direction)
        return bearing_deg(*a, *b) if a != b else 0.0

    def nearest_s(self, lat: float, lon: float) -> tuple[float, float]:
        """(distance along route, distance off route) of the closest point, sampled every ~50 m."""
        best = (0.0, 1e9)
        n = max(2, int(self.length / 0.05))
        for i in range(n + 1):
            s = self.length * i / n
            d = distance_km(lat, lon, *self.point_at(s))
            if d < best[1]:
                best = (s, d)
        return best


@dataclass
class Pos:
    route: str
    s: float


class RoadNetwork:
    def __init__(self, routes: list[Route]):
        self.routes = {r.id: r for r in routes}
        self._build_graph()

    def _build_graph(self):
        # nodes = route endpoints, merged when they coincide
        self.nodes: list[tuple[float, float]] = []
        self.ends: dict[tuple[str, int], int] = {}   # (route, 0|1) -> node index
        for r in self.routes.values():
            for end, p in ((0, r.points[0]), (1, r.points[-1])):
                idx = next((i for i, q in enumerate(self.nodes) if distance_km(*p, *q) < JOIN_KM), None)
                if idx is None:
                    self.nodes.append(p)
                    idx = len(self.nodes) - 1
                self.ends[(r.id, end)] = idx
        n = len(self.nodes)
        INF = float("inf")
        self.dist = [[0.0 if i == j else INF for j in range(n)] for i in range(n)]
        self.next = [[j if i == j else None for j in range(n)] for i in range(n)]
        self.edge = {}
        for r in self.routes.values():
            a, b = self.ends[(r.id, 0)], self.ends[(r.id, 1)]
            if r.length < self.dist[a][b]:
                self.dist[a][b] = self.dist[b][a] = r.length
                self.next[a][b], self.next[b][a] = b, a
                self.edge[(a, b)] = (r.id, 0.0, r.length)
                self.edge[(b, a)] = (r.id, r.length, 0.0)
        for k in range(n):
            for i in range(n):
                for j in range(n):
                    if self.dist[i][k] + self.dist[k][j] < self.dist[i][j]:
                        self.dist[i][j] = self.dist[i][k] + self.dist[k][j]
                        self.next[i][j] = self.next[i][k]

    def latlon(self, p: Pos) -> tuple[float, float]:
        return self.routes[p.route].point_at(p.s)

    def locate(self, lat: float, lon: float) -> Pos:
        best = min(((rid, *r.nearest_s(lat, lon)) for rid, r in self.routes.items()), key=lambda x: x[2])
        return Pos(best[0], best[1])

    def _node_path(self, i: int, j: int) -> list[int]:
        if self.next[i][j] is None:
            return []
        path = [i]
        while i != j:
            i = self.next[i][j]
            path.append(i)
        return path

    def path(self, a: Pos, b: Pos) -> tuple[float, list[tuple[str, float, float]]]:
        """Shortest drive from a to b: (km, [(route, s_from, s_to), ...])."""
        best = (float("inf"), [])
        if a.route == b.route:
            best = (abs(b.s - a.s), [(a.route, a.s, b.s)])
        ra, rb = self.routes[a.route], self.routes[b.route]
        for ea in (0, 1):
            for eb in (0, 1):
                na, nb = self.ends[(a.route, ea)], self.ends[(b.route, eb)]
                mid = self.dist[na][nb]
                if mid == float("inf"):
                    continue
                d1 = a.s if ea == 0 else ra.length - a.s
                d2 = b.s if eb == 0 else rb.length - b.s
                total = d1 + mid + d2
                if total < best[0] - 1e-9:
                    segs = [(a.route, a.s, 0.0 if ea == 0 else ra.length)]
                    nodes = self._node_path(na, nb)
                    for u, v in zip(nodes, nodes[1:]):
                        segs.append(self.edge[(u, v)])
                    segs.append((b.route, 0.0 if eb == 0 else rb.length, b.s))
                    best = (total, [sg for sg in segs if abs(sg[2] - sg[1]) > 1e-9] or [(b.route, b.s, b.s)])
        return best

    def polyline(self, segs: list[tuple[str, float, float]], step_km: float = 0.1) -> list[tuple[float, float]]:
        out = []
        for rid, s0, s1 in segs:
            r = self.routes[rid]
            n = max(1, int(abs(s1 - s0) / step_km))
            out += [r.point_at(s0 + (s1 - s0) * i / n) for i in range(n + 1)]
        return out


# ---------------------------------------------------------------- zones
def _offset(lat, lon, d_km, brg_deg):
    dlat = d_km / 111.32 * math.cos(math.radians(brg_deg))
    dlon = d_km / (111.32 * math.cos(math.radians(lat))) * math.sin(math.radians(brg_deg))
    return (lat + dlat, lon + dlon)


def convex_hull(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def point_in_polygon(lat: float, lon: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        (y1, x1), (y2, x2) = poly[i], poly[(i + 1) % n]
        if (y1 > lat) != (y2 > lat):
            x = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x:
                inside = not inside
    return inside


@dataclass
class DeadZone:
    name: str
    polygon: list[tuple[float, float]]

    def contains(self, lat, lon) -> bool:
        return point_in_polygon(lat, lon, self.polygon)


def zone_along(route: Route, name: str, f0: float, f1: float, margin_km: float = 1.0) -> DeadZone:
    """A no-network zone covering the route between fractions f0 and f1 of its length."""
    pts = []
    s0, s1 = route.length * f0, route.length * f1
    n = max(4, int((s1 - s0) / 0.3))
    for i in range(n + 1):
        lat, lon = route.point_at(s0 + (s1 - s0) * i / n)
        for b in range(0, 360, 30):
            pts.append(_offset(lat, lon, margin_km, b))
    return DeadZone(name, convex_hull(pts))
