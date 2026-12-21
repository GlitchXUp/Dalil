// node tests/search.test.mjs : phone search must agree with the desktop search on the same data.
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import { Gazetteer, normalize } from "../www/js/places.js";

const ROOT = fileURLToPath(new URL("../..", import.meta.url)).replace(/[\\/]$/, "");
const PYTHON = process.env.DALIL_PYTHON || join(ROOT, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");

const file = readFileSync(new URL("../www/data/places.bin", import.meta.url));
const t0 = performance.now();
const g = new Gazetteer(file.buffer.slice(file.byteOffset, file.byteOffset + file.length));
console.log(`loaded ${g.count.toLocaleString()} places in ${Math.round(performance.now() - t0)} ms`);

const RIYADH = [24.7136, 46.6753], JEDDAH = [21.5433, 39.1728];
const cases = [["Kingdom Centre", RIYADH], ["pharmacy", RIYADH], ["Makkah", RIYADH], ["Starbucks", JEDDAH],
  ["شارع التحلية", JEDDAH], ["Masmak", RIYADH], ["Corniche", JEDDAH], ["King", RIYADH], ["Riyadh", JEDDAH],
  ["مكه", RIYADH], ["Prince Sultan", RIYADH], ["Mecca", JEDDAH], ["masmack", RIYADH], ["24.7136, 46.6753", RIYADH]];

// Desktop answers, from saudi_data.Gazetteer
const py = `
import json, sys
sys.path.insert(0, r"${ROOT}")
from pathlib import Path
from saudi_data import Gazetteer, normalize
g = Gazetteer(Path(r"${ROOT}/data/gazetteer.sqlite"))
cases = json.loads(sys.stdin.read())
print(json.dumps({"results": [[p.title for p in g.search(q, tuple(n))[:5]] for q, n in cases],
                  "norm": [normalize(q) for q, _ in cases]}))`;
const desktop = JSON.parse(execFileSync(PYTHON, ["-c", py],
  { input: JSON.stringify(cases), encoding: "utf8" }));

let failures = 0, slowest = 0;
cases.forEach(([q, near], k) => {
  if (normalize(q) !== desktop.norm[k]) { failures++; console.log(`normalize differs for ${q}: ${normalize(q)} vs ${desktop.norm[k]}`); }
  const t = performance.now();
  const titles = g.search(q, near).slice(0, 5).map(p => p.title);
  const ms = performance.now() - t;
  slowest = Math.max(slowest, ms);
  const same = titles[0] === desktop.results[k][0];
  if (!same) failures++;
  console.log(`${same ? "ok  " : "DIFF"} ${q} (${Math.round(ms)} ms): ${titles.slice(0, 3).join(" | ")}${same ? "" : "   desktop: " + desktop.results[k].slice(0, 3).join(" | ")}`);
});
console.log(`slowest ${Math.round(slowest)} ms, ${failures} differences`);
process.exit(failures ? 1 : 0);
