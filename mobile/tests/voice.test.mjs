// node tests/voice.test.mjs : drive a real route and print what Dalil says, in English and Arabic.
import { readFileSync } from "node:fs";
import { inflateSync } from "node:zlib";
import vm from "node:vm";
import { RoadGraph, OfflineRouter } from "../www/js/router.js";

const ctx = { window: {} };
vm.runInNewContext(readFileSync(new URL("../../assets/voice.js", import.meta.url), "utf8"), ctx);
const { DalilVoice } = ctx.window;

const raw = readFileSync(new URL("../www/data/roads.bin", import.meta.url));
const body = inflateSync(raw.subarray(8));
const graph = new RoadGraph(body.buffer.slice(body.byteOffset, body.byteOffset + body.length));
const route = new OfflineRouter(graph).route([24.7114, 46.6744], [24.6312, 46.7134]);  // Kingdom Centre -> Masmak

// Same bookkeeping as the apps' prepare(): metres from the start for each step
const cum = [0];
for (let i = 1; i < route.coords.length; i++) {
  const [x0, y0] = route.coords[i - 1], [x1, y1] = route.coords[i];
  cum.push(cum[i - 1] + Math.hypot((x1 - x0) * Math.cos(y0 * Math.PI / 180) * 111320, (y1 - y0) * 110600));
}
const steps = route.steps.map(s => ({ ...s, at: cum[s.start] })), length = cum[cum.length - 1];

let failures = 0;
for (const mode of ["en", "ar"]) {
  const said = [];
  const guide = DalilVoice.create((text, lang) => said.push(`[${lang}] @${Math.round(s)}m: ${text}`));
  guide.mode = mode;
  var s = 0;
  guide.start(steps, false);
  for (s = 0; s < length; s += 5) {
    let k = 0;
    while (k + 1 < steps.length - 1 && steps[k + 1].at <= s) k++;
    guide.update(k, Math.max(0, steps[k + 1].at - s), 14);
  }
  guide.arrived();
  console.log(`\n=== ${mode} (${(length / 1000).toFixed(1)} km, ${steps.length} steps) ===`);
  said.forEach(x => console.log(x));
  const turns = steps.filter(st => !["depart", "arrive", "straight"].includes(st.icon)).length;
  // "Turn right, then turn left" announces two turns in one line
  const nowLines = said.filter(x => !/: (In |بعد |Continue for|استمر لمسافة|Starting|لنبدأ|You have|لقد وصلت)/.test(x))
    .reduce((n, x) => n + 1 + (/, then |، ثم /.test(x) ? 1 : 0), 0);
  if (nowLines < turns) { failures++; console.log(`!! only ${nowLines} "turn now" lines for ${turns} turns`); }
  if (said.some(x => /undefined|NaN/.test(x))) { failures++; console.log("!! broken text"); }
}
process.exit(failures ? 1 : 0);
