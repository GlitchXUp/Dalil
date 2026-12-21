// Offline bilingual place search for the phone. Same rules as saudi_data.py on the desktop.
"use strict";

const AR_FOLD = { "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي", "ـ": "" };
const ARTICLES = new Set(["al", "an", "as", "ash", "ar", "at", "ad", "adh", "az", "el", "the"]);
const SYNONYMS = {
  mecca: "makkah", makka: "makkah", medina: "madinah", madina: "madinah", jiddah: "jeddah", jedda: "jeddah",
  riyad: "riyadh", rd: "road", st: "street", hwy: "highway", center: "centre", masjid: "mosque",
  intl: "international", abdul: "abd", khubar: "khobar",
};
export const KIND_LABELS = {
  city: ["City", "مدينة"], town: ["Town", "محافظة"], district: ["District", "حي"], village: ["Village", "قرية"],
  road: ["Road", "طريق"], landmark: ["Landmark", "معلم"], mosque: ["Mosque", "مسجد"], fuel: ["Fuel station", "محطة وقود"],
  cafe: ["Café", "مقهى"], rest: ["Rest area", "استراحة"], hospital: ["Hospital", "مستشفى"], street: ["Street", "شارع"],
  poi: ["Place", "مكان"], region: ["Region", "منطقة"], pin: ["Dropped pin", "موقع محدد"], me: ["Where you are now", "موقعك الحالي"],
  saved: ["Saved place", "مكان محفوظ"],
};

/** Places the user named themselves ("My home", "Office"...), kept on the phone. */
export class SavedPlaces {
  constructor() {
    try { this.items = JSON.parse(localStorage.getItem("savedPlaces") || "[]"); } catch { this.items = []; }
  }
  write() { localStorage.setItem("savedPlaces", JSON.stringify(this.items)); }
  add(name, lat, lon, where = "") {
    this.items = this.items.filter(s => s.name.toLowerCase() !== name.toLowerCase());  // same name: replace it
    this.items.push({ name, lat: +lat.toFixed(6), lon: +lon.toFixed(6), where });
    this.write();
  }
  remove(name) { this.items = this.items.filter(s => s.name !== name); this.write(); }
  rename(old, name) { for (const s of this.items) if (s.name === old) s.name = name; this.write(); }
  has(name) { return this.items.some(s => s.name.toLowerCase() === name.toLowerCase()); }
  place(s) { return makePlace({ kind: "saved", en: s.name, ar: "", lat: s.lat, lon: s.lon, detail: "Saved place", area: s.where || "" }); }
  places() { return [...this.items].sort((a, b) => a.name.localeCompare(b.name)).map(s => this.place(s)); }
  /** "home" finds "My home": every word typed starts one of the name's words. */
  match(query) {
    const tokens = normalize(query).split(" ").filter(Boolean);
    const raw = query.toLowerCase().split(/\s+/).filter(Boolean);
    if (!tokens.length && !raw.length) return [];
    return this.items.filter(s => {
      const words = [...normalize(s.name).split(" "), ...s.name.toLowerCase().split(/\s+/)];
      return (tokens.length ? tokens : raw).every(t => words.some(w => w.startsWith(t)));
    }).map(s => this.place(s));
  }
}
export const POI_KINDS = {
  mosque: ["Mosques", "مساجد", "#00A86B"], fuel: ["Fuel / SASCO", "محطات وقود", "#FFB020"],
  cafe: ["Cafés", "مقاهي", "#D79A6B"], rest: ["Rest areas", "استراحات", "#8AA4FF"], hospital: ["Hospitals", "مستشفيات", "#FF5C6C"],
};
const SMALL = new Set(["poi", "street", "mosque", "fuel", "cafe"]);
const SAUDI = { w: 34.4, s: 16.2, e: 55.8, n: 32.3 };

export function normalize(text) {
  let t = (text || "").toLowerCase().replace(/['’]/g, "").normalize("NFKD").replace(/\p{M}/gu, "");
  t = t.replace(/[أإآٱىةؤئـ]/g, c => AR_FOLD[c]).replace(/[\u0660-\u0669]/g, c => String(c.charCodeAt(0) - 0x660));
  const tokens = t.match(/[\p{L}\p{N}]+/gu) || [];
  const out = [];
  for (let w of tokens) {
    if (ARTICLES.has(w)) continue;
    if (w.startsWith("ال") && w.length > 4) w = w.slice(2);
    out.push(SYNONYMS[w] || w);
  }
  return (out.length ? out : tokens).join(" ");
}

export function distanceKm(lat1, lon1, lat2, lon2) {
  const r = Math.PI / 180, p1 = lat1 * r, p2 = lat2 * r;
  const a = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((lon2 - lon1) * r / 2) ** 2;
  return 12742 * Math.asin(Math.min(1, Math.sqrt(a)));
}

export function parseCoordinates(text) {
  const m = text.replace("،", ",").match(/^\s*(-?\d{1,2}(?:\.\d+)?)\s*°?\s*[NnشS]?\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*°?\s*[EeقW]?\s*$/);
  if (!m) return null;
  const lat = +m[1], lon = +m[2];
  return lat >= SAUDI.s && lat <= SAUDI.n && lon >= SAUDI.w && lon <= SAUDI.e ? [lat, lon] : null;
}

export function makePlace(p) {
  const label = (KIND_LABELS[p.kind] || ["Place"])[0];
  p.title = p.en || p.ar || p.detail || label;
  const where = [];
  for (const part of [p.area, p.city_en || p.city_ar]) if (part && part !== p.title && !where.includes(part)) where.push(part);
  p.subtitle = `${p.detail || label}${where.length ? " · " + where.join(", ") : ""}`;
  return p;
}

function lowerBound(list, key) {
  let lo = 0, hi = list.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (list[m] < key) lo = m + 1; else hi = m; }
  return lo;
}

export class Gazetteer {
  static async load(url) {
    const buf = await (await fetch(url)).arrayBuffer();
    return new Gazetteer(buf);
  }

  constructor(buf) {
    const bytes = new Uint8Array(buf);
    if (new TextDecoder().decode(bytes.subarray(0, 8)) !== "DALILPL1") throw new Error("places.bin is not a Dalil place file");
    const size = new DataView(buf).getUint32(8, true);
    const head = JSON.parse(new TextDecoder().decode(bytes.subarray(12, 12 + size)));
    let pos = 12 + size;
    const types = { B: Uint8Array, i: Int32Array, I: Uint32Array };
    for (const [name, code, count] of head.arrays) {
      pos += (4 - pos % 4) % 4;
      const T = types[code];
      this[name] = new T(buf, pos, count);
      pos += count * T.BYTES_PER_ELEMENT;
    }
    this.count = head.count;
    this.curatedFrom = head.count - head.curated;
    this.kinds = head.kinds;
    this.strings = head.strings;
    this.vocab = new TextDecoder().decode(this.vocab).split("\n");
    this.decoder = new TextDecoder();
  }

  place(i) {
    const s = this.strings, t = this.text;
    return makePlace({
      id: i, kind: this.kinds[this.kind[i]], score: this.score[i], lat: this.lat[i] / 1e6, lon: this.lon[i] / 1e6,
      en: this.decoder.decode(t.subarray(this.en_off[i], this.en_off[i + 1])),
      ar: this.decoder.decode(t.subarray(this.ar_off[i], this.ar_off[i + 1])),
      city_en: s[this.city_en[i]], city_ar: s[this.city_ar[i]], detail: s[this.detail[i]], area: s[this.area[i]],
    });
  }

  search(query, near, limit = 8) {
    const coords = parseCoordinates(query);
    if (coords) return [makePlace({ kind: "pin", en: `${coords[0].toFixed(5)}, ${coords[1].toFixed(5)}`, ar: "", lat: coords[0], lon: coords[1] })];
    const norm = normalize(query);
    if (norm.length < 2 && !/^\d+$/.test(norm)) return [];
    let found = this.match(norm, near);
    if (!found.length) found = this.fuzzy(norm);
    const results = [];
    for (const [, p] of found) {
      const label = normalize(p.title);
      const dup = results.some(q => (normalize(q.title) === label || (q.ar && q.ar === p.ar))
        && distanceKm(q.lat, q.lon, p.lat, p.lon) < (q.kind === "city" || p.kind === "city" ? 25 : 2));
      if (!dup) { results.push(p); if (results.length === limit) break; }
    }
    return results;
  }

  match(norm, near) {
    // Every query word must be the start of one of the place's words.
    const ranges = norm.split(" ").map(w => [lowerBound(this.vocab, w), lowerBound(this.vocab, w + "\uffff")]);
    if (ranges.some(([lo, hi]) => lo === hi)) return [];
    ranges.sort((a, b) => (a[1] - a[0]) - (b[1] - b[0]));
    const { tok_start: start, tok_ids: ids } = this;
    const hits = [];
    for (let i = 0; i < this.count; i++) {
      let all = true;
      for (const [lo, hi] of ranges) {
        let ok = false;
        for (let k = start[i]; k < start[i + 1]; k++) { const t = ids[k]; if (t >= lo && t < hi) { ok = true; break; } }
        if (!ok) { all = false; break; }
      }
      if (all) hits.push(i);
    }
    // Rough order first (importance and distance), then the exact ranking on the best few hundred.
    const [nlat, nlon] = near;
    const rough = hits.map(i => {
      const d = Math.log10(1 + distanceKm(this.lat[i] / 1e6, this.lon[i] / 1e6, nlat, nlon));
      const small = SMALL.has(this.kinds[this.kind[i]]);
      return [this.score[i] - (small ? Math.min(60, 18 * d) : Math.min(30, 8 * d)), i];
    }).sort((a, b) => b[0] - a[0]).slice(0, 800);
    return rough.map(([, i]) => { const p = this.place(i); return [this.rank(p, norm, near), p]; }).sort((a, b) => b[0] - a[0]);
  }

  rank(p, norm, near) {
    let rank = p.score;
    const labels = [normalize(p.en), normalize(p.ar)];
    const short = p.kind === "city" && labels.some(l => l.split(" ")[0] === norm);
    if (labels.includes(norm) || short) rank += 60;
    else if (labels.some(l => l.startsWith(norm))) rank += 30;
    else if (labels.some(l => l.includes(" " + norm))) rank += 12;
    else if (p.detail && normalize(p.detail).startsWith(norm)) rank += 5;
    else rank -= 25;
    const small = SMALL.has(p.kind);
    if (small && p.detail && normalize(p.detail).startsWith(norm)) rank = Math.min(rank, p.score + 20);
    const d = Math.log10(1 + distanceKm(p.lat, p.lon, near[0], near[1]));
    return rank - (small ? Math.min(60, 18 * d) : Math.min(30, 8 * d));
  }

  fuzzy(norm) {
    const out = [];
    for (let i = this.curatedFrom; i < this.count; i++) {
      const p = this.place(i);
      const ratio = Math.max(...[p.en, p.ar].filter(Boolean).map(n => similarity(norm, normalize(n))));
      if (ratio > 0.68) out.push([ratio, p]);
    }
    return out.sort((a, b) => b[0] - a[0]);
  }

  pois(kind, w, s, e, n, limit = 400) {
    const k = this.kinds.indexOf(kind), out = [];
    const W = w * 1e6, S = s * 1e6, E = e * 1e6, N = n * 1e6;
    for (let i = 0; i < this.count; i++) {
      if (this.kind[i] === k && this.lat[i] >= S && this.lat[i] <= N && this.lon[i] >= W && this.lon[i] <= E) out.push(i);
    }
    out.sort((a, b) => this.score[b] - this.score[a] || a - b);
    return out.slice(0, limit).map(i => this.place(i));
  }

  nearestLabel(lat, lon) {
    const want = new Set(["district", "town", "village", "city"].map(k => this.kinds.indexOf(k)));
    const d = 0.03 * 1e6, la = lat * 1e6, lo = lon * 1e6;
    let best = -1, bestKm = Infinity;
    for (let i = 0; i < this.count; i++) {
      if (!want.has(this.kind[i]) || Math.abs(this.lat[i] - la) > d || Math.abs(this.lon[i] - lo) > d) continue;
      const km = distanceKm(lat, lon, this.lat[i] / 1e6, this.lon[i] / 1e6);
      if (km < bestKm) { bestKm = km; best = i; }
    }
    if (best < 0) return `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
    const p = this.place(best), city = p.city_en || p.city_ar;
    return city && city !== p.title ? `Near ${p.title}, ${city}` : `Near ${p.title}`;
  }
}

/* difflib.SequenceMatcher.ratio() equivalent, good enough for short names. */
function similarity(a, b) {
  if (!a || !b) return 0;
  const match = (a0, a1, b0, b1) => {
    if (a0 >= a1 || b0 >= b1) return 0;
    let best = 0, bi = 0, bj = 0;
    for (let i = a0; i < a1; i++) for (let j = b0; j < b1; j++) {
      let k = 0;
      while (i + k < a1 && j + k < b1 && a[i + k] === b[j + k]) k++;
      if (k > best) { best = k; bi = i; bj = j; }
    }
    return best ? best + match(a0, bi, b0, bj) + match(bi + best, a1, bj + best, b1) : 0;
  };
  return 2 * match(0, a.length, 0, b.length) / (a.length + b.length);
}
