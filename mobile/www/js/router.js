// Offline A* routing on Dalil's road graph (roads.bin) and online OSRM routing.
// Ported from map_engine.py; turn text and rules are the same as on the desktop.
"use strict";

export const OSRM_URL = "https://router.project-osrm.org/route/v1/driving/";
export class RouteError extends Error {}

const TURN_TEXT = {
  left: "Turn left", right: "Turn right", "slight-left": "Bear left", "slight-right": "Bear right",
  "sharp-left": "Turn sharp left", "sharp-right": "Turn sharp right", uturn: "Make a U-turn", straight: "Continue straight",
};
const ORDINALS = ["", "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th"];
const COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"];
const RAD = Math.PI / 180;

const onto = (action, name, word = "onto") => name ? `${action} ${word} ${name}` : action;
export const formatDistance = m => m < 950 ? `${Math.max(10, Math.round(m / 10) * 10)} m`
  : m < 99500 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 1000).toLocaleString("en")} km`;
export const formatDuration = s => { const m = Math.max(1, Math.round(s / 60)); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`; };
const step = (icon, text, name_ar = "", start = 0) => ({ icon, text, name_ar, distance: 0, duration: 0, start });

function distanceKm(lat1, lon1, lat2, lon2) {
  const p1 = lat1 * RAD, p2 = lat2 * RAD;
  const a = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((lon2 - lon1) * RAD / 2) ** 2;
  return 12742 * Math.asin(Math.min(1, Math.sqrt(a)));
}
const bearing = (a, b) => Math.atan2((b[0] - a[0]) * Math.cos(a[1] * RAD), b[1] - a[1]) / RAD;
const metres = (a, b) => Math.hypot((b[0] - a[0]) * Math.cos(a[1] * RAD) * 111320, (b[1] - a[1]) * 110600);
function heading(pts, reach = 25) {
  let total = 0;
  for (let i = 1; i < pts.length; i++) { total += metres(pts[i - 1], pts[i]); if (total >= reach) return bearing(pts[0], pts[i]); }
  return bearing(pts[0], pts[pts.length - 1]);
}
const turnBetween = (before, after) => ((heading(after) - (heading([...before].reverse()) + 180) + 540) % 360 + 360) % 360 - 180;
function turnIcon(angle) {
  const size = Math.abs(angle);
  if (size > 165) return "uturn";
  if (size < 20) return "straight";
  const side = angle < 0 ? "left" : "right";
  return size < 48 ? `slight-${side}` : size < 125 ? side : `sharp-${side}`;
}

/* ------------------------------------------------------------------ binary heap of (f, c, node) */
class Heap {
  constructor() { this.f = []; this.c = []; this.n = []; }
  get size() { return this.f.length; }
  push(f, c, n) {
    const F = this.f, C = this.c, N = this.n;
    let i = F.length; F.push(f); C.push(c); N.push(n);
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (F[p] <= f) break;
      F[i] = F[p]; C[i] = C[p]; N[i] = N[p]; i = p;
    }
    F[i] = f; C[i] = c; N[i] = n;
  }
  pop() {
    const F = this.f, C = this.c, N = this.n, top = [F[0], C[0], N[0]];
    const f = F.pop(), c = C.pop(), n = N.pop(), len = F.length;
    if (len) {
      let i = 0;
      for (;;) {
        let k = 2 * i + 1;
        if (k >= len) break;
        if (k + 1 < len && F[k + 1] < F[k]) k++;
        if (F[k] >= f) break;
        F[i] = F[k]; C[i] = C[k]; N[i] = N[k]; i = k;
      }
      F[i] = f; C[i] = c; N[i] = n;
    }
    return top;
  }
}

/* ------------------------------------------------------------------ road graph */
export class RoadGraph {
  static PACE = [0.86, 0.7, 0.82, 0.65, 0.66, 0.6, 0.57, 0.55, 0.52, 0.5];
  static MAX_MS = 140 / 3.6 * Math.max(...RoadGraph.PACE);
  static MAX_SNAP_KM = 25;

  static async load(url) {
    const raw = new Uint8Array(await (await fetch(url)).arrayBuffer());
    if (new TextDecoder().decode(raw.subarray(0, 8)) !== "DALILRG1") throw new Error("roads.bin is not a Dalil road graph");
    const stream = new Blob([raw.subarray(8)]).stream().pipeThrough(new DecompressionStream("deflate"));
    return new RoadGraph(await new Response(stream).arrayBuffer());
  }

  constructor(buf) {
    const size = new DataView(buf).getUint32(0, true);
    const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, size)));
    this.grid = head.grid; this.classes = head.classes; this.names = head.names;
    let pos = 4 + size;
    const types = { i: Int32Array, B: Uint8Array, f: Float32Array };
    for (const [name, code, count] of head.arrays) {
      const T = types[code], bytes = count * T.BYTES_PER_ELEMENT;
      this[name] = new T(buf.slice(pos, pos + bytes));  // copy: the file isn't 4-byte aligned
      pos += bytes;
    }
    const n = this.edge_len.length, P = RoadGraph.PACE;
    this.cost = new Float32Array(n);
    for (let e = 0; e < n; e++) this.cost[e] = this.edge_len[e] / (this.edge_speed[e] / 3.6 * P[this.edge_class[e]]);
    this.english = new Map(this.names.filter(([en, ar]) => en && ar).map(([en, ar]) => [ar, en]));
  }

  label(edge) { return this.names[this.edge_name[edge]]; }

  geometry(edge, backwards = false) {
    const pts = [];
    for (let i = this.geom_start[edge]; i < this.geom_start[edge + 1]; i++) pts.push([this.geom_x[i] / 1e6, this.geom_y[i] / 1e6]);
    return backwards ? pts.reverse() : pts;
  }

  cellEdges(key) {
    const keys = this.cell_key;
    let lo = 0, hi = keys.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (keys[m] < key) lo = m + 1; else hi = m; }
    return lo < keys.length && keys[lo] === key ? this.cell_edges.subarray(this.cell_start[lo], this.cell_start[lo + 1]) : null;
  }

  snap(lat, lon) {
    const cx = Math.trunc(lon / this.grid), cy = Math.trunc(lat / this.grid);
    const kx = 111320 * Math.cos(lat * RAD), ky = 110600;
    let best = null;
    const rings = Math.trunc(RoadGraph.MAX_SNAP_KM / (this.grid * 100)) + 1;
    for (let ring = 0; ring < rings; ring++) {
      if (best && best[0] < (ring - 1) * this.grid * 100000) break;
      const seen = new Set();
      for (let gx = cx - ring; gx <= cx + ring; gx++) {
        const stepY = Math.abs(gx - cx) === ring ? 1 : Math.max(1, 2 * ring);
        for (let gy = cy - ring; gy <= cy + ring; gy += stepY) {
          const edges = this.cellEdges(gx * 10000 + gy);
          if (edges) for (const e of edges) seen.add(e);
        }
      }
      for (const e of seen) {
        const hit = this.project(e, lat, lon, kx, ky);
        const score = hit[0] + (this.edge_class[e] <= 1 ? 120 : 0);  // trips rarely begin on a motorway
        if (!best || score < best[0]) best = [score, e, hit[1], hit[2], hit[0]];
      }
    }
    if (!best || best[4] > RoadGraph.MAX_SNAP_KM * 1000) throw new RouteError("No mapped road near that point. Pick a spot closer to a road.");
    return best.slice(1);  // [edge, fraction, [lon, lat], metres away]
  }

  project(edge, lat, lon, kx, ky) {
    const a = this.geom_start[edge], b = this.geom_start[edge + 1], X = this.geom_x, Y = this.geom_y;
    let px = (X[a] / 1e6 - lon) * kx, py = (Y[a] / 1e6 - lat) * ky;
    let best = Infinity, along = 0, bestAlong = 0, point = [0, 0];
    for (let i = a + 1; i < b; i++) {
      const qx = (X[i] / 1e6 - lon) * kx, qy = (Y[i] / 1e6 - lat) * ky;
      const dx = qx - px, dy = qy - py, seg2 = dx * dx + dy * dy;
      const t = seg2 ? Math.min(1, Math.max(0, -(px * dx + py * dy) / seg2)) : 0;
      const x = px + t * dx, y = py + t * dy, d = Math.hypot(x, y), seg = Math.sqrt(seg2);
      if (d < best) { best = d; bestAlong = along + t * seg; point = [lon + x / kx, lat + y / ky]; }
      along += seg; px = qx; py = qy;
    }
    return [best, along ? bestAlong / along : 0, point];
  }

  shortest(start, goal) {
    const [sEdge, sFrac] = start, [gEdge, gFrac] = goal;
    const oneway = e => this.edge_flags[e] & 1;
    if (sEdge === gEdge) {
      const cost = Math.abs(gFrac - sFrac) * this.cost[sEdge];
      if (gFrac >= sFrac) return [[sEdge * 2], cost];
      if (!oneway(sEdge)) return [[sEdge * 2 + 1], cost];
    }
    const { node_x: NX, node_y: NY, adj_start: AS, adj_to: AT, adj_arc: AA, cost } = this;
    const gx = goal[2][0] * 1e6, gy = goal[2][1] * 1e6;
    const kx = 0.11132 * Math.cos(32.3 * RAD) / RoadGraph.MAX_MS, ky = 0.1106 / RoadGraph.MAX_MS;
    const n = NX.length;
    const best = new Float64Array(n).fill(Infinity), parentNode = new Int32Array(n), parentArc = new Int32Array(n);
    const heap = new Heap();
    const h = node => Math.hypot((NX[node] - gx) * kx, (NY[node] - gy) * ky);
    const seed = (node, c, arc) => {
      if (c < best[node]) { best[node] = c; parentNode[node] = -1; parentArc[node] = arc; heap.push(c + h(node), c, node); }
    };
    seed(this.edge_v[sEdge], (1 - sFrac) * cost[sEdge], sEdge * 2);
    if (!oneway(sEdge)) seed(this.edge_u[sEdge], sFrac * cost[sEdge], sEdge * 2 + 1);

    const finish = new Map([[this.edge_u[gEdge], [gFrac * cost[gEdge], gEdge * 2]]]);
    if (!oneway(gEdge)) {
      const v = this.edge_v[gEdge], vc = [(1 - gFrac) * cost[gEdge], gEdge * 2 + 1];
      if (!finish.has(v) || vc[0] < finish.get(v)[0]) finish.set(v, vc);
    }
    let endCost = Infinity, endNode = -1, endArc = -1;
    while (heap.size) {
      const [f, c, node] = heap.pop();
      if (f >= endCost) break;
      if (c > best[node]) continue;
      const fin = finish.get(node);
      if (fin && c + fin[0] < endCost) { endCost = c + fin[0]; endNode = node; endArc = fin[1]; }
      for (let i = AS[node]; i < AS[node + 1]; i++) {
        const arc = AA[i], next = AT[i], nc = c + cost[arc >> 1];
        if (nc < best[next]) { best[next] = nc; parentNode[next] = node; parentArc[next] = arc; heap.push(nc + h(next), nc, next); }
      }
    }
    if (endNode < 0) throw new RouteError("No drivable route between these points.");
    const path = [endArc];
    for (let node = endNode; node !== -1; ) { path.push(parentArc[node]); node = parentNode[node]; }
    return [path.reverse(), endCost];
  }
}

/* ------------------------------------------------------------------ offline directions */
export class OfflineRouter {
  constructor(graph) { this.g = graph; }

  route(origin, target) {
    const g = this.g, start = g.snap(...origin), goal = g.snap(...target);
    const [path, duration] = g.shortest(start, goal);
    const pieces = path.map(arc => g.geometry(arc >> 1, !!(arc & 1)));
    if (path.length === 1) pieces[0] = clip(pieces[0], start[2], goal[2]);
    else { pieces[0] = clip(pieces[0], start[2], null); pieces[pieces.length - 1] = clip(pieces[pieces.length - 1], null, goal[2]); }
    const coords = [pieces[0][0]], offsets = [];
    for (const p of pieces) { offsets.push(coords.length - 1); for (let k = 1; k < p.length; k++) coords.push(p[k]); }
    const steps = this.steps(path, pieces, offsets, coords.length - 1);
    const lengths = pieces.map(p => { let s = 0; for (let i = 1; i < p.length; i++) s += metres(p[i - 1], p[i]); return s; });
    const times = lengths.map((len, k) => len / Math.max(1, g.edge_len[path[k] >> 1]) * g.cost[path[k] >> 1]);
    const bounds = [...steps.map(s => s.start), coords.length];
    let k = 0;
    offsets.forEach((offset, j) => {
      while (offset >= bounds[k + 1]) k++;
      steps[k].distance += lengths[j]; steps[k].duration += times[j];
    });
    const gap = Math.max(start[3], goal[3]);
    return { coords, steps, distance: lengths.reduce((a, b) => a + b, 0), duration, source: "offline",
             note: gap > 400 ? `The last ${formatDistance(gap)} isn't on a mapped main road.` : "" };
  }

  name(edge) { const [en, ar, ref] = this.g.label(edge); return [en || (ref ? `Route ${ref}` : "") || ar, ar]; }

  branches(node, arcIn, arcOut) {
    const g = this.g, out = [];
    for (let i = g.adj_start[node]; i < g.adj_start[node + 1]; i++) {
      const a = g.adj_arc[i];
      if (a >> 1 !== arcIn >> 1 && a >> 1 !== arcOut >> 1) out.push(a);
    }
    return out;
  }

  steps(path, pieces, offsets, last) {
    const g = this.g, F = g.edge_flags;
    let [name, ar] = this.name(path[0] >> 1);
    const facing = COMPASS[((Math.round(heading(pieces[0], 60) / 45) % 8) + 8) % 8];
    const steps = [step("depart", onto(`Head ${facing}`, name, "on"), ar, 0)];
    let current = name, i = 1;
    while (i < path.length) {
      const prev = path[i - 1], arc = path[i], e0 = prev >> 1, e1 = arc >> 1;
      const node = arc & 1 ? g.edge_v[e1] : g.edge_u[e1];
      [name, ar] = this.name(e1);
      if (F[e1] & 2 && !(F[e0] & 2)) {  // entering a roundabout
        let exits = 0, j = i;
        while (j < path.length && F[path[j] >> 1] & 2) {
          const end = path[j] & 1 ? g.edge_u[path[j] >> 1] : g.edge_v[path[j] >> 1];
          for (let k = g.adj_start[end]; k < g.adj_start[end + 1]; k++) if (!(F[g.adj_arc[k] >> 1] & 2)) { exits++; break; }
          j++;
        }
        if (j < path.length) {
          [name, ar] = this.name(path[j] >> 1);
          const nth = exits > 0 && exits < ORDINALS.length ? ORDINALS[exits] : "marked";
          steps.push(step("roundabout", onto(`At the roundabout, take the ${nth} exit`, name), ar, offsets[i]));
          current = name || current; i = j + 1;
          continue;
        }
        steps.push(step("roundabout", "Enter the roundabout", "", offsets[i]));
        break;
      }
      const angle = turnBetween(pieces[i - 1], pieces[i]), icon = turnIcon(angle);
      const others = this.branches(node, prev, arc);
      const link0 = g.edge_class[e0] % 2, link1 = g.edge_class[e1] % 2;
      let s = null;
      if (icon === "uturn" || (others.length && Math.abs(angle) >= 48)) s = step(icon, onto(TURN_TEXT[icon], name), ar);
      else if (link1 && !link0 && others.length) { const side = angle < -4 ? "left" : "right"; s = step(`slight-${side}`, onto(`Take the ramp on the ${side}`, name), ar); }
      else if (link0 && !link1) s = step("merge", name ? onto("Merge", name) : "Merge onto the main road", ar);
      else if (others.length && link0 && link1) {
        const gaps = others.map(o => turnBetween(pieces[i - 1], g.geometry(o >> 1, !!(o & 1))));
        const fork = gaps.reduce((a, b) => Math.abs(b) < Math.abs(a) ? b : a);
        if (Math.abs(fork) < 45) { const side = angle < fork ? "left" : "right"; s = step(`slight-${side}`, `Keep ${side} at the fork`, ar); }
      } else if (others.length && Math.abs(angle) >= 28) s = step(icon, onto(TURN_TEXT[icon], name), ar);
      else if (name && current && name !== current && g.edge_class[e1] <= 6) s = step("straight", onto("Continue", name), ar);
      if (s) { s.start = offsets[i]; steps.push(s); }
      current = name || current; i++;
    }
    steps.push(step("arrive", "Arrive at your destination", "", last));
    return tidy(steps, pieces);
  }
}

function clip(pts, start, end) {
  const locate = p => {
    let best = 0, bestOff = Infinity;
    for (let i = 0; i < pts.length - 1; i++) {
      const off = metres(pts[i], p) + metres(p, pts[i + 1]) - metres(pts[i], pts[i + 1]);
      if (off < bestOff) { bestOff = off; best = i; }
    }
    return best;
  };
  const i = start ? locate(start) : 0, j = end ? locate(end) : pts.length - 2;
  const out = [start || pts[0], ...pts.slice(i + 1, j + 1), end || pts[pts.length - 1]];
  return out.length > 1 ? out : [out[0], out[0]];
}

function tidy(steps, pieces) {
  const flat = [pieces[0][0]];
  for (const p of pieces) for (let k = 1; k < p.length; k++) flat.push(p[k]);
  const out = [steps[0]];
  for (const s of steps.slice(1)) {
    const prev = out[out.length - 1];
    let gap = 0;
    for (let k = prev.start; k < s.start; k++) gap += metres(flat[k], flat[k + 1]);
    const lefts = ["left", "sharp-left"];
    if (gap < 70 && lefts.includes(s.icon) && lefts.includes(prev.icon)) {
      const before = flat.slice(Math.max(0, prev.start - 3), prev.start + 1), after = flat.slice(s.start, s.start + 4);
      if (before.length > 1 && after.length > 1 && Math.abs(turnBetween(before, after)) > 140) {
        prev.icon = "uturn"; prev.name_ar = s.name_ar; prev.text = s.text.replace(TURN_TEXT[s.icon], "Make a U-turn");
        continue;
      }
    }
    if (gap < 40 && (s.icon === "straight" || s.icon === "merge") && prev.icon !== "depart") continue;
    out.push(s);
  }
  return out;
}

/* ------------------------------------------------------------------ online directions (OSRM) */
function decodePolyline(text, precision = 1e6) {
  const coords = [];
  let lat = 0, lon = 0, i = 0;
  while (i < text.length) {
    const delta = [];
    for (let k = 0; k < 2; k++) {
      let shift = 0, result = 0, b;
      do { b = text.charCodeAt(i++) - 63; result |= (b & 0x1f) << shift; shift += 5; } while (b >= 0x20);
      delta.push(result & 1 ? ~(result >> 1) : result >> 1);
    }
    lat += delta[0]; lon += delta[1];
    coords.push([lon / precision, lat / precision]);
  }
  return coords;
}

const OSRM_ICONS = { uturn: "uturn", "sharp right": "sharp-right", right: "right", "slight right": "slight-right",
  straight: "straight", "slight left": "slight-left", left: "left", "sharp left": "sharp-left" };

export async function osrmRoute(origin, target, english, signal) {
  const pair = [origin, target].map(([lat, lon]) => `${lon.toFixed(6)},${lat.toFixed(6)}`).join(";");
  const r = await fetch(`${OSRM_URL}${pair}?overview=false&steps=true&geometries=polyline6`, { signal });
  const data = await r.json();
  if (data.code === "NoRoute" || data.code === "NoSegment") throw new RouteError("No drivable route between these points.");
  if (data.code !== "Ok") throw new Error(data.message || "unexpected routing response");
  const route = data.routes[0], coords = [], steps = [];
  for (const leg of route.legs) for (const s of leg.steps) {
    let pts = decodePolyline(s.geometry);
    const lastPt = coords[coords.length - 1];
    if (lastPt && pts.length && lastPt[0] === pts[0][0] && lastPt[1] === pts[0][1]) pts = pts.slice(1);
    const start = Math.max(0, coords.length - 1);
    coords.push(...pts);
    if (s.maneuver.type === "exit roundabout" || s.maneuver.type === "exit rotary") {
      steps[steps.length - 1].distance += s.distance; steps[steps.length - 1].duration += s.duration; continue;
    }
    const [icon, text, ar] = describe(s, english);
    if (icon === "straight" && text === "Continue straight" && steps.length) {
      steps[steps.length - 1].distance += s.distance; steps[steps.length - 1].duration += s.duration; continue;
    }
    steps.push({ icon, text, name_ar: ar, distance: s.distance, duration: s.duration, start });
  }
  if (coords.length === 1) coords.push(coords[0]);
  return { coords, steps, distance: route.distance, duration: route.duration, source: "online", note: "" };
}

function describe(s, english) {
  const raw = s.name || "", ref = (s.ref || "").replace(/;/g, " / ");
  const ar = /[\u0600-\u06FF]/.test(raw) ? raw : "";
  const name = english.get(raw) || raw || (ref ? `Route ${ref}` : "");
  const m = s.maneuver, kind = m.type, icon = OSRM_ICONS[m.modifier || "straight"] || "straight";
  const side = icon.includes("left") ? "left" : "right";
  if (kind === "depart") return ["depart", onto(`Head ${COMPASS[Math.round(m.bearing_after / 45) % 8]}`, name, "on"), ar];
  if (kind === "arrive") return ["arrive", "Arrive at your destination", ""];
  if (kind === "roundabout" || kind === "rotary") {
    const n = m.exit || 0, nth = n > 0 && n < ORDINALS.length ? ORDINALS[n] : "marked";
    return ["roundabout", onto(`At the roundabout, take the ${nth} exit`, name), ar];
  }
  if (kind === "merge") return ["merge", name ? onto("Merge", name) : "Merge onto the main road", ar];
  if (kind === "on ramp" || kind === "off ramp") return [`slight-${side}`, onto(`Take the ramp on the ${side}`, name), ar];
  if (kind === "fork") return [`slight-${side}`, onto(`Keep ${side} at the fork`, name), ar];
  if (kind === "new name") return ["straight", name ? onto("Continue", name) : "Continue straight", ar];
  if (icon === "straight" && name) return [icon, onto("Continue", name), ar];
  return [icon, onto(TURN_TEXT[icon], name), ar];
}

export { distanceKm };
