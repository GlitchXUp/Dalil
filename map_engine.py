"""Routing (online OSRM + offline A*) and the Qt/JavaScript map view."""
from __future__ import annotations

import heapq
import json
import math
import struct
import threading
import zlib
from array import array
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

import requests
from PySide6.QtCore import QFile, QIODevice, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from offline_tiles import USER_AGENT
from saudi_data import distance_km

OSRM_URL = "https://router.project-osrm.org/route/v1/driving/"
LatLon = tuple[float, float]


class RouteError(Exception):
    """Routing failed; the message is shown to the user."""


# --------------------------------------------------------------------------- route model
@dataclass
class Step:
    icon: str          # depart, straight, left, right, slight-left, slight-right, sharp-*, uturn, ...
    text: str
    name_ar: str = ""
    distance: float = 0.0   # metres from this manoeuvre to the next
    duration: float = 0.0   # seconds
    start: int = 0          # index into Route.coords


@dataclass
class Route:
    coords: list[tuple[float, float]]  # (lon, lat)
    steps: list[Step]
    distance: float
    duration: float
    source: str  # "online" or "offline"
    note: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"coords": self.coords, "distance": self.distance, "duration": self.duration,
                "source": self.source, "steps": [vars(s) for s in self.steps]}


TURN_TEXT = {
    "left": "Turn left", "right": "Turn right", "slight-left": "Bear left", "slight-right": "Bear right",
    "sharp-left": "Turn sharp left", "sharp-right": "Turn sharp right", "uturn": "Make a U-turn",
    "straight": "Continue straight",
}
ORDINALS = ["", "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th"]


def onto(action: str, name: str, word: str = "onto") -> str:
    return f"{action} {word} {name}" if name else action


def format_distance(metres: float) -> str:
    if metres < 950:
        return f"{max(10, round(metres / 10) * 10)} m"
    return f"{metres / 1000:.1f} km" if metres < 99_500 else f"{metres / 1000:,.0f} km"


def format_duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


# --------------------------------------------------------------------------- offline road graph
class RoadGraph:
    """Saudi road network from OpenStreetMap, packed by tools/build_data.py."""

    MAGIC = b"DALILRG1"
    # Share of the posted speed a driver averages, per road class.
    PACE = [0.86, 0.7, 0.82, 0.65, 0.66, 0.6, 0.57, 0.55, 0.52, 0.5]
    MAX_MS = 140 / 3.6 * max(PACE)
    MAX_SNAP_KM = 25.0

    def __init__(self, path: Path):
        raw = path.read_bytes()
        if raw[:8] != self.MAGIC:
            raise ValueError(f"{path.name} is not a Dalil road graph")
        raw = zlib.decompress(raw[8:])
        size = struct.unpack_from("<I", raw)[0]
        head = json.loads(raw[4:4 + size])
        self.grid = head["grid"]
        self.classes = head["classes"]
        self.names: list[list[str]] = head["names"]
        pos = 4 + size
        for name, code, count in head["arrays"]:
            arr = array(code)
            arr.frombytes(raw[pos:pos + count * arr.itemsize])
            pos += count * arr.itemsize
            setattr(self, name, arr)
        self.cost = array("f", (
            length / (speed / 3.6 * self.PACE[cls])
            for length, speed, cls in zip(self.edge_len, self.edge_speed, self.edge_class)))
        # Lets online directions show English names for roads OSRM only labels in Arabic.
        self.english = {ar: en for en, ar, _ in self.names if en and ar}

    def label(self, edge: int) -> tuple[str, str, str]:
        en, ar, ref = self.names[self.edge_name[edge]]
        return en, ar, ref

    def geometry(self, edge: int, backwards: bool = False) -> list[tuple[float, float]]:
        a, b = self.geom_start[edge], self.geom_start[edge + 1]
        pts = [(self.geom_x[i] / 1e6, self.geom_y[i] / 1e6) for i in range(a, b)]
        return pts[::-1] if backwards else pts

    def highways_geojson(self) -> bytes:
        """Motorways and trunk roads, drawn offline where no map tiles are saved."""
        lines = {0: [], 2: []}
        for e in range(len(self.edge_u)):
            cls = self.edge_class[e]
            if cls in lines:
                pts = self.geometry(e)
                if len(pts) > 4:
                    pts = pts[::3] + ([pts[-1]] if (len(pts) - 1) % 3 else [])
                lines[cls].append([[round(x, 4), round(y, 4)] for x, y in pts])
        return json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"class": self.classes[c]},
             "geometry": {"type": "MultiLineString", "coordinates": geo}} for c, geo in lines.items()
        ]}, separators=(",", ":")).encode()

    # ---- snapping
    def snap(self, lat: float, lon: float):
        """Closest point on the network: (edge, fraction along it, (lon, lat), metres away)."""
        cx, cy = int(lon / self.grid), int(lat / self.grid)
        kx, ky = 111_320 * math.cos(math.radians(lat)), 110_600
        best = None
        for ring in range(int(self.MAX_SNAP_KM / (self.grid * 100)) + 1):
            if best and best[0] < (ring - 1) * self.grid * 100_000:
                break
            seen = set()
            for gx in range(cx - ring, cx + ring + 1):
                step = 1 if abs(gx - cx) == ring else max(1, 2 * ring)
                for gy in range(cy - ring, cy + ring + 1, step):
                    key = gx * 10000 + gy
                    k = bisect_left(self.cell_key, key)
                    if k < len(self.cell_key) and self.cell_key[k] == key:
                        seen.update(self.cell_edges[self.cell_start[k]:self.cell_start[k + 1]])
            for e in seen:
                hit = self._project(e, lat, lon, kx, ky)
                # Trips rarely begin on a motorway: prefer a side road at a similar distance.
                score = hit[0] + (120 if self.edge_class[e] <= 1 else 0)
                if best is None or score < best[0]:
                    best = (score, e, hit[1], hit[2], hit[0])
        if best is None or best[4] > self.MAX_SNAP_KM * 1000:
            raise RouteError("No mapped road near that point. Pick a spot closer to a road.")
        return best[1:]

    def _project(self, edge, lat, lon, kx, ky):
        a, b = self.geom_start[edge], self.geom_start[edge + 1]
        px = (self.geom_x[a] / 1e6 - lon) * kx
        py = (self.geom_y[a] / 1e6 - lat) * ky
        best, along, best_along, point = math.inf, 0.0, 0.0, (0.0, 0.0)
        for i in range(a + 1, b):
            qx = (self.geom_x[i] / 1e6 - lon) * kx
            qy = (self.geom_y[i] / 1e6 - lat) * ky
            dx, dy = qx - px, qy - py
            seg2 = dx * dx + dy * dy
            t = min(1.0, max(0.0, -(px * dx + py * dy) / seg2)) if seg2 else 0.0
            x, y = px + t * dx, py + t * dy
            d, seg = math.hypot(x, y), math.sqrt(seg2)
            if d < best:
                best, best_along, point = d, along + t * seg, (lon + x / kx, lat + y / ky)
            along += seg
            px, py = qx, qy
        return best, (best_along / along if along else 0.0), point

    # ---- A*
    def shortest(self, start, goal) -> tuple[list[int], float]:
        """Fastest path between two snaps, as a list of arcs (edge * 2 + direction)."""
        s_edge, s_frac = start[0], start[1]
        g_edge, g_frac = goal[0], goal[1]
        oneway = lambda e: self.edge_flags[e] & 1
        if s_edge == g_edge:
            cost = abs(g_frac - s_frac) * self.cost[s_edge]
            if g_frac >= s_frac:
                return [s_edge * 2], cost
            if not oneway(s_edge):
                return [s_edge * 2 + 1], cost

        node_x, node_y = self.node_x, self.node_y
        adj_start, adj_to, adj_arc, cost = self.adj_start, self.adj_to, self.adj_arc, self.cost
        gx, gy = goal[2][0] * 1e6, goal[2][1] * 1e6
        # Longitude scale at the northern border underestimates distance, keeping A* optimal.
        kx = 0.11132 * math.cos(math.radians(32.3)) / self.MAX_MS
        ky = 0.1106 / self.MAX_MS
        hypot = math.hypot

        best: dict[int, float] = {}
        parent: dict[int, tuple[int, int]] = {}
        heap = []

        def seed(node, c, arc):
            if c < best.get(node, math.inf):
                best[node] = c
                parent[node] = (-1, arc)
                heapq.heappush(heap, (c + hypot((node_x[node] - gx) * kx, (node_y[node] - gy) * ky), c, node))

        seed(self.edge_v[s_edge], (1 - s_frac) * cost[s_edge], s_edge * 2)
        if not oneway(s_edge):
            seed(self.edge_u[s_edge], s_frac * cost[s_edge], s_edge * 2 + 1)

        finish = {self.edge_u[g_edge]: (g_frac * cost[g_edge], g_edge * 2)}
        if not oneway(g_edge):
            v_cost = ((1 - g_frac) * cost[g_edge], g_edge * 2 + 1)
            v = self.edge_v[g_edge]
            finish[v] = min(finish.get(v, v_cost), v_cost)

        end_cost, end_node, end_arc = math.inf, -1, -1
        while heap:
            f, c, node = heapq.heappop(heap)
            if f >= end_cost:
                break
            if c > best[node]:
                continue
            if node in finish:
                extra, arc = finish[node]
                if c + extra < end_cost:
                    end_cost, end_node, end_arc = c + extra, node, arc
            for i in range(adj_start[node], adj_start[node + 1]):
                arc, nxt = adj_arc[i], adj_to[i]
                nc = c + cost[arc >> 1]
                if nc < best.get(nxt, math.inf):
                    best[nxt] = nc
                    parent[nxt] = (node, arc)
                    heapq.heappush(heap, (nc + hypot((node_x[nxt] - gx) * kx, (node_y[nxt] - gy) * ky), nc, nxt))
        if end_node < 0:
            raise RouteError("No drivable route between these points.")
        path = [end_arc]
        node = end_node
        while node != -1:
            node, arc = parent[node]
            path.append(arc)
        path.reverse()
        return path, end_cost


# --------------------------------------------------------------------------- offline router
def bearing(a, b) -> float:
    return math.degrees(math.atan2((b[0] - a[0]) * math.cos(math.radians(a[1])), b[1] - a[1]))


def metres(a, b) -> float:
    return math.hypot((b[0] - a[0]) * math.cos(math.radians(a[1])) * 111_320, (b[1] - a[1]) * 110_600)


def heading(pts, reach: float = 25.0) -> float:
    """Bearing from the first point to a point about `reach` metres on; steadier than one vertex."""
    total = 0.0
    for i in range(1, len(pts)):
        total += metres(pts[i - 1], pts[i])
        if total >= reach:
            return bearing(pts[0], pts[i])
    return bearing(pts[0], pts[-1])


def turn_between(before, after) -> float:
    """Signed change of direction in degrees: negative = left, positive = right."""
    return (heading(after) - (heading(before[::-1]) + 180) + 540) % 360 - 180


def turn_icon(angle: float) -> str:
    size = abs(angle)
    if size > 165:
        return "uturn"
    if size < 20:
        return "straight"
    side = "left" if angle < 0 else "right"
    return f"slight-{side}" if size < 48 else side if size < 125 else f"sharp-{side}"


class OfflineRouter:
    def __init__(self, graph: RoadGraph):
        self.graph = graph

    def route(self, origin: LatLon, target: LatLon) -> Route:
        g = self.graph
        start, goal = g.snap(*origin), g.snap(*target)
        path, duration = g.shortest(start, goal)
        pieces = [g.geometry(arc >> 1, bool(arc & 1)) for arc in path]
        if len(path) == 1:
            pieces[0] = self._clip(pieces[0], start[2], goal[2])
        else:
            pieces[0] = self._clip(pieces[0], start[2], None)
            pieces[-1] = self._clip(pieces[-1], None, goal[2])
        coords = [pieces[0][0]]
        offsets = []
        for p in pieces:
            offsets.append(len(coords) - 1)
            coords.extend(p[1:])
        steps = self._steps(path, pieces, offsets, len(coords) - 1)

        lengths = [sum(metres(p[i - 1], p[i]) for i in range(1, len(p))) for p in pieces]
        times = [length / max(1.0, g.edge_len[arc >> 1]) * g.cost[arc >> 1] for length, arc in zip(lengths, path)]
        bounds = [s.start for s in steps] + [len(coords)]
        k = 0
        for offset, length, seconds in zip(offsets, lengths, times):
            while offset >= bounds[k + 1]:
                k += 1
            steps[k].distance += length
            steps[k].duration += seconds
        gap = max(start[3], goal[3])
        note = f"The last {format_distance(gap)} isn't on a mapped main road." if gap > 400 else ""
        return Route(coords, steps, sum(lengths), duration, "offline", note)

    @staticmethod
    def _clip(pts, start, end):
        """Cut a polyline at the projected start and/or end points."""
        def locate(p):
            def off(i):
                a, b = pts[i], pts[i + 1]
                return metres(a, p) + metres(p, b) - metres(a, b)
            return min(range(len(pts) - 1), key=off)
        i = locate(start) if start else 0
        j = locate(end) if end else len(pts) - 2
        out = ([start] if start else [pts[0]]) + pts[i + 1:j + 1] + ([end] if end else [pts[-1]])
        return out if len(out) > 1 else out * 2

    def _name(self, edge) -> tuple[str, str]:
        en, ar, ref = self.graph.label(edge)
        return en or (f"Route {ref}" if ref else "") or ar, ar

    def _branches(self, node, arc_in, arc_out):
        """Other ways a driver could have gone at this node."""
        g = self.graph
        return [g.adj_arc[i] for i in range(g.adj_start[node], g.adj_start[node + 1])
                if g.adj_arc[i] >> 1 not in (arc_in >> 1, arc_out >> 1)]

    def _steps(self, path, pieces, offsets, last) -> list[Step]:
        g = self.graph
        name, ar = self._name(path[0] >> 1)
        compass = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
        facing = compass[round(heading(pieces[0], 60) / 45) % 8]
        steps = [Step("depart", onto(f"Head {facing}", name, "on"), ar, start=0)]
        current = name
        i = 1
        while i < len(path):
            prev, arc = path[i - 1], path[i]
            e0, e1 = prev >> 1, arc >> 1
            node = g.edge_v[e1] if arc & 1 else g.edge_u[e1]
            name, ar = self._name(e1)

            if g.edge_flags[e1] & 2 and not g.edge_flags[e0] & 2:  # entering a roundabout
                exits, j = 0, i
                while j < len(path) and g.edge_flags[path[j] >> 1] & 2:
                    end = g.edge_u[path[j] >> 1] if path[j] & 1 else g.edge_v[path[j] >> 1]
                    if any(not g.edge_flags[g.adj_arc[k] >> 1] & 2
                           for k in range(g.adj_start[end], g.adj_start[end + 1])):
                        exits += 1
                    j += 1
                if j < len(path):
                    name, ar = self._name(path[j] >> 1)
                    nth = ORDINALS[exits] if 0 < exits < len(ORDINALS) else "marked"
                    steps.append(Step("roundabout", onto(f"At the roundabout, take the {nth} exit", name),
                                      ar, start=offsets[i]))
                    current = name or current
                    i = j + 1
                    continue
                steps.append(Step("roundabout", "Enter the roundabout", "", start=offsets[i]))
                break

            angle = turn_between(pieces[i - 1], pieces[i])
            icon = turn_icon(angle)
            others = self._branches(node, prev, arc)
            link0, link1 = g.edge_class[e0] % 2, g.edge_class[e1] % 2
            step = None
            if icon == "uturn" or (others and abs(angle) >= 48):
                step = Step(icon, onto(TURN_TEXT[icon], name), ar)
            elif link1 and not link0 and others:
                side = "left" if angle < -4 else "right"
                step = Step(f"slight-{side}", onto(f"Take the ramp on the {side}", name), ar)
            elif link0 and not link1:
                step = Step("merge", onto("Merge", name) if name else "Merge onto the main road", ar)
            elif others and link0 and link1:
                gaps = [turn_between(pieces[i - 1], g.geometry(o >> 1, bool(o & 1))) for o in others]
                fork = min(gaps, key=abs)
                if abs(fork) < 45:
                    side = "left" if angle < fork else "right"
                    step = Step(f"slight-{side}", f"Keep {side} at the fork", ar)
            elif others and abs(angle) >= 28:
                step = Step(icon, onto(TURN_TEXT[icon], name), ar)
            elif name and current and name != current and g.edge_class[e1] <= 6:
                step = Step("straight", onto("Continue", name), ar)
            if step:
                step.start = offsets[i]
                steps.append(step)
            current = name or current
            i += 1
        steps.append(Step("arrive", "Arrive at your destination", start=last))
        return self._tidy(steps, pieces, offsets)

    @staticmethod
    def _tidy(steps, pieces, offsets) -> list[Step]:
        """Join the two lefts of a dual-carriageway U-turn; drop renames right after a turn."""
        flat = [pieces[0][0]]
        for p in pieces:
            flat.extend(p[1:])
        out = [steps[0]]
        for s in steps[1:]:
            prev = out[-1]
            gap = sum(metres(flat[k], flat[k + 1]) for k in range(prev.start, s.start))
            if gap < 70 and s.icon in ("left", "sharp-left") and prev.icon in ("left", "sharp-left"):
                before, after = flat[max(0, prev.start - 3):prev.start + 1], flat[s.start:s.start + 4]
                if len(before) > 1 and len(after) > 1 and abs(turn_between(before, after)) > 140:
                    prev.icon, prev.name_ar = "uturn", s.name_ar
                    prev.text = s.text.replace(TURN_TEXT[s.icon], "Make a U-turn")
                    continue
            if gap < 40 and s.icon in ("straight", "merge") and prev.icon != "depart":
                continue
            out.append(s)
        return out


# --------------------------------------------------------------------------- online router
def decode_polyline(text: str, precision: float = 1e6) -> list[tuple[float, float]]:
    coords, lat, lon, i = [], 0, 0, 0
    while i < len(text):
        delta = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(text[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta.append(~(result >> 1) if result & 1 else result >> 1)
        lat += delta[0]
        lon += delta[1]
        coords.append((lon / precision, lat / precision))
    return coords


class OsrmRouter:
    ICONS = {"uturn": "uturn", "sharp right": "sharp-right", "right": "right", "slight right": "slight-right",
             "straight": "straight", "slight left": "slight-left", "left": "left", "sharp left": "sharp-left"}

    def __init__(self, english_names: dict[str, str]):
        self.english = english_names

    def route(self, origin: LatLon, target: LatLon) -> Route:
        pair = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in (origin, target))
        r = requests.get(OSRM_URL + pair, timeout=(5, 15), headers={"User-Agent": USER_AGENT},
                         params={"overview": "false", "steps": "true", "geometries": "polyline6"})
        data = r.json()
        if data.get("code") in ("NoRoute", "NoSegment"):
            raise RouteError("No drivable route between these points.")
        r.raise_for_status()
        if data.get("code") != "Ok":
            raise ValueError(data.get("message", "unexpected routing response"))
        route = data["routes"][0]
        coords, steps = [], []
        for leg in route["legs"]:
            for s in leg["steps"]:
                pts = decode_polyline(s["geometry"])
                if coords and pts and coords[-1] == pts[0]:
                    pts = pts[1:]
                start = max(0, len(coords) - 1)
                coords.extend(pts)
                if s["maneuver"]["type"] in ("exit roundabout", "exit rotary"):
                    steps[-1].distance += s["distance"]  # already covered by the entry step
                    steps[-1].duration += s["duration"]
                    continue
                icon, text, ar = self._describe(s)
                if icon == "straight" and text == "Continue straight" and steps:
                    steps[-1].distance += s["distance"]
                    steps[-1].duration += s["duration"]
                    continue
                steps.append(Step(icon, text, ar, s["distance"], s["duration"], start))
        if len(coords) == 1:
            coords *= 2
        return Route(coords, steps, route["distance"], route["duration"], "online")

    def _describe(self, s) -> tuple[str, str, str]:
        raw, ref = s.get("name", ""), s.get("ref", "").replace(";", " / ")
        arabic = any("\u0600" <= c <= "\u06FF" for c in raw)
        ar = raw if arabic else ""
        name = self.english.get(raw, raw) or (f"Route {ref}" if ref else "")
        m = s["maneuver"]
        kind, icon = m["type"], self.ICONS.get(m.get("modifier", "straight"), "straight")
        side = "left" if "left" in icon else "right"
        if kind == "depart":
            compass = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
            return "depart", onto(f"Head {compass[round(m['bearing_after'] / 45) % 8]}", name, "on"), ar
        if kind == "arrive":
            return "arrive", "Arrive at your destination", ""
        if kind in ("roundabout", "rotary"):
            n = m.get("exit", 0)
            nth = ORDINALS[n] if 0 < n < len(ORDINALS) else "marked"
            return "roundabout", onto(f"At the roundabout, take the {nth} exit", name), ar
        if kind == "merge":
            return "merge", onto("Merge", name) if name else "Merge onto the main road", ar
        if kind in ("on ramp", "off ramp"):
            return f"slight-{side}", onto(f"Take the ramp on the {side}", name), ar
        if kind == "fork":
            return f"slight-{side}", onto(f"Keep {side} at the fork", name), ar
        if kind == "new name":
            return "straight", onto("Continue", name) if name else "Continue straight", ar
        if icon == "straight" and name:
            return icon, onto("Continue", name), ar
        return icon, onto(TURN_TEXT[icon], name), ar


# --------------------------------------------------------------------------- router facade
class Router:
    """OSRM when connected, the bundled graph otherwise. Safe to call from worker threads."""

    def __init__(self, graph_path: Path):
        self._path = graph_path
        self._graph: RoadGraph | None = None
        self._lock = threading.Lock()

    @property
    def graph(self) -> RoadGraph:
        with self._lock:
            if self._graph is None:
                self._graph = RoadGraph(self._path)
            return self._graph

    def route(self, origin: LatLon, target: LatLon, offline: bool) -> Route:
        if distance_km(*origin, *target) < 0.02:
            raise RouteError("Start and destination are the same place.")
        if not offline:
            try:
                return OsrmRouter(self.graph.english).route(origin, target)
            except (requests.RequestException, ValueError, KeyError, IndexError):
                route = OfflineRouter(self.graph).route(origin, target)
                route.note = "The online router didn't respond, so this route uses the offline road map."
                return route
        return OfflineRouter(self.graph).route(origin, target)


# --------------------------------------------------------------------------- map view
class MapBridge(QObject):
    """QWebChannel object. Python -> JS through `command`; JS -> Python through the slots."""

    command = Signal(str, str)

    ready = Signal()
    failed = Signal(str)
    viewChanged = Signal(float, float, float, list)
    endpointPicked = Signal(str, float, float)
    poiPicked = Signal(dict)
    chipToggled = Signal(str)
    stepReached = Signal(int, float, float)
    navigationEnded = Signal(bool)
    locateRequested = Signal()
    offRoute = Signal(float, float)
    saveRequested = Signal(dict)
    speakRequested = Signal(str, str)
    voiceModeChanged = Signal(str)

    @Slot(str, str)
    def speak(self, text, lang):
        self.speakRequested.emit(text, lang)

    @Slot(str)
    def setVoiceMode(self, mode):
        self.voiceModeChanged.emit(mode)

    @Slot("QVariantMap")
    def savePlace(self, place):
        self.saveRequested.emit(place)

    @Slot()
    def locateMe(self):
        self.locateRequested.emit()

    @Slot(float, float)
    def reportOffRoute(self, lat, lon):
        self.offRoute.emit(lat, lon)

    @Slot()
    def pageReady(self):
        self.ready.emit()

    @Slot(str)
    def pageFailed(self, message):
        self.failed.emit(message)

    @Slot(float, float, float, "QVariantList")
    def reportView(self, lat, lon, zoom, bounds):
        self.viewChanged.emit(lat, lon, zoom, bounds)

    @Slot(str, float, float)
    def pickEndpoint(self, which, lat, lon):
        self.endpointPicked.emit(which, lat, lon)

    @Slot("QVariantMap")
    def pickPoi(self, poi):
        self.poiPicked.emit(poi)

    @Slot(str)
    def toggleChip(self, kind):
        self.chipToggled.emit(kind)

    @Slot(int, float, float)
    def reportStep(self, index, metres_left, seconds_left):
        self.stepReached.emit(index, metres_left, seconds_left)

    @Slot(bool)
    def endNavigation(self, arrived):
        self.navigationEnded.emit(arrived)


class MapPage(QWebEnginePage):
    """Keeps the embedded page on the local server; real links open in the user's browser."""

    home = ""

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if url.toString().startswith(self.home):
            return True
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked and url.scheme() == "https":
            QDesktopServices.openUrl(url)
        return False

    def createWindow(self, _type):
        page = MapPage(self.profile(), self)  # target=_blank: routes through the rule above
        page.home = self.home
        return page

    def javaScriptConsoleMessage(self, level, message, line, source):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            print(f"[map] {message} ({source}:{line})")


def webchannel_js() -> bytes:
    f = QFile(":/qtwebchannel/qwebchannel.js")
    if not f.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("Qt WebChannel script is missing from this PySide6 install")
    return bytes(f.readAll())


class MapView(QWebEngineView):
    def __init__(self, server_url: str, lite: bool, parent=None):
        super().__init__(parent)
        page = MapPage(self)
        page.home = server_url
        page.setBackgroundColor(QColor("#0D0F12"))
        page.settings().setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, False)
        self.setPage(page)
        self.bridge = MapBridge(self)
        channel = QWebChannel(page)
        channel.registerObject("bridge", self.bridge)
        page.setWebChannel(channel)
        self.setContextMenuPolicy(self.contextMenuPolicy().NoContextMenu)
        self._queue: list[tuple[str, str]] | None = []
        self.bridge.ready.connect(self._flush)
        self.load(QUrl(server_url + ("/?lite" if lite else "/")))

    def _flush(self):
        queued, self._queue = self._queue or [], None
        for name, payload in queued:
            self.bridge.command.emit(name, payload)

    def send(self, name: str, **payload) -> None:
        """Call `commands[name](payload)` in the page; queued until the map has loaded."""
        text = json.dumps(payload, ensure_ascii=False)
        if self._queue is None:
            self.bridge.command.emit(name, text)
        else:
            self._queue.append((name, text))
