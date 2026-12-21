// node tests/route.test.mjs : phone offline routes must match the desktop ones.
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { inflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { RoadGraph, OfflineRouter } from "../www/js/router.js";

const ROOT = fileURLToPath(new URL("../..", import.meta.url)).replace(/[\\/]$/, "");
const PYTHON = process.env.DALIL_PYTHON || join(ROOT, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

const raw = readFileSync(new URL("../www/data/roads.bin", import.meta.url));
let t = performance.now();
const body = inflateSync(raw.subarray(8));
const graph = new RoadGraph(body.buffer.slice(body.byteOffset, body.byteOffset + body.length));
console.log(`graph loaded in ${Math.round(performance.now() - t)} ms`);
const router = new OfflineRouter(graph);

const trips = [
  [[24.7114, 46.6744], [24.6312, 46.7134]],   // Kingdom Centre -> Masmak
  [[24.7136, 46.6753], [21.5433, 39.1728]],   // Riyadh -> Jeddah
  [[21.4225, 39.8262], [24.4672, 39.6112]],   // Makkah -> Madinah
  [[26.2794, 50.2083], [26.4344, 50.1033]],   // Khobar -> Dammam
  [[18.2164, 42.5053], [28.3835, 36.5662]],   // Abha -> Tabuk
];
const py = `
import json, sys
sys.path.insert(0, r"${ROOT}")
from pathlib import Path
from map_engine import RoadGraph, OfflineRouter
r = OfflineRouter(RoadGraph(Path(r"${ROOT}/data/roads.bin")))
out = []
for a, b in json.loads(sys.stdin.read()):
    x = r.route(tuple(a), tuple(b))
    out.append({"distance": x.distance, "duration": x.duration, "steps": [s.text for s in x.steps], "points": len(x.coords)})
print(json.dumps(out))`;
const desktop = JSON.parse(execFileSync(PYTHON, ["-c", py],
  { input: JSON.stringify(trips), encoding: "utf8" }));

let bad = 0;
trips.forEach(([a, b], k) => {
  t = performance.now();
  const r = router.route(a, b);
  const ms = Math.round(performance.now() - t), d = desktop[k];
  const sameSteps = JSON.stringify(r.steps.map(s => s.text)) === JSON.stringify(d.steps);
  const close = Math.abs(r.distance - d.distance) < 1 && Math.abs(r.duration - d.duration) < 2;
  if (!sameSteps || !close) bad++;
  console.log(`${sameSteps && close ? "ok  " : "DIFF"} trip ${k + 1}: ${(r.distance / 1000).toFixed(1)} km, ${Math.round(r.duration / 60)} min, `
    + `${r.steps.length} steps in ${ms} ms (desktop ${(d.distance / 1000).toFixed(1)} km, ${d.steps.length} steps)`);
  if (!sameSteps) {
    const js = r.steps.map(s => s.text);
    const i = js.findIndex((s, j) => s !== d.steps[j]);
    console.log(`     first difference at step ${i}: "${js[i]}" vs "${d.steps[i]}"`);
  }
});
process.exit(bad ? 1 : 0);
