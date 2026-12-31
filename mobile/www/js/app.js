// Dalil for Android: map, search, directions, live GPS navigation and offline maps.
"use strict";
import { Gazetteer, POI_KINDS, KIND_LABELS, SavedPlaces, makePlace, distanceKm } from "./places.js";
import { RoadGraph, OfflineRouter, osrmRoute, RouteError, formatDistance, formatDuration } from "./router.js";
import { TileStore, countTiles, SOURCE_MAX_ZOOM, MAX_TILES } from "./tiles.js";

const $ = id => document.getElementById(id);
const Plugins = window.Capacitor?.Plugins || {};
const native = !!window.Capacitor?.isNativePlatform?.();
const RIYADH = [24.7136, 46.6753];
const C = { cyan: "#00E5FF", green: "#00A86B", text: "#F3F4F6", muted: "#98A2B0", bg: "#0D0F12" };
const EMPTY = { type: "FeatureCollection", features: [] };
const RAD = Math.PI / 180;

/* ---------------------------------------------------------------- icons */
const TURN = {
  depart: "M12 20V5M6 11l6-6 6 6", straight: "M12 20V5M6 11l6-6 6 6",
  right: "M6 20v-8a3 3 0 013-3h10M14 4l5 5-5 5", left: "M18 20v-8a3 3 0 00-3-3H5M10 4L5 9l5 5",
  "slight-right": "M8 20v-7l8-8M9.5 5H16v6.5", "slight-left": "M16 20v-7L8 5M14.5 5H8v6.5",
  "sharp-right": "M7 20V6l10 10M17 9v7h-7", "sharp-left": "M17 20V6L7 16M7 9v7h7",
  uturn: "M17 20V9a5 5 0 00-10 0v7M3 12l4 4 4-4", merge: "M12 20v-6L6 8M12 14V4M8 8l4-4 4 4",
  roundabout: "M12 21v-5M12 16a5 5 0 115-5M14 8l3 3 3-3", arrive: "M6 21V4M6 4h12l-3 4 3 4H6",
};
const GLYPH = {
  mosque: "M4 20h16M6 20v-7h12v7M6 13c0-4 6-5 6-8 0 3 6 4 6 8M10.5 20v-3a1.5 1.5 0 013 0v3",
  fuel: "M5 20V5a1 1 0 011-1h7a1 1 0 011 1v15M4 20h11M7.5 8h4M14 11h2a1.5 1.5 0 011.5 1.5V16a1.5 1.5 0 003 0V9l-3-3",
  cafe: "M5 9h11v5a4 4 0 01-4 4H9a4 4 0 01-4-4zM16 10h1.5a2.5 2.5 0 010 5H16M8 3v2.5M12 3v2.5M5 21h11",
  rest: "M4 20L12 5l8 15M2.5 20h19M9 20l3-6 3 6", hospital: "M5 4h14v16H5zM12 8v8M8 12h8",
};
const KIND_ICON = {
  city: "M4 20h16M6 20V9l6-4v15M12 20V9l6 3v8", town: "M4 20h16M6 20V9l6-4v15M12 20V9l6 3v8", village: "M4 20h16M6 20V9l6-4v15M12 20V9l6 3v8",
  district: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z", region: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  road: "M8 4L4 20M16 4l4 16M12 5v2M12 11v2M12 17v2", street: "M8 4L4 20M16 4l4 16M12 5v2M12 11v2M12 17v2",
  landmark: "M12 4l2.5 5.2 5.7.7-4.2 3.9 1.1 5.7L12 16.7l-5.1 2.8L8 13.8 3.8 9.9l5.7-.7z",
  saved: "M12 4l2.5 5.2 5.7.7-4.2 3.9 1.1 5.7L12 16.7l-5.1 2.8L8 13.8 3.8 9.9l5.7-.7z",
  me: "M3 11l18-8-8 18-2-8z", pin: "M12 21s7-6.5 7-11.5A7 7 0 005 9.5C5 14.5 12 21 12 21zM12 7.5a2 2 0 100 4 2 2 0 000-4z",
  ...GLYPH,
};
function svg(path, size = 24) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  el.setAttribute("viewBox", `0 0 ${size} ${size}`);
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", path);
  el.append(p);
  return el;
}

/* ---------------------------------------------------------------- formatting */
const km = m => m < 950 ? `${Math.max(0, Math.round(m / 10) * 10)} m` : m < 99500 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 1000).toLocaleString("en")} km`;
const mins = s => { const m = Math.max(1, Math.round(s / 60)); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min`; };
const clock = s => new Date(Date.now() + s * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
const metresBetween = (lat1, lon1, lat2, lon2) => distanceKm(lat1, lon1, lat2, lon2) * 1000;

/* ---------------------------------------------------------------- download regions (as on the desktop) */
const REGIONS = [
  ["riyadh", "Riyadh", "الرياض", 24.7136, 46.6753, 32], ["jeddah", "Jeddah", "جدة", 21.5433, 39.1728, 30],
  ["makkah", "Makkah", "مكة المكرمة", 21.4225, 39.8262, 20], ["madinah", "Madinah", "المدينة المنورة", 24.4672, 39.6112, 20],
  ["dammam", "Dammam / Khobar", "الدمام / الخبر", 26.36, 50.12, 26], ["neom", "NEOM", "نيوم", 28.0, 35.2, 40],
  ["tabuk", "Tabuk", "تبوك", 28.3835, 36.5662, 20], ["abha", "Abha / Khamis Mushait", "أبها / خميس مشيط", 18.26, 42.6, 24],
  ["taif", "Taif", "الطائف", 21.2703, 40.4158, 18], ["buraydah", "Buraydah / Unaizah", "بريدة / عنيزة", 26.22, 43.98, 26],
  ["hail", "Hail", "حائل", 27.5219, 41.6907, 18], ["ahsa", "Al-Ahsa", "الأحساء", 25.38, 49.59, 20],
  ["jubail", "Jubail", "الجبيل", 27.01, 49.6, 20], ["yanbu", "Yanbu", "ينبع", 24.03, 38.15, 22],
  ["jazan", "Jazan", "جازان", 16.8892, 42.57, 18], ["najran", "Najran", "نجران", 17.54, 44.22, 20],
  ["alula", "AlUla", "العلا", 26.62, 37.92, 20], ["ksa", "Saudi Arabia overview", "المملكة العربية السعودية", 24, 45, 0],
].map(([key, en, ar, lat, lon, radius]) => ({ key, en, ar, lat, lon, radius }));
const SAUDI_BOUNDS = [34.4, 16.2, 55.8, 32.3];
const regionBox = (r, radius) => {
  if (r.key === "ksa") return SAUDI_BOUNDS;
  const dLat = radius / 110.6, dLon = radius / (111.3 * Math.cos(r.lat * RAD));
  return [r.lon - dLon, r.lat - dLat, r.lon + dLon, r.lat + dLat];
};

/* ---------------------------------------------------------------- state */
const store = new TileStore();
const saved = new SavedPlaces();
const GOLD = "#FFC857";
let gazetteer = null, graph = null, graphLoading = null;
let map, popup = null, route = null, nav = null, me = null, meMarker = null, chip = "", online = navigator.onLine;
let from = null, to = null, request = 0, toastTimer = 0, download = null;
const pins = { from: null, to: null, place: null };
const isOffline = () => store.offline || !online;

function toast(text, ms = 5000) {
  $("toast").textContent = text; $("toast").hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $("toast").hidden = true; }, ms);
}

/* ---------------------------------------------------------------- map style (Midnight Asphalt) */
const EN = ["coalesce", ["get", "name:en"], ["get", "name:latin"], ["get", "name"]];
const AR = ["coalesce", ["get", "name:ar"], ["get", "name:nonlatin"], ""];
const BILINGUAL = ["case", ["any", ["==", AR, ""], ["==", AR, EN]], EN, ["format", EN, {}, "\n", {}, AR, { "font-scale": 1.05 }]];
const width = (...stops) => ["interpolate", ["exponential", 1.5], ["zoom"], ...stops];
const cls = (...c) => ["match", ["get", "class"], c, true, false];
const road = (id, classes, color, w, minzoom) => ({ id, type: "line", source: "osm", "source-layer": "transportation", minzoom,
  filter: cls(...classes), layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": color, "line-width": w } });
const label = (id, layer, filter, size, color, o = {}) => ({ id, type: "symbol", source: "osm", "source-layer": layer, filter, minzoom: o.min || 0, maxzoom: o.max || 24,
  layout: { "text-field": BILINGUAL, "text-font": [o.bold ? "Noto Sans Bold" : "Noto Sans Regular"], "text-size": size, "text-max-width": 8, "text-padding": 6,
            "symbol-sort-key": ["coalesce", ["get", "rank"], 99] },
  paint: { "text-color": color, "text-halo-color": C.bg, "text-halo-width": 1.6 } });
const origin = location.origin;
const style = () => ({
  version: 8,
  glyphs: origin + "/fonts/{fontstack}/{range}.pbf",
  sources: {
    osm: { type: "vector", url: "dalil://tilejson/14",
           attribution: '<a href="https://openfreemap.org">OpenFreeMap</a> © OpenMapTiles · © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · Places: Overture Maps' },
    highways: { type: "geojson", data: EMPTY, tolerance: 0.6 }, cities: { type: "geojson", data: EMPTY },
    route: { type: "geojson", data: EMPTY, tolerance: 0.2 }, done: { type: "geojson", data: EMPTY, tolerance: 0.2 },
    pois: { type: "geojson", data: EMPTY }, accuracy: { type: "geojson", data: EMPTY }, saved: { type: "geojson", data: EMPTY },
    satellite: { type: "raster", tileSize: 256, maxzoom: 19,
                 tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
                 attribution: 'Powered by <a href="https://www.esri.com">Esri</a> · Imagery © Esri, Maxar, Earthstar Geographics' },
  },
  layers: [
    { id: "land", type: "background", paint: { "background-color": C.bg } },
    { id: "satellite", type: "raster", source: "satellite", layout: { visibility: "none" }, paint: { "raster-fade-duration": 150 } },
    { id: "highways", type: "line", source: "highways", layout: { "line-cap": "round", "line-join": "round" },
      paint: { "line-color": ["match", ["get", "class"], "motorway", "#465566", "#303B47"], "line-width": width(4, .6, 8, 1.6, 14, 6) } },
    { id: "green", type: "fill", source: "osm", "source-layer": "landcover", filter: cls("grass", "wood", "farmland"), paint: { "fill-color": "#101913", "fill-opacity": .8 } },
    { id: "urban", type: "fill", source: "osm", "source-layer": "landuse", filter: cls("residential", "suburb", "neighbourhood", "commercial", "industrial", "retail"), paint: { "fill-color": "#12161B" } },
    { id: "park", type: "fill", source: "osm", "source-layer": "park", minzoom: 9, paint: { "fill-color": "#10201A", "fill-opacity": .55 } },
    { id: "water", type: "fill", source: "osm", "source-layer": "water", paint: { "fill-color": "#0A1C26" } },
    road("path", ["path", "track"], "#1B2028", width(14, .6, 18, 2), 14),
    road("minor", ["minor", "service"], "#20262F", width(12, .4, 14, 1.5, 18, 12), 12),
    road("tertiary", ["tertiary"], "#262D37", width(10, .5, 14, 2.5, 18, 16), 10),
    road("secondary", ["secondary"], "#2C3541", width(8, .5, 14, 3.5, 18, 20), 8),
    road("primary", ["primary"], "#34404E", width(6, .5, 14, 4.5, 18, 24), 6),
    road("trunk", ["trunk"], "#3C4A59", width(5, .6, 14, 5.5, 18, 28), 5),
    road("motorway", ["motorway"], "#4A5B6D", width(4, .7, 14, 6.5, 18, 32), 4),
    { id: "building", type: "fill", source: "osm", "source-layer": "building", minzoom: 14, paint: { "fill-color": "#1A2028" } },
    { id: "border", type: "line", source: "osm", "source-layer": "boundary", filter: ["all", ["<=", ["get", "admin_level"], 4], ["!=", ["get", "maritime"], 1]],
      paint: { "line-color": ["match", ["get", "admin_level"], 2, "#566273", "#2B333F"], "line-width": ["match", ["get", "admin_level"], 2, 1.4, .8], "line-dasharray": [3, 2] } },
    { id: "route-edge", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#04323A", "line-width": width(5, 6, 14, 12, 18, 26) } },
    { id: "route", type: "line", source: "route", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": C.cyan, "line-width": width(5, 3.5, 14, 7.5, 18, 18) } },
    { id: "done", type: "line", source: "done", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#2B5E68", "line-width": width(5, 3.5, 14, 7.5, 18, 18) } },
    { id: "accuracy", type: "fill", source: "accuracy", paint: { "fill-color": C.cyan, "fill-opacity": .1, "fill-outline-color": "rgba(0,229,255,.45)" } },
    { id: "road-name", type: "symbol", source: "osm", "source-layer": "transportation_name", minzoom: 12, filter: ["!", cls("path", "track", "rail")],
      layout: { "symbol-placement": "line", "symbol-spacing": 380, "text-font": ["Noto Sans Regular"], "text-size": width(12, 11, 17, 14),
                "text-field": ["case", ["any", ["==", AR, ""], ["==", AR, EN]], EN, ["concat", EN, "  ", AR]], "text-rotation-alignment": "map" },
      paint: { "text-color": "#A9B4C2", "text-halo-color": C.bg, "text-halo-width": 1.5 } },
    { id: "poi", type: "symbol", source: "pois",
      layout: { "icon-image": ["concat", "poi-", ["get", "kind"]], "icon-size": ["interpolate", ["linear"], ["zoom"], 5, .55, 13, .95], "icon-allow-overlap": true,
                "text-field": ["step", ["zoom"], "", 14, ["get", "title"]], "text-font": ["Noto Sans Regular"], "text-size": 12, "text-offset": [0, 1.4],
                "text-anchor": "top", "text-optional": true, "text-max-width": 9 },
      paint: { "text-color": C.text, "text-halo-color": C.bg, "text-halo-width": 1.6 } },
    { id: "saved", type: "symbol", source: "saved",
      layout: { "icon-image": "saved-star", "icon-size": ["interpolate", ["linear"], ["zoom"], 5, .65, 13, 1], "icon-allow-overlap": true,
                "text-field": ["step", ["zoom"], "", 11, ["get", "title"]], "text-font": ["Noto Sans Bold"], "text-size": 13,
                "text-offset": [0, 1.5], "text-anchor": "top", "text-optional": true },
      paint: { "text-color": GOLD, "text-halo-color": C.bg, "text-halo-width": 1.8 } },
    label("district", "place", cls("suburb", "quarter", "neighbourhood"), width(11, 11, 16, 15), "#8C97A6", { min: 11, max: 17 }),
    label("village", "place", cls("village", "hamlet"), 12, "#8C97A6", { min: 9.5, max: 16 }),
    label("town", "place", cls("town"), width(7, 11.5, 13, 17), "#C3CBD6", { min: 6.5, max: 15 }),
    { id: "cities", type: "symbol", source: "cities", maxzoom: 12,
      layout: { "text-field": ["format", ["get", "en"], {}, "\n", {}, ["get", "ar"], { "font-scale": 1.05 }], "text-font": ["Noto Sans Bold"], "text-size": 13 },
      paint: { "text-color": C.text, "text-halo-color": C.bg, "text-halo-width": 1.6 } },
    label("city", "place", cls("city"), width(4, 12, 11, 22), C.text, { min: 3.5, max: 13, bold: true }),
  ],
});

/* Map tiles come through this protocol so they can be saved for offline use. */
let depth = SOURCE_MAX_ZOOM;
maplibregl.addProtocol("dalil", async (params, abort) => {
  const json = params.url.match(/^dalil:\/\/tilejson\/(\d+)/);
  if (json) return { data: { tilejson: "3.0.0", tiles: ["dalil://t/{z}/{x}/{y}"], minzoom: 0, maxzoom: Math.min(+json[1], SOURCE_MAX_ZOOM) } };
  const [, z, x, y] = params.url.match(/^dalil:\/\/t\/(\d+)\/(\d+)\/(\d+)/);
  return { data: await store.tile(+z, +x, +y, abort.signal) };
});
function matchDepth() {  // offline: stretch the deepest saved zoom instead of asking for tiles that aren't there
  const c = map.getCenter();
  const want = isOffline() ? (store.depth(c.lat, c.lng) ?? SOURCE_MAX_ZOOM) : SOURCE_MAX_ZOOM;
  if (want !== depth) { depth = want; map.getSource("osm").setUrl(`dalil://tilejson/${depth}?${Date.now()}`); }
}

/* ---------------------------------------------------------------- satellite view */
// Photos from Esri World Imagery with Dalil's roads and names on top. Online only: Esri doesn't allow saving them.
const DRAWN = ["green", "urban", "park", "water", "path", "minor", "building", "highways"];
const ROADS = ["tertiary", "secondary", "primary", "trunk", "motorway"];
// Your own Esri key, if this build has one (see "Satellite key" in the README). Without it the keyless address stays.
async function useEsriKey(url) {
  try {
    const r = await fetch(url), key = r.ok ? (await r.text()).trim() : "";
    if (!/^[\w.~-]{20,}$/.test(key)) return;
    map.getSource("satellite").setTiles(["https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?token=" + key]);
  } catch { /* no key in this build */ }
}
let satellite = localStorage.getItem("satellite") === "1";
function setSatellite(on, quiet = false) {
  if (on && isOffline()) { if (!quiet) toast("Satellite view needs internet. It's off while Dalil is offline."); on = false; }
  else satellite = on;
  map.setLayoutProperty("satellite", "visibility", on ? "visible" : "none");
  for (const id of DRAWN) map.setLayoutProperty(id, "visibility", on ? "none" : "visible");
  for (const id of ROADS) map.setPaintProperty(id, "line-opacity", on ? .45 : 1);
  $("layers").classList.toggle("on", on);
  $("layers").setAttribute("aria-label", on ? "Map view" : "Satellite view");
  localStorage.setItem("satellite", satellite ? "1" : "0");
}

/* ---------------------------------------------------------------- status and connectivity */
function updateStatus() {
  const [state, text] = !isOffline() ? ["online", "ONLINE"] : store.regions.length ? ["ready", "OFFLINE READY"] : ["empty", "OFFLINE"];
  $("status").dataset.state = state; $("statusText").textContent = text;
}
function applyMode() {
  map.getSource("highways").setData(isOffline() ? "data/highways.geojson" : EMPTY);
  map.getSource("cities").setData(isOffline() ? "data/cities.geojson" : EMPTY);
  depth = -1; matchDepth();
  updateStatus();
  setSatellite(satellite, true);  // back on by itself when the connection returns
}
async function watchNetwork() {
  const set = up => { if (up !== online) { online = up; applyMode(); } };
  if (Plugins.Network) {
    try { set((await Plugins.Network.getStatus()).connected); } catch {}
    Plugins.Network.addListener("networkStatusChange", s => set(s.connected));
  } else {
    addEventListener("online", () => set(true)); addEventListener("offline", () => set(false));
  }
}

/* ---------------------------------------------------------------- my location */
function circle(lon, lat, r) {
  const kx = r / (111320 * Math.cos(lat * RAD)), ky = r / 110600, ring = [];
  for (let i = 0; i <= 48; i++) { const a = i / 48 * 2 * Math.PI; ring.push([lon + Math.cos(a) * kx, lat + Math.sin(a) * ky]); }
  return { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [ring] } };
}
let centredOnMe = false, lastFix = null, lastGood = -Infinity;
function onPosition(pos) {
  const c = pos.coords, now = performance.now();
  if (c.accuracy > 100 && now - lastGood < 10000) return;  // a rough guess must not replace a fresh GPS fix
  if (c.accuracy <= 50) lastGood = now;
  let speed = c.speed ?? -1;
  if ((speed === null || speed < 0) && lastFix) {  // some phones leave speed empty: work it out
    const dt = (pos.timestamp - lastFix.t) / 1000;
    if (dt > 0.5) speed = metresBetween(lastFix.lat, lastFix.lon, c.latitude, c.longitude) / dt;
  }
  lastFix = { lat: c.latitude, lon: c.longitude, t: pos.timestamp };
  me = { lat: c.latitude, lon: c.longitude, acc: c.accuracy || 0, speed: speed ?? -1 };
  if (!meMarker) {
    const el = document.createElement("div"); el.className = "me";
    meMarker = new maplibregl.Marker({ element: el }).setLngLat([me.lon, me.lat]).addTo(map);
  }
  meMarker.setLngLat([me.lon, me.lat]);
  const driving = nav && nav.live;
  meMarker.getElement().hidden = !!driving;
  map.getSource("accuracy").setData(driving || !me.acc ? EMPTY : circle(me.lon, me.lat, me.acc));
  $("locate").classList.add("on");
  if (from?.kind === "me" && !nav) from = myPlace();
  if (driving) follow(me);
  if (!centredOnMe && !route && !nav) { centredOnMe = true; flyToMe(); }
}
function onPositionError(err) {
  const denied = err?.code === 1 || /denied|permission/i.test(err?.message || "");
  toast(denied ? "Dalil needs location permission to show where you are. Allow it in the phone's Settings → Apps → Dalil."
    : "Can't find your location. Check that Location is on.");
}
async function startLocation() {
  // Without `interval`, Android only sends a position once per `timeout` (every 20 s).
  const opts = { enableHighAccuracy: true, timeout: 20000, maximumAge: 0, interval: 1000, minimumUpdateInterval: 500 };
  try {
    if (native && Plugins.Geolocation) {
      const perm = await Plugins.Geolocation.requestPermissions().catch(() => null);
      if (perm && perm.location === "denied") return onPositionError({ code: 1 });
      await Plugins.Geolocation.watchPosition(opts, (pos, err) => err ? onPositionError(err) : pos && onPosition(pos));
    } else if (navigator.geolocation) {
      navigator.geolocation.watchPosition(onPosition, onPositionError, opts);
    }
  } catch (e) { onPositionError(e); }
}
const myPlace = () => me && makePlace({ kind: "me", en: "My location", ar: "موقعي", lat: me.lat, lon: me.lon });
function flyToMe() {
  if (!me) { toast("Finding your location…", 3000); centredOnMe = false; return; }
  if (nav) { nav.follow = true; return; }
  map.flyTo({ center: [me.lon, me.lat], zoom: Math.max(map.getZoom(), 15.5), bearing: 0, pitch: 0, padding: pad(), duration: 1200 });
}

/* ---------------------------------------------------------------- search screen */
let pickerMode = "search", pickerTimer = 0, pickerResults = [];
function openPicker(mode) {
  pickerMode = mode;
  $("q").placeholder = mode === "from" ? "Start from…" : mode === "to" ? "Where to?" : "Search places, streets…";
  $("q").value = ""; $("qClear").hidden = true;
  $("picker").hidden = false;
  runSearch();  // shows My location and saved places straight away
  setTimeout(() => $("q").focus(), 50);
}
function closePicker() { $("picker").hidden = true; $("q").blur(); }
function runSearch() {
  const text = $("q").value.trim();
  const c = map.getCenter();
  const own = text ? saved.match(text) : saved.places();  // your own places first; all of them before you type
  let places = [...own, ...(text ? gazetteer.search(text, [c.lat, c.lng], Math.max(4, 12 - own.length)) : [])];
  const mine = myPlace();
  if (mine && pickerMode !== "search" && (!text || "my location".startsWith(text.toLowerCase()) || "موقعي".startsWith(text))) places = [mine, ...places];
  renderResults(places, text);
}
function renderResults(places, text = "") {
  pickerResults = places;
  const list = $("results");
  list.replaceChildren();
  if (!places.length) {
    if (text) { const li = document.createElement("li"); li.className = "empty"; li.textContent = "No matches. Try another spelling, or Arabic."; list.append(li); }
    return;
  }
  for (const p of places) {
    const li = document.createElement("li"); li.setAttribute("role", "option");
    const color = POI_KINDS[p.kind]?.[2] || (p.kind === "saved" ? GOLD : null);
    const icon = svg(KIND_ICON[p.kind] || KIND_ICON.pin); if (color) icon.style.color = color; else if (p.kind === "me") icon.style.color = C.cyan;
    const txt = document.createElement("div"); txt.className = "txt";
    const line = document.createElement("div"); line.className = "line";
    const en = document.createElement("span"); en.className = "en"; en.textContent = p.title;
    line.append(en);
    if (p.en && p.ar) { const ar = document.createElement("span"); ar.className = "arname"; ar.lang = "ar"; ar.textContent = p.ar; line.append(ar); }
    const sub = document.createElement("div"); sub.className = "sub";
    const s1 = document.createElement("span"); s1.textContent = p.subtitle; sub.append(s1);
    if (me && p.kind !== "me") { const k = document.createElement("span"); k.className = "km"; k.textContent = km(metresBetween(me.lat, me.lon, p.lat, p.lon)); sub.append(k); }
    txt.append(line, sub);
    li.append(icon, txt);
    li.onclick = () => choose(p);
    list.append(li);
  }
}
function choose(p) {
  closePicker();
  if (pickerMode === "search") return showPlace(p, true);
  if (pickerMode === "from") from = p; else to = p;
  endpointsChanged();
}

/* ---------------------------------------------------------------- bottom sheet */
function setSheet(view) {
  $("sheet").dataset.view = view;
  $("sheet").classList.remove("full");
  $("sheet").classList.toggle("small", view === "route");  // the map matters most; pull up for every turn
  $("sheet").scrollTop = 0;
  requestAnimationFrame(sheetHeight);
}
function sheetHeight() {
  const s = $("sheet"), visible = s.dataset.view === "none" || document.body.classList.contains("navigating") ? 0 : s.offsetHeight;
  document.documentElement.style.setProperty("--sheet", `${visible}px`);
  sheetPx = visible;  // not map.setPadding(): that would cancel a camera move already under way
}
let sheetPx = 0;
const pad = () => ({ top: 130, bottom: sheetPx + 10, left: 0, right: 0 });

function showPlace(p, fly) {
  setPin("place", p, "place-pin");
  $("placeTitle").textContent = p.title;
  $("placeAr").textContent = p.ar && p.ar !== p.title ? p.ar : "";
  $("placeSub").textContent = p.subtitle;
  $("placeAway").textContent = me && p.kind !== "me" ? `${km(metresBetween(me.lat, me.lon, p.lat, p.lon))} from you (straight line)` : "";
  $("placeGo").onclick = () => { to = p; if (!from && me) from = myPlace(); setPin("place", null); endpointsChanged(); };
  $("placeFrom").onclick = () => { from = p; setPin("place", null); endpointsChanged(); };
  $("placeSave").textContent = p.kind === "saved" ? "Rename" : "Save";
  $("placeSave").onclick = () => {
    if (p.kind === "saved") { if (renameSaved(p.title)) setSheet("none"); }
    else savePlace(p.lat, p.lon, p.kind === "pin" || p.kind === "me" ? "" : p.title);
  };
  setSheet("place");
  if (fly) {
    const zoom = { city: 11, town: 12.5, district: 14, village: 13.5, road: 13, region: 7.5, street: 16 }[p.kind] ?? 16.5;
    requestAnimationFrame(() => requestAnimationFrame(() => map.flyTo({ center: [p.lon, p.lat], zoom, padding: pad(), duration: 1200 })));
  }
}

function setPin(which, place, className) {
  if (pins[which]) { pins[which].remove(); pins[which] = null; }
  if (!place || (which === "from" && place.kind === "me")) return;
  const el = document.createElement("div"); el.className = className;
  pins[which] = new maplibregl.Marker({ element: el }).setLngLat([place.lon, place.lat]).addTo(map);
}

/* ---------------------------------------------------------------- spoken directions */
// Android's own text-to-speech (Google's voices include Arabic); the browser's voices when testing on a PC.
let voiceArabic = true;
const guide = window.DalilVoice.create((text, lang) => {
  const tts = Plugins.TextToSpeech;
  if (tts) {
    tts.stop().catch(() => {}).finally(() => tts.speak({ text, lang, rate: 1.0, pitch: 1.0, volume: 1.0, category: "playback" })
      .catch(() => { if (lang === "ar-SA") toast("Arabic speech isn't available on this phone. Install it in Settings → Text-to-speech, or switch the voice to English."); }));
  } else if (window.speechSynthesis) {
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text); u.lang = lang; speechSynthesis.speak(u);
  }
});
const VOICE_LABEL = { en: "🔊 EN", ar: "🔊 ع", off: "🔇" };
function setVoiceMode(mode, quiet = false) {
  if (mode === "ar" && !voiceArabic) {
    if (!quiet) toast("This phone has no Arabic voice. Add it in Settings → Text-to-speech → Install voice data → Arabic.");
    mode = quiet ? "en" : "off";
  }
  guide.mode = ["en", "ar", "off"].includes(mode) ? mode : "en";
  $("voiceBtn").textContent = VOICE_LABEL[guide.mode];
  $("voiceBtn").setAttribute("aria-label", { en: "Spoken directions in English", ar: "Spoken directions in Arabic", off: "Spoken directions off" }[guide.mode]);
  localStorage.setItem("voice", guide.mode);
  if (guide.mode === "off") Plugins.TextToSpeech?.stop().catch(() => {});
  if (!quiet) guide.say("Voice directions on.", "تم تشغيل التوجيه الصوتي");
}
async function checkArabicVoice() {
  try { voiceArabic = (await Plugins.TextToSpeech?.isLanguageSupported({ lang: "ar-SA" }))?.supported ?? true; } catch { voiceArabic = true; }
  setVoiceMode(localStorage.getItem("voice") || "en", true);
}

/* ---------------------------------------------------------------- saved places */
function askName(defaultName) {
  const name = (prompt("Name for this place, for example My home or Office:", defaultName) || "").trim().replace(/\s+/g, " ");
  return name || null;
}
function savePlace(lat, lon, defaultName = "") {
  const name = askName(defaultName);
  if (!name) return;
  if (saved.has(name) && !confirm(`You already have a place called "${name}". Replace it with this one?`)) return;
  const where = gazetteer.nearestLabel(lat, lon);
  saved.add(name, lat, lon, where.startsWith("Near ") ? where.slice(5) : "");
  refreshSaved();
  toast(`Saved as "${name}". Type it in search to find it.`);
}
function renameSaved(old) {
  const name = askName(old);
  if (!name || name === old) return false;
  saved.rename(old, name); refreshSaved();
  return true;
}
function refreshSaved() {
  const places = saved.places();
  map.getSource("saved").setData({ type: "FeatureCollection", features: places.map((p, i) => ({
    type: "Feature", properties: { title: p.title, i }, geometry: { type: "Point", coordinates: [p.lon, p.lat] } })) });
  refreshSaved.places = places;
  if ($("sheet").dataset.view === "saved") fillSaved();
}
function fillSaved() {
  const list = $("savedList");
  list.replaceChildren();
  const places = saved.places();
  if (!places.length) {
    const p = document.createElement("p"); p.className = "muted"; p.textContent = "No saved places yet. Save your home, work or any spot so you can find it by name.";
    list.append(p);
  }
  for (const p of places) {
    const card = document.createElement("div"); card.className = "card saved-row";
    const star = svg(KIND_ICON.saved); star.classList.add("star");
    const info = document.createElement("div"); info.className = "info";
    const b = document.createElement("b"); b.textContent = p.title;
    const sub = document.createElement("div"); sub.className = "muted";
    sub.textContent = (p.area || `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`) + (me ? ` · ${km(metresBetween(me.lat, me.lon, p.lat, p.lon))}` : "");
    info.append(b, sub);
    info.onclick = () => showPlace(p, true);
    const button = (path, label, action) => { const x = document.createElement("button"); x.className = "icon"; x.setAttribute("aria-label", label); x.append(svg(path)); x.onclick = action; return x; };
    card.append(star, info,
      button(TURN.depart, `Directions to ${p.title}`, () => { to = p; from = me ? myPlace() : null; endpointsChanged(); }),
      button("M4 20h4L19 9l-4-4L4 16zM13 7l4 4", `Rename ${p.title}`, () => renameSaved(p.title)),
      button("M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13", `Delete ${p.title}`, () => {
        if (confirm(`Delete "${p.title}" from your saved places?`)) { saved.remove(p.title); refreshSaved(); }
      }));
    list.append(card);
  }
}
function addStar() {
  const size = 64, c = document.createElement("canvas"); c.width = c.height = size;
  const g = c.getContext("2d");
  g.beginPath(); g.arc(32, 32, 26, 0, Math.PI * 2); g.fillStyle = "#12161B"; g.fill();
  g.lineWidth = 4; g.strokeStyle = GOLD; g.stroke();
  g.beginPath();
  for (let k = 0; k < 10; k++) { const r = k % 2 ? 7 : 16, a = -Math.PI / 2 + k * Math.PI / 5; g[k ? "lineTo" : "moveTo"](32 + r * Math.cos(a), 32 + r * Math.sin(a)); }
  g.closePath(); g.fillStyle = GOLD; g.fill();
  map.addImage("saved-star", g.getImageData(0, 0, size, size), { pixelRatio: 2 });
}

/* ---------------------------------------------------------------- directions */
function setField(id, place, placeholder) {
  const el = $(id);
  el.textContent = place ? place.title : placeholder;
  el.classList.toggle("placeholder", !place);
}
function hint(text, error = false) { $("hint").textContent = text; $("hint").hidden = !text; $("hint").classList.toggle("error", error); }

async function loadGraph() {
  if (!graphLoading) graphLoading = RoadGraph.load("data/roads.bin").then(g => (graph = g));
  return graphLoading;
}

async function findRoute(a, b) {
  if (distanceKm(a.lat, a.lon, b.lat, b.lon) < 0.02) throw new RouteError("Start and destination are the same place.");
  const g = await loadGraph();
  if (!isOffline()) {
    const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 15000);
    try { return await osrmRoute([a.lat, a.lon], [b.lat, b.lon], g.english, ctl.signal); }
    catch (e) {
      if (e instanceof RouteError) throw e;
      const r = new OfflineRouter(g).route([a.lat, a.lon], [b.lat, b.lon]);
      r.note = "The online router didn't respond, so this route uses the offline road map.";
      return r;
    } finally { clearTimeout(timer); }
  }
  return new OfflineRouter(g).route([a.lat, a.lon], [b.lat, b.lon]);
}

async function endpointsChanged(show = true) {
  if (to && !from && me) from = myPlace();  // like any phone map: start from where you are
  setField("fromText", from, "From"); setField("toText", to, "To");
  setPin("from", from, "end-pin"); setPin("to", to, "end-pin to");
  if (show) setSheet("route");
  clearRoute();
  if (!(from && to)) return hint(!from && !to ? "Choose a start and a destination, or press and hold the map." : from ? "Now choose a destination." : "Now choose a start.");
  hint("Finding the fastest route…");
  const ticket = ++request;
  try {
    const r = await findRoute(from, to);
    if (ticket === request) showRoute(r);
  } catch (e) {
    if (ticket !== request) return;
    if (!(e instanceof RouteError)) console.error(e);
    hint(e instanceof RouteError ? e.message : "The route couldn't be calculated. Try another point.", true);
  }
}

function clearRoute() {
  if (nav) stopNav(false);
  route = null;
  $("summary").hidden = true; $("steps").replaceChildren();
  if (map) { map.getSource("route").setData(EMPTY); map.getSource("done").setData(EMPTY); }
}

function showRoute(r, keepNav = false) {
  route = prepare(r);
  map.getSource("route").setData(line(r.coords));
  map.getSource("done").setData(EMPTY);
  fillRoute(r);
  if (keepNav) return;
  hint("");
  if ($("sheet").dataset.view !== "route") return;  // recalculated in the background: leave the camera alone
  const b = r.coords.reduce((b, c) => b.extend(c), new maplibregl.LngLatBounds(r.coords[0], r.coords[0]));
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const p = map.getPadding();  // the map keeps the last fly-to's padding and adds ours on top, so ask only for the difference
    map.fitBounds(b, { padding: { top: 150 - p.top, bottom: sheetPx + 30 - p.bottom, left: 40 - p.left, right: 70 - p.right }, maxZoom: 16, duration: 1000, bearing: 0, pitch: 0 });
  }));
}

function fillRoute(r) {
  $("time").textContent = formatDuration(r.duration);
  $("dist").textContent = `${formatDistance(r.distance)}  ·  Arrive ${clock(r.duration)}`;
  $("badge").textContent = r.source === "online" ? "Online route" : "Offline route";
  $("badge").className = `badge ${r.source}`;
  $("note").textContent = r.note || ""; $("note").hidden = !r.note;
  $("go").textContent = from?.kind === "me" ? "Start" : "Practice drive";
  $("summary").hidden = false;
  const list = $("steps");
  list.replaceChildren(...r.steps.map((s, i) => {
    const li = document.createElement("li");
    const t = document.createElement("div"); t.className = "txt"; t.textContent = s.text;
    if (s.name_ar && !s.text.includes(s.name_ar)) { const a = document.createElement("div"); a.className = "muted ar"; a.lang = "ar"; a.textContent = s.name_ar; t.append(a); }
    const d = document.createElement("span"); d.className = "d"; d.textContent = s.icon === "arrive" ? "" : formatDistance(s.distance);
    li.append(svg(TURN[s.icon] || TURN.straight), t, d);
    li.onclick = () => { if (!nav) map.flyTo({ center: r.coords[s.start], zoom: 16.5, padding: pad(), duration: 900 }); };
    return li;
  }));
}

async function reroute(lat, lon) {
  if (!nav || !to || nav.rerouting === "busy") return;
  nav.rerouting = "busy";
  try {
    const r = await findRoute({ lat, lon }, to);
    if (nav) { showRoute(r, true); restartOnRoute(); }
  } catch { if (nav) nav.rerouting = false; }
}

/* ---------------------------------------------------------------- navigation (live GPS or practice drive) */
const PACES = [1, 5, 20, 60];
const line = coords => ({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: coords } });
function prepare(r) {
  const cum = new Float64Array(r.coords.length);
  for (let i = 1; i < cum.length; i++) {
    const [x0, y0] = r.coords[i - 1], [x1, y1] = r.coords[i];
    cum[i] = cum[i - 1] + Math.hypot((x1 - x0) * Math.cos(y0 * RAD) * 111320, (y1 - y0) * 110600);
  }
  const steps = r.steps.map(s => ({ ...s, at: cum[s.start] }));
  let left = 0;
  for (let i = steps.length - 1; i >= 0; i--) { steps[i].after = left; left += steps[i].duration; }
  return { ...r, cum, steps, length: cum[cum.length - 1] };
}
function locate(s) {
  const { cum, coords } = route;
  let lo = 0, hi = cum.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (cum[m] <= s) lo = m; else hi = m; }
  const a = coords[lo], b = coords[hi], t = cum[hi] > cum[lo] ? (s - cum[lo]) / (cum[hi] - cum[lo]) : 0;
  return { point: [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t], index: lo };
}
function headingAt(s) {
  const a = locate(Math.max(0, s - 4)).point, b = locate(Math.min(route.length, s + 18)).point;
  return Math.atan2((b[0] - a[0]) * Math.cos(a[1] * RAD), b[1] - a[1]) / RAD;
}
function snapToRoute(lon, lat) {
  const { coords, cum } = route, kx = Math.cos(lat * RAD) * 111320, ky = 110600;
  let best = { d: Infinity, s: 0 };
  const scan = (a, b) => {
    for (let i = a; i < b; i++) {
      const [x0, y0] = coords[i], [x1, y1] = coords[i + 1];
      const ax = (x1 - x0) * kx, ay = (y1 - y0) * ky, px = (lon - x0) * kx, py = (lat - y0) * ky, len = ax * ax + ay * ay;
      const t = len ? Math.max(0, Math.min(1, (px * ax + py * ay) / len)) : 0;
      const d = Math.hypot(px - ax * t, py - ay * t);
      if (d < best.d) best = { d, s: cum[i] + t * (cum[i + 1] - cum[i]) };
    }
  };
  const start = Math.max(0, locate(nav ? nav.s : 0).index - 40);
  scan(start, Math.min(coords.length - 1, start + 800));
  if (best.d > 60) scan(0, coords.length - 1);
  return best;
}
function follow(fix) {
  const hit = snapToRoute(fix.lon, fix.lat), now = performance.now();
  const tolerance = Math.max(45, Math.min(fix.acc || 0, 150));
  if (fix.speed >= 0) nav.v = fix.speed;
  if (hit.d > tolerance) {
    nav.off++;
    if (nav.off >= 3 && !nav.rerouting && now - nav.rerouted > 8000) {
      nav.rerouting = true; nav.rerouted = now;
      $("bannerIcon").replaceChildren(svg(TURN.uturn));
      $("bannerDistance").textContent = "Recalculating…"; $("bannerText").textContent = "You left the route"; $("bannerAr").textContent = "جاري إعادة حساب المسار";
      guide.recalculating();
      reroute(fix.lat, fix.lon);
    }
    return;
  }
  nav.off = 0; nav.seen = now;
  nav.target = Math.max(nav.target, hit.s);
  const end = route.coords[route.coords.length - 1];
  if (route.length - hit.s < 25 || metresBetween(fix.lat, fix.lon, end[1], end[0]) < 30) { nav.arrive = true; nav.target = route.length; }
}
function restartOnRoute() {
  Object.assign(nav, { s: 0, target: 0, step: -1, off: 0, rerouting: false, arrive: false });
  guide.start(route.steps, true);
  if (me) follow(me);
}

async function startNav() {
  if (!route) return;
  const live = from?.kind === "me";
  if (!live) toast("Practice drive. To be guided for real, set From to My location.");
  if (popup) popup.remove();
  document.body.classList.add("navigating");
  sheetHeight();
  const el = document.createElement("div"); el.className = "car";
  const s = svg("M28 5L47 49 28 39 9 49z", 56);
  s.firstChild.setAttribute("fill", C.cyan); s.firstChild.setAttribute("stroke", "#05262C"); s.firstChild.setAttribute("stroke-width", "3");
  el.append(s);
  const marker = new maplibregl.Marker({ element: el, rotationAlignment: "map", pitchAlignment: "map" }).setLngLat(route.coords[0]).addTo(map);
  nav = { marker, s: 0, v: 0, step: -1, pace: 0, follow: true, heading: headingAt(0), last: performance.now(), drawn: 0, told: 0, raf: 0,
          zoom: 16.4, entering: performance.now() + 1300, live, target: 0, seen: performance.now(), off: 0, rerouting: false, rerouted: 0, arrive: false };
  $("banner").hidden = false; $("banner").classList.remove("arrived"); $("drive").hidden = false;
  $("pace").hidden = live; $("pace").textContent = `×${PACES[nav.pace]}`;
  if (live && me) onPosition({ coords: { latitude: me.lat, longitude: me.lon, accuracy: me.acc, speed: me.speed }, timestamp: Date.now() });
  map.easeTo({ center: route.coords[0], zoom: 16.4, pitch: 55, bearing: nav.heading, padding: { top: innerHeight * .4, bottom: 90, left: 0, right: 0 }, duration: 1200 });
  Plugins.KeepAwake?.keepAwake().catch(() => {});
  guide.start(route.steps, false);
  nav.raf = requestAnimationFrame(tick);
}

function tick(now) {
  if (!nav) return;
  const dt = Math.min(.3, (now - nav.last) / 1000); nav.last = now;
  const pace = PACES[nav.pace], steps = route.steps;
  let k = Math.max(0, nav.step);
  while (k + 1 < steps.length - 1 && steps[k + 1].at <= nav.s) k++;
  const next = steps[Math.min(k + 1, steps.length - 1)], toNext = Math.max(0, next.at - nav.s);
  if (nav.live) {
    // Between fixes keep rolling at the last known speed (2 s at most), so the arrow doesn't trail the car.
    // The extra 0.4 s cancels the delay of the smoothing itself. Never roll backwards.
    const ahead = nav.arrive || nav.rerouting || nav.off ? 0 : nav.v * Math.min(2, (now - nav.seen) / 1000 + .4);
    const goal = Math.min(route.length, nav.target + Math.max(0, ahead));
    if (goal > nav.s) nav.s = goal - nav.s < .5 ? goal : nav.s + (goal - nav.s) * Math.min(1, dt * 2.5);
  } else {
    const cruise = steps[k].duration ? steps[k].distance / steps[k].duration : 10;
    const target = Math.min(Math.max(cruise, 4), next.icon === "straight" ? Infinity : 5 + toNext * .14);
    nav.v += (target - nav.v) * Math.min(1, dt * pace * .9);
    if (now > nav.entering) nav.s = Math.min(route.length, nav.s + nav.v * pace * dt);
  }
  const here = locate(nav.s), want = headingAt(nav.s);
  nav.heading += (((want - nav.heading + 540) % 360) - 180) * Math.min(1, dt * 4);
  nav.marker.setLngLat(here.point).setRotation(nav.heading);
  if (nav.follow && now > nav.entering) {
    const zoom = pace >= 60 ? 13 : pace >= 20 ? 14.5 : nav.v > 24 ? 15.3 : 16.4;
    nav.zoom += (zoom - nav.zoom) * Math.min(1, dt * 1.2);
    map.jumpTo({ center: here.point, bearing: nav.heading, zoom: nav.zoom, pitch: 55, padding: { top: innerHeight * .4, bottom: 90, left: 0, right: 0 } });
  }
  const fraction = steps[k].distance ? Math.min(1, toNext / steps[k].distance) : 0;
  const metresLeft = route.length - nav.s, secondsLeft = steps[k].after + steps[k].duration * fraction;
  if (now - nav.told > 250) {
    nav.told = now;
    if (!nav.rerouting) $("bannerDistance").textContent = km(toNext);
    $("speedValue").textContent = Math.round(Math.max(0, nav.v) * 3.6);
    $("driveEta").textContent = clock(secondsLeft); $("driveTime").textContent = mins(secondsLeft); $("driveDistance").textContent = km(metresLeft);
  }
  if (now - nav.drawn > 400) { nav.drawn = now; map.getSource("done").setData(line([...route.coords.slice(0, here.index + 1), here.point])); }
  // Speak at real-world pace; a fast practice drive would only talk over itself.
  if (!nav.rerouting && (nav.live || pace <= 5) && now > nav.entering) guide.update(k, toNext, nav.live ? nav.v : nav.v * pace);
  if (k !== nav.step && !nav.rerouting) {
    nav.step = k;
    $("bannerIcon").replaceChildren(svg(TURN[next.icon] || TURN.straight));
    $("bannerText").textContent = next.text;
    $("bannerAr").textContent = next.name_ar && !next.text.includes(next.name_ar) ? next.name_ar : "";
    [...$("steps").children].forEach((li, i) => li.classList.toggle("current", i === k + 1));
  }
  if (nav.live ? nav.arrive && nav.s >= route.length - 1 : nav.s >= route.length - .5) return stopNav(true);
  nav.raf = requestAnimationFrame(tick);
}

function stopNav(arrived) {
  if (!nav) return;
  cancelAnimationFrame(nav.raf);
  nav.marker.remove(); nav = null;
  Plugins.KeepAwake?.allowSleep().catch(() => {});
  document.body.classList.remove("navigating");
  $("drive").hidden = true;
  map.getSource("done").setData(EMPTY);
  if (me) onPosition({ coords: { latitude: me.lat, longitude: me.lon, accuracy: me.acc, speed: me.speed }, timestamp: Date.now() });
  if (arrived) guide.arrived(); else Plugins.TextToSpeech?.stop().catch(() => {});
  if (arrived) {
    $("banner").classList.add("arrived");
    $("bannerIcon").replaceChildren(svg(TURN.arrive));
    $("bannerDistance").textContent = "You've arrived"; $("bannerText").textContent = ""; $("bannerAr").textContent = "لقد وصلت";
    setTimeout(() => { if (!nav) $("banner").hidden = true; }, 6000);
  } else $("banner").hidden = true;
  [...$("steps").children].forEach(li => li.classList.remove("current"));
  sheetHeight();
  map.easeTo({ pitch: 0, bearing: 0, padding: pad(), duration: 900 });
}

/* ---------------------------------------------------------------- POI chips */
function addPoiImage(id, color) {
  const size = 64, c = document.createElement("canvas"); c.width = c.height = size;
  const g = c.getContext("2d");
  g.beginPath(); g.arc(32, 32, 26, 0, Math.PI * 2); g.fillStyle = "#12161B"; g.fill();
  g.lineWidth = 4; g.strokeStyle = color; g.stroke();
  g.translate(14, 14); g.scale(1.5, 1.5); g.lineWidth = 2; g.lineCap = g.lineJoin = "round"; g.stroke(new Path2D(GLYPH[id]));
  map.addImage("poi-" + id, g.getImageData(0, 0, size, size), { pixelRatio: 2 });
}
function buildChips() {
  for (const [id, [en, ar, color]] of Object.entries(POI_KINDS)) {
    const b = document.createElement("button");
    b.className = "chip glass"; b.dataset.kind = id; b.style.setProperty("--kind", color); b.setAttribute("aria-pressed", "false");
    const a = document.createElement("span"); a.className = "ar"; a.lang = "ar"; a.textContent = ar;
    b.append(svg(GLYPH[id]), document.createTextNode(en), a);
    b.onclick = () => { chip = chip === id ? "" : id; sendPois(); };
    $("chips").append(b);
    addPoiImage(id, color);
  }
}
function sendPois() {
  for (const b of document.querySelectorAll(".chip")) b.setAttribute("aria-pressed", String(b.dataset.kind === chip));
  const bounds = map.getBounds();
  const places = chip ? gazetteer.pois(chip, bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()) : [];
  map.getSource("pois").setData({ type: "FeatureCollection", features: places.map((p, i) => ({
    type: "Feature", id: i, properties: { kind: p.kind, title: p.title, i }, geometry: { type: "Point", coordinates: [p.lon, p.lat] } })) });
  sendPois.last = places;
}

/* ---------------------------------------------------------------- offline maps screen */
function fillOffline() {
  $("offlineToggle").checked = store.offline;
  store.sizeBytes().then(b => { $("storage").textContent = `${(b / 1e6).toFixed(1)} MB used on this phone`; });
  const list = $("regions");
  list.replaceChildren();
  if (!store.regions.length) {
    const p = document.createElement("p"); p.className = "muted"; p.textContent = "None yet. Areas you look at are saved automatically. Download a city to have all of it offline."; list.append(p);
  }
  for (const r of store.regions) {
    const card = document.createElement("div"); card.className = "card region";
    const info = document.createElement("div"); info.className = "info";
    const name = document.createElement("b"); name.textContent = r.en;
    const sub = document.createElement("div"); sub.className = "muted";
    sub.textContent = `${(r.bytes / 1e6).toFixed(1)} MB · zoom ${r.zmin}–${r.zmax} · `;
    const badge = document.createElement("span"); badge.className = `badge ${r.complete ? "offline" : "partial"}`; badge.textContent = r.complete ? "Ready" : "Incomplete";
    sub.append(badge); info.append(name, sub);
    const show = document.createElement("button"); show.className = "icon"; show.setAttribute("aria-label", `Show ${r.en}`); show.append(svg("M11 4a7 7 0 100 14 7 7 0 000-14zM16 16l4.5 4.5"));
    show.onclick = () => { setSheet("none"); map.fitBounds([[r.bbox[0], r.bbox[1]], [r.bbox[2], r.bbox[3]]], { padding: 30, duration: 1000 }); };
    const del = document.createElement("button"); del.className = "icon"; del.setAttribute("aria-label", `Delete ${r.en}`); del.append(svg("M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13"));
    del.onclick = async () => {
      if (!confirm(`Delete the ${r.en} map? This frees about ${(r.bytes / 1e6).toFixed(1)} MB.`)) return;
      await store.deleteRegion(r.key); fillOffline(); updateStatus(); matchDepth();
    };
    card.append(info, show, del);
    list.append(card);
  }
  updateEstimate();
}
function selectedRegion() { return REGIONS.find(r => r.key === $("regionSelect").value); }
function updateEstimate() {
  const r = selectedRegion(), ksa = r.key === "ksa";
  $("radius").disabled = $("zoom").disabled = ksa;
  const radius = +$("radius").value, zmax = ksa ? 8 : +$("zoom").value, zmin = ksa ? 0 : 6;
  $("radiusText").textContent = ksa ? "whole country" : `${radius} km around the centre`;
  $("zoomText").textContent = ksa ? "overview" : { 10: "main roads", 11: "roads", 12: "streets", 13: "most streets", 14: "every street" }[zmax];
  const n = countTiles(regionBox(r, radius), zmin, zmax);
  $("estimate").textContent = n > MAX_TILES ? `${n.toLocaleString()} map pieces: over the ${MAX_TILES.toLocaleString()} limit. Make the area smaller or the detail lower.`
    : `${n.toLocaleString()} map pieces, about ${Math.max(1, Math.round(n * 0.011))} MB.`;
  $("download").disabled = n > MAX_TILES && !download;
}
async function toggleDownload() {
  if (download) { download.abort(); return; }
  const r = selectedRegion(), ksa = r.key === "ksa", radius = +$("radius").value;
  if (isOffline()) return toast("Connect to the internet to download maps.");
  download = new AbortController();
  $("download").textContent = "Stop"; $("progress").hidden = false; $("progress").value = 0;
  const result = await store.downloadRegion({ key: r.key, en: r.en, ar: r.ar, bbox: regionBox(r, radius), zmin: ksa ? 0 : 6, zmax: ksa ? 8 : +$("zoom").value },
    (done, total, bytes) => { $("progress").value = done / total; $("estimate").textContent = `${done.toLocaleString()} of ${total.toLocaleString()} · ${(bytes / 1e6).toFixed(1)} MB`; },
    download.signal);
  download = null;
  $("download").textContent = "Download"; $("progress").hidden = true;
  toast(result.message);
  fillOffline(); updateStatus();
}

/* ---------------------------------------------------------------- map gestures */
function pinPopup(lngLat) {
  if (nav) return;
  const { lat, lng } = lngLat, card = document.createElement("div"); card.className = "pop";
  const p = document.createElement("p"); p.className = "muted"; p.textContent = gazetteer.nearestLabel(lat, lng);
  const row = document.createElement("div"); row.className = "buttons";
  const pick = which => () => {
    popup.remove();
    const place = makePlace({ kind: "pin", en: gazetteer.nearestLabel(lat, lng), ar: "", lat, lon: lng });
    if (which === "from") from = place; else to = place;
    endpointsChanged();
  };
  const a = document.createElement("button"); a.className = "btn"; a.textContent = "From here"; a.onclick = pick("from");
  const b = document.createElement("button"); b.className = "btn primary"; b.textContent = "To here"; b.onclick = pick("to");
  const s = document.createElement("button"); s.className = "btn"; s.textContent = "Save";
  s.onclick = () => { popup.remove(); savePlace(lat, lng, ""); };
  row.append(a, b, s); card.append(p, row);
  if (popup) popup.remove();
  popup = new maplibregl.Popup({ closeButton: false, offset: 6, maxWidth: "280px" }).setLngLat(lngLat).setDOMContent(card).addTo(map);
}
function wireMap() {
  let press = 0, start = null;
  map.on("touchstart", e => {
    if (e.originalEvent.touches.length !== 1) { clearTimeout(press); return; }
    start = e.point; clearTimeout(press);
    press = setTimeout(() => pinPopup(e.lngLat), 550);
  });
  map.on("touchmove", e => { if (start && Math.hypot(e.point.x - start.x, e.point.y - start.y) > 10) clearTimeout(press); });
  map.on("touchend", () => clearTimeout(press));
  map.on("movestart", e => { if (e.originalEvent) clearTimeout(press); });
  map.on("contextmenu", e => pinPopup(e.lngLat));
  map.on("click", "poi", e => {
    const i = e.features[0].properties.i, p = sendPois.last?.[i];
    if (p) showPlace(p, false);
  });
  map.on("click", "saved", e => { const p = refreshSaved.places?.[e.features[0].properties.i]; if (p) showPlace(p, false); });
  map.on("rotate", () => { $("compass").firstElementChild.style.transform = `rotate(${-map.getBearing()}deg)`; });
  map.on("dragstart", () => { if (nav) nav.follow = false; });
  map.on("moveend", () => {
    matchDepth();
    if (chip && !nav) sendPois();
    if (!nav) { const c = map.getCenter(); localStorage.setItem("view", JSON.stringify([c.lat, c.lng, map.getZoom()])); }
  });
}

function wireUi() {
  $("searchBtn").onclick = () => openPicker("search");
  $("fromBtn").onclick = () => openPicker("from");
  $("toBtn").onclick = () => openPicker("to");
  $("pickerBack").onclick = closePicker;
  $("q").oninput = () => { $("qClear").hidden = !$("q").value; clearTimeout(pickerTimer); pickerTimer = setTimeout(runSearch, 160); };
  $("q").onkeydown = e => { if (e.key === "Enter") { clearTimeout(pickerTimer); runSearch(); if (pickerResults[0]) choose(pickerResults[0]); } };
  $("qClear").onclick = () => { $("q").value = ""; $("qClear").hidden = true; runSearch(); $("q").focus(); };
  $("placeClose").onclick = () => { setPin("place", null); setSheet("none"); };
  $("routeClose").onclick = () => { from = to = null; request++; clearRoute(); setPin("from", null); setPin("to", null); setSheet("none"); };
  $("swap").onclick = () => { [from, to] = [to, from]; endpointsChanged(); };
  $("go").onclick = startNav;
  $("endNav").onclick = () => stopNav(false);
  $("voiceBtn").onclick = () => setVoiceMode({ en: "ar", ar: "off", off: "en" }[guide.mode]);
  $("pace").onclick = () => { nav.pace = (nav.pace + 1) % PACES.length; $("pace").textContent = `×${PACES[nav.pace]}`; };
  $("grip").onclick = () => {
    const s = $("sheet"), grow = !s.classList.contains("full");
    s.classList.toggle("full", grow); s.classList.toggle("small", !grow && s.dataset.view === "route");
    requestAnimationFrame(sheetHeight);
  };
  let swipe = null;  // drag the handle up or down
  $("grip").addEventListener("touchstart", e => { swipe = e.touches[0].clientY; }, { passive: true });
  $("grip").addEventListener("touchend", e => {
    if (swipe === null) return;
    const dy = e.changedTouches[0].clientY - swipe; swipe = null;
    if (Math.abs(dy) < 25) return;
    const s = $("sheet");
    s.classList.toggle("full", dy < 0); s.classList.toggle("small", dy > 0 && s.dataset.view === "route");
    requestAnimationFrame(sheetHeight);
    e.preventDefault();
  });
  $("menuBtn").onclick = () => { setSheet("offline"); fillOffline(); };
  $("savedBtn").onclick = () => { fillSaved(); setSheet("saved"); };
  $("savedClose").onclick = () => setSheet(route ? "route" : "none");
  $("saveMe").onclick = () => { if (me) savePlace(me.lat, me.lon, "My home"); else flyToMe(); };
  $("offlineClose").onclick = () => setSheet(route ? "route" : "none");
  $("offlineToggle").onchange = e => { store.setOffline(e.target.checked); applyMode(); if (route && !nav) endpointsChanged(false); };  // same trip, worked out the new way
  $("clearCache").onclick = async () => { await store.clearBrowsingCache(); fillOffline(); toast("Browsing cache cleared. Downloaded areas stay."); };
  $("regionSelect").replaceChildren(...REGIONS.map(r => { const o = document.createElement("option"); o.value = r.key; o.textContent = `${r.en} · ${r.ar}`; return o; }));
  $("regionSelect").onchange = () => { $("radius").value = selectedRegion().radius || 30; updateEstimate(); };
  $("radius").value = REGIONS[0].radius;
  $("radius").oninput = $("zoom").oninput = updateEstimate;
  $("download").onclick = toggleDownload;
  $("locate").onclick = flyToMe;
  $("layers").onclick = () => setSatellite(!$("layers").classList.contains("on"));
  $("compass").onclick = () => { if (nav) nav.follow = false; map.easeTo({ bearing: 0, pitch: 0 }); };
  new ResizeObserver(sheetHeight).observe($("sheet"));
  Plugins.App?.addListener("backButton", () => {
    if (!$("picker").hidden) return closePicker();
    if (popup && popup.isOpen()) return popup.remove();
    if (nav) return stopNav(false);
    const view = $("sheet").dataset.view;
    if (view !== "none") return $({ offline: "offlineClose", saved: "savedClose", route: "routeClose" }[view] || "placeClose").click();
    Plugins.App.minimizeApp();
  });
}

/* ---------------------------------------------------------------- start */
async function main() {
  const saved = JSON.parse(localStorage.getItem("view") || "null");
  maplibregl.setRTLTextPlugin("vendor/mapbox-gl-rtl-text.js", true);
  map = new maplibregl.Map({ container: "map", style: style(), center: saved ? [saved[1], saved[0]] : [RIYADH[1], RIYADH[0]], zoom: saved ? saved[2] : 11,
    minZoom: 3, maxZoom: 19, maxPitch: 65, maxBounds: [[22, 8], [68, 40]], attributionControl: false, fadeDuration: 150, pitchWithRotate: true });
  map.addControl(new maplibregl.AttributionControl({ compact: true }), "bottom-right");
  map.on("error", e => { if (e.error && e.error.status !== 404) console.warn(String(e.error.message || e.error)); });
  const [g] = await Promise.all([Gazetteer.load("data/places.bin"), new Promise(res => map.once("load", res))]);
  gazetteer = g;
  await useEsriKey("esri.key");
  buildChips(); addStar(); wireMap(); wireUi(); refreshSaved();
  applyMode(); watchNetwork(); startLocation(); checkArabicVoice();
  $("loading").hidden = true;
  setTimeout(loadGraph, 1500);  // ready before the first offline route
}
main().catch(e => {
  console.error(e);
  $("loading").querySelector("p").textContent = `Dalil couldn't start: ${e.message}`;
});

window.dalil = { get map() { return map; }, get gazetteer() { return gazetteer; }, get route() { return route; }, get nav() { return nav; },
  get me() { return me; }, saved, guide, onPosition, startNav, stopNav, endpointsChanged, set from(p) { from = p; }, set to(p) { to = p; }, findRoute, store };
