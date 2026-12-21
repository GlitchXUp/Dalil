// Offline map tiles for the phone, kept in the WebView's Cache Storage.
// Same rules as offline_tiles.py: OpenFreeMap vector tiles, up to 3,000 tiles and 50 MB per download,
// 4 requests at a time, tiles refreshed after 60 days, stale tiles used when the network fails.
"use strict";

export const TILEJSON_URL = "https://tiles.openfreemap.org/planet";
export const SOURCE_MAX_ZOOM = 14;
export const MAX_TILES = 3000;
export const MAX_BYTES = 50_000_000;
const FRESH_MS = 60 * 86400_000;
const CACHE = "dalil-tiles-v1";
const KEY = (z, x, y) => `https://dalil.tiles/${z}/${x}/${y}`;
const RAD = Math.PI / 180;

export function tileAt(lat, lon, z) {
  const n = 2 ** z, la = Math.max(-85.0511, Math.min(85.0511, lat)) * RAD;
  const x = Math.floor((lon + 180) / 360 * n);
  const y = Math.floor((1 - Math.log(Math.tan(la) + 1 / Math.cos(la)) / Math.PI) / 2 * n);
  return [Math.min(n - 1, Math.max(0, x)), Math.min(n - 1, Math.max(0, y))];
}

export function* tileRanges([w, s, e, n], zmin, zmax) {
  for (let z = zmin; z <= zmax; z++) {
    const [x0, y0] = tileAt(n, w, z), [x1, y1] = tileAt(s, e, z);
    yield [z, x0, x1, y0, y1];
  }
}
export const countTiles = (bbox, zmin, zmax) => {
  let total = 0;
  for (const [, x0, x1, y0, y1] of tileRanges(bbox, zmin, zmax)) total += (x1 - x0 + 1) * (y1 - y0 + 1);
  return total;
};
export function listTiles(bbox, zmin, zmax) {
  const out = [];
  for (const [z, x0, x1, y0, y1] of tileRanges(bbox, zmin, zmax))
    for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) out.push([z, x, y]);
  return out;
}
const inRegion = (r, z, x, y) => {
  if (z < r.zmin || z > r.zmax) return false;
  const [x0, y0] = tileAt(r.bbox[3], r.bbox[0], z), [x1, y1] = tileAt(r.bbox[1], r.bbox[2], z);
  return x >= x0 && x <= x1 && y >= y0 && y <= y1;
};

export class TileStore {
  constructor() {
    this.offline = localStorage.getItem("offline") === "1";
    this.template = localStorage.getItem("tileTemplate") || "";
    this.regions = JSON.parse(localStorage.getItem("regions") || "[]");
    this.cache = caches.open(CACHE);
  }

  setOffline(on) { this.offline = on; localStorage.setItem("offline", on ? "1" : "0"); }
  saveRegions() { localStorage.setItem("regions", JSON.stringify(this.regions)); }

  async loadTemplate(force = false) {
    if (this.template && !force) return this.template;
    const r = await fetch(TILEJSON_URL, { cache: "no-store" });
    const url = (await r.json()).tiles[0];
    this.template = url;
    localStorage.setItem("tileTemplate", url);
    return url;
  }

  async download(z, x, y, signal) {
    const url = (await this.loadTemplate()).replace("{z}", z).replace("{x}", x).replace("{y}", y);
    let r = await fetch(url, { signal });
    if (r.status === 404 && !signal?.aborted) {  // weekly rebuild: the template may have moved on
      r = await fetch((await this.loadTemplate(true)).replace("{z}", z).replace("{x}", x).replace("{y}", y), { signal });
    }
    if (r.status === 204 || r.status === 404) return new ArrayBuffer(0);  // empty ocean or desert tile
    if (!r.ok) throw new Error(`tile ${z}/${x}/${y}: HTTP ${r.status}`);
    return r.arrayBuffer();
  }

  async put(z, x, y, data) {
    await (await this.cache).put(KEY(z, x, y), new Response(data, { headers: { "x-saved": String(Date.now()) } }));
  }

  /** A tile for the map: saved copy when fresh or offline, otherwise the network (and save it). */
  async tile(z, x, y, signal) {
    const cache = await this.cache;
    const hit = await cache.match(KEY(z, x, y));
    const fresh = hit && Date.now() - +hit.headers.get("x-saved") < FRESH_MS;
    if (hit && (fresh || this.offline)) return hit.arrayBuffer();
    if (this.offline) return new ArrayBuffer(0);
    try {
      const data = await this.download(z, x, y, signal);
      this.put(z, x, y, data.slice(0));
      return data;
    } catch (e) {
      if (hit) return hit.arrayBuffer();
      throw e;
    }
  }

  /** Deepest zoom saved by a downloaded area covering this point (offline maps stretch past it). */
  depth(lat, lon) {
    let best = null;
    for (const r of this.regions) {
      if (lon >= r.bbox[0] && lon <= r.bbox[2] && lat >= r.bbox[1] && lat <= r.bbox[3]) best = Math.max(best ?? 0, r.zmax);
    }
    return best;
  }

  async sizeBytes() {
    if (navigator.storage?.estimate) return (await navigator.storage.estimate()).usage || 0;
    return this.regions.reduce((a, r) => a + r.bytes, 0);
  }

  /** Remove tiles no remaining downloaded area needs. keep(z,x,y) => true to keep a tile. */
  async prune(keep) {
    const cache = await this.cache;
    for (const req of await cache.keys()) {
      const m = req.url.match(/\/(\d+)\/(\d+)\/(\d+)$/);
      if (m && !keep(+m[1], +m[2], +m[3])) await cache.delete(req);
    }
  }

  async deleteRegion(key) {
    this.regions = this.regions.filter(r => r.key !== key);
    this.saveRegions();
    await this.prune((z, x, y) => this.regions.some(r => inRegion(r, z, x, y)));
  }

  async clearBrowsingCache() {
    await this.prune((z, x, y) => this.regions.some(r => inRegion(r, z, x, y)));
  }

  /** Download an area. onProgress(done, total, bytes). Resolves to {status, message}. */
  async downloadRegion({ key, en, ar, bbox, zmin, zmax }, onProgress, signal) {
    zmax = Math.min(zmax, SOURCE_MAX_ZOOM);
    const tiles = listTiles(bbox, zmin, zmax);
    if (tiles.length > MAX_TILES) return { status: "failed", message: `${tiles.length.toLocaleString()} tiles is over the ${MAX_TILES.toLocaleString()} tile limit.` };
    const cache = await this.cache;
    let done = 0, bytes = 0, failed = 0, next = 0, over = false;
    const record = complete => {
      this.regions = this.regions.filter(r => r.key !== key);
      this.regions.push({ key, en, ar, bbox, zmin, zmax, tiles: tiles.length, bytes, complete });
      this.saveRegions();
    };
    const worker = async () => {
      while (next < tiles.length && !signal.aborted && !over) {
        const [z, x, y] = tiles[next++];
        const hit = await cache.match(KEY(z, x, y));
        let size = 0;
        if (hit && Date.now() - +hit.headers.get("x-saved") < FRESH_MS) size = (await hit.arrayBuffer()).byteLength;
        else {
          for (let attempt = 0; ; attempt++) {
            try { const data = await this.download(z, x, y, signal); size = data.byteLength; await this.put(z, x, y, data); break; }
            catch (e) {
              if (signal.aborted) return;
              if (attempt === 3) { failed++; break; }
              await new Promise(res => setTimeout(res, 800 * 2 ** attempt));
            }
          }
        }
        bytes += size; done++;
        if (bytes > MAX_BYTES - 2_000_000) over = true;
        onProgress(done, tiles.length, bytes);
      }
    };
    await Promise.all([worker(), worker(), worker(), worker()]);  // OpenFreeMap allows 4 at a time
    if (signal.aborted) { record(false); return { status: "cancelled", message: "Download stopped. What's saved so far stays." }; }
    if (over) { record(false); return { status: "failed", message: "This area is over the 50 MB limit. Choose a smaller area." }; }
    record(failed === 0);
    return failed ? { status: "partial", message: `${failed} tiles couldn't be downloaded. Try again to finish.` }
      : { status: "done", message: `${en} is saved for offline use.` };
  }
}
