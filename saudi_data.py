"""Offline Saudi gazetteer: cities, landmarks, highways, POIs, and bilingual search.

Two sources are merged:
  * the curated lists below, for well-known places under the names drivers use;
  * data/gazetteer.sqlite, extracted from OpenStreetMap by tools/build_data.py.
"""
from __future__ import annotations

import difflib
import json
import math
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path

RIYADH = (24.7136, 46.6753)
SAUDI_BOUNDS = (34.4, 16.2, 55.8, 32.3)  # west, south, east, north

# --------------------------------------------------------------------------- POI chips
POI_KINDS = {
    "mosque": ("Mosques", "مساجد", "#00A86B"),
    "fuel": ("Fuel / SASCO", "محطات وقود", "#FFB020"),
    "cafe": ("Cafés", "مقاهي", "#D79A6B"),
    "rest": ("Rest areas", "استراحات", "#8AA4FF"),
    "hospital": ("Hospitals", "مستشفيات", "#FF5C6C"),
}
KIND_LABELS = {
    "city": ("City", "مدينة"), "town": ("Town", "محافظة"), "district": ("District", "حي"),
    "village": ("Village", "قرية"), "road": ("Road", "طريق"), "landmark": ("Landmark", "معلم"),
    "mosque": ("Mosque", "مسجد"), "fuel": ("Fuel station", "محطة وقود"), "cafe": ("Café", "مقهى"),
    "rest": ("Rest area", "استراحة"), "hospital": ("Hospital", "مستشفى"),
    "street": ("Street", "شارع"), "poi": ("Place", "مكان"), "region": ("Region", "منطقة"),
    "pin": ("Dropped pin", "موقع محدد"), "me": ("Where you are now", "موقعك الحالي"),
    "saved": ("Saved place", "مكان محفوظ"),
}


# --------------------------------------------------------------------------- offline regions
@dataclass(frozen=True)
class Region:
    key: str
    en: str
    ar: str
    lat: float
    lon: float
    radius_km: float
    zoom: tuple[int, int] = (6, 14)
    bounds: tuple[float, float, float, float] | None = None

    def bbox(self, radius_km: float | None = None) -> tuple[float, float, float, float]:
        if self.bounds:
            return self.bounds
        r = radius_km or self.radius_km
        d_lat = r / 110.6
        d_lon = r / (111.3 * math.cos(math.radians(self.lat)))
        return self.lon - d_lon, self.lat - d_lat, self.lon + d_lon, self.lat + d_lat


REGIONS = [
    Region("ksa", "Saudi Arabia overview", "المملكة العربية السعودية", 24.0, 45.0, 0, (0, 8), SAUDI_BOUNDS),
    Region("riyadh", "Riyadh", "الرياض", 24.7136, 46.6753, 32),
    Region("jeddah", "Jeddah", "جدة", 21.5433, 39.1728, 30),
    Region("makkah", "Makkah", "مكة المكرمة", 21.4225, 39.8262, 20),
    Region("madinah", "Madinah", "المدينة المنورة", 24.4672, 39.6112, 20),
    Region("dammam", "Dammam / Khobar", "الدمام / الخبر", 26.3600, 50.1200, 26),
    Region("neom", "NEOM", "نيوم", 28.0000, 35.2000, 40),
    Region("tabuk", "Tabuk", "تبوك", 28.3835, 36.5662, 20),
    Region("abha", "Abha / Khamis Mushait", "أبها / خميس مشيط", 18.2600, 42.6000, 24),
    Region("taif", "Taif", "الطائف", 21.2703, 40.4158, 18),
    Region("buraydah", "Buraydah / Unaizah", "بريدة / عنيزة", 26.2200, 43.9800, 26),
    Region("hail", "Hail", "حائل", 27.5219, 41.6907, 18),
    Region("ahsa", "Al-Ahsa", "الأحساء", 25.3800, 49.5900, 20),
    Region("jubail", "Jubail", "الجبيل", 27.0100, 49.6000, 20),
    Region("yanbu", "Yanbu", "ينبع", 24.0300, 38.1500, 22),
    Region("jazan", "Jazan", "جازان", 16.8892, 42.5700, 18),
    Region("najran", "Najran", "نجران", 17.5400, 44.2200, 20),
    Region("alula", "AlUla", "العلا", 26.6200, 37.9200, 20),
]

# --------------------------------------------------------------------------- curated places
# (kind, English, Arabic, lat, lon, city English, city Arabic, extra search words)
CURATED = [
    ("city", "Riyadh", "الرياض", 24.7136, 46.6753, "", "", "capital"),
    ("city", "Jeddah", "جدة", 21.5433, 39.1728, "", "", "jiddah"),
    ("city", "Makkah", "مكة المكرمة", 21.4225, 39.8262, "", "", "mecca"),
    ("city", "Madinah", "المدينة المنورة", 24.4672, 39.6112, "", "", "medina"),
    ("city", "Dammam", "الدمام", 26.4344, 50.1033, "", "", ""),
    ("city", "Al Khobar", "الخبر", 26.2794, 50.2083, "", "", "khubar"),
    ("city", "Dhahran", "الظهران", 26.2886, 50.1140, "", "", ""),
    ("city", "Tabuk", "تبوك", 28.3835, 36.5662, "", "", ""),
    ("city", "Abha", "أبها", 18.2164, 42.5053, "", "", ""),
    ("city", "Khamis Mushait", "خميس مشيط", 18.3000, 42.7333, "", "", ""),
    ("city", "Taif", "الطائف", 21.2703, 40.4158, "", "", ""),
    ("city", "Buraydah", "بريدة", 26.3260, 43.9750, "", "", "buraidah qassim"),
    ("city", "Hail", "حائل", 27.5219, 41.6907, "", "", "ha'il"),
    ("city", "Najran", "نجران", 17.5440, 44.2247, "", "", ""),
    ("city", "Jazan", "جازان", 16.8892, 42.5511, "", "", "jizan gizan"),
    ("city", "Yanbu", "ينبع", 24.0895, 38.0618, "", "", ""),
    ("city", "Hofuf", "الهفوف", 25.3646, 49.5653, "", "", "ahsa hasa الأحساء"),
    ("city", "Jubail", "الجبيل", 27.0046, 49.6460, "", "", ""),
    ("city", "AlUla", "العلا", 26.6085, 37.9232, "", "", "ula"),
    ("city", "Arar", "عرعر", 30.9753, 41.0381, "", "", ""),
    ("city", "Sakaka", "سكاكا", 29.9697, 40.2064, "", "", "jouf"),
    ("city", "Al Bahah", "الباحة", 20.0129, 41.4677, "", "", "baha"),
    ("landmark", "NEOM Bay Airport", "مطار خليج نيوم", 27.9238, 35.2935, "NEOM", "نيوم", "num"),

    ("landmark", "Kingdom Centre", "برج المملكة", 24.7114, 46.6744, "Riyadh", "الرياض", "kingdom tower center mall"),
    ("landmark", "Al Faisaliah Tower", "برج الفيصلية", 24.6904, 46.6852, "Riyadh", "الرياض", "faisaliyah mall"),
    ("landmark", "KAFD", "مركز الملك عبدالله المالي", 24.7640, 46.6405, "Riyadh", "الرياض", "king abdullah financial district"),
    ("landmark", "Masmak Fortress", "قصر المصمك", 24.6312, 46.7134, "Riyadh", "الرياض", "masmak fort museum"),
    ("landmark", "National Museum", "المتحف الوطني السعودي", 24.6474, 46.7108, "Riyadh", "الرياض", "saudi murabba"),
    ("landmark", "Boulevard City", "بوليفارد سيتي", 24.7674, 46.6037, "Riyadh", "الرياض", "riyadh season blvd"),
    ("landmark", "At-Turaif, Diriyah", "حي الطريف بالدرعية", 24.7341, 46.5725, "Diriyah", "الدرعية", "turaif unesco diriyah bujairi"),
    ("landmark", "King Khalid International Airport", "مطار الملك خالد الدولي", 24.9578, 46.6989, "Riyadh", "الرياض", "ruh riyadh airport"),
    ("landmark", "King Saud University", "جامعة الملك سعود", 24.7224, 46.6190, "Riyadh", "الرياض", "ksu"),

    ("landmark", "Jeddah Corniche", "كورنيش جدة", 21.6010, 39.1060, "Jeddah", "جدة", "waterfront sea"),
    ("landmark", "King Fahd's Fountain", "نافورة الملك فهد", 21.5156, 39.1450, "Jeddah", "جدة", "jeddah fountain"),
    ("landmark", "Al-Balad, Historic Jeddah", "جدة التاريخية (البلد)", 21.4860, 39.1877, "Jeddah", "جدة", "balad unesco"),
    ("landmark", "King Abdulaziz International Airport", "مطار الملك عبدالعزيز الدولي", 21.6673, 39.1712, "Jeddah", "جدة", "jed jeddah airport"),

    ("landmark", "Al-Masjid al-Haram", "المسجد الحرام", 21.4225, 39.8262, "Makkah", "مكة المكرمة", "grand mosque kaaba haram الكعبة الحرم المكي"),
    ("landmark", "Abraj Al-Bait", "أبراج البيت", 21.4189, 39.8262, "Makkah", "مكة المكرمة", "clock tower ساعة"),
    ("landmark", "Mount Arafat", "جبل عرفات", 21.3549, 39.9841, "Makkah", "مكة المكرمة", "arafah jabal rahmah"),
    ("landmark", "Mina", "منى", 21.4133, 39.8933, "Makkah", "مكة المكرمة", "hajj tents"),
    ("landmark", "Cave of Hira", "غار حراء", 21.4575, 39.8592, "Makkah", "مكة المكرمة", "jabal nour جبل النور"),

    ("landmark", "Al-Masjid an-Nabawi", "المسجد النبوي", 24.4672, 39.6112, "Madinah", "المدينة المنورة", "prophet mosque haram الحرم النبوي"),
    ("landmark", "Quba Mosque", "مسجد قباء", 24.4393, 39.6173, "Madinah", "المدينة المنورة", "masjid"),
    ("landmark", "Mount Uhud", "جبل أحد", 24.5103, 39.6147, "Madinah", "المدينة المنورة", "jabal"),
    ("landmark", "Masjid al-Qiblatayn", "مسجد القبلتين", 24.4841, 39.5789, "Madinah", "المدينة المنورة", "mosque qiblatain"),

    ("landmark", "Ithra", "إثراء", 26.3354, 50.1206, "Dhahran", "الظهران", "king abdulaziz center for world culture"),
    ("landmark", "King Fahd Causeway", "جسر الملك فهد", 26.1830, 50.3230, "Al Khobar", "الخبر", "bahrain bridge"),
    ("landmark", "King Fahd International Airport", "مطار الملك فهد الدولي", 26.4712, 49.7979, "Dammam", "الدمام", "dmm dammam airport"),
    ("landmark", "KFUPM", "جامعة الملك فهد للبترول والمعادن", 26.3057, 50.1511, "Dhahran", "الظهران", "king fahd university petroleum"),

    ("landmark", "Hegra (Mada'in Salih)", "الحجر (مدائن صالح)", 26.7917, 37.9530, "AlUla", "العلا", "unesco nabataean"),
    ("landmark", "Elephant Rock", "جبل الفيل", 26.6893, 37.9816, "AlUla", "العلا", "jabal alfil"),
    ("landmark", "Maraya", "مرايا", 26.7437, 37.8649, "AlUla", "العلا", "mirror hall concert"),
    ("landmark", "Jabal Sawda", "جبل السودة", 18.2656, 42.3676, "Abha", "أبها", "soudah peaks sooda"),
    ("landmark", "Rijal Almaa", "رجال ألمع", 18.2120, 42.2730, "Abha", "أبها", "heritage village"),
    ("landmark", "Jabal Al-Qarah", "جبل القارة", 25.4095, 49.6879, "Hofuf", "الهفوف", "ahsa caves"),

    ("road", "King Fahd Road", "طريق الملك فهد", 24.6848, 46.6857, "Riyadh", "الرياض", "fahad"),
    ("road", "Route 40", "طريق 40", 24.9052, 46.9172, "Riyadh", "الرياض", "highway dammam makkah road الدمام مكة السريع"),
    ("road", "Makkah-Madinah Highway", "طريق الهجرة", 23.7686, 39.7050, "", "", "hijrah hijra road route 15 مكة المدينة"),
    ("road", "Al Haramain Highway", "طريق الحرمين", 21.5441, 39.2374, "Jeddah", "جدة", "harameen expressway road السريع"),
]
CURATED_SCORE = {"city": 170, "landmark": 130, "road": 110}

# --------------------------------------------------------------------------- text normalisation
_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و",
                          "ئ": "ي", "ـ": None,
                          **{chr(0x0660 + i): str(i) for i in range(10)}})
_ARTICLES = {"al", "an", "as", "ash", "ar", "at", "ad", "adh", "az", "el", "the"}
_SYNONYMS = {"mecca": "makkah", "makka": "makkah", "medina": "madinah", "madina": "madinah",
             "jiddah": "jeddah", "jedda": "jeddah", "riyad": "riyadh", "rd": "road", "st": "street",
             "hwy": "highway", "center": "centre", "masjid": "mosque", "intl": "international",
             "abdul": "abd", "khubar": "khobar"}
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def normalize(text: str) -> str:
    """Fold case, accents, Arabic letter variants, articles and common spellings."""
    text = unicodedata.normalize("NFKD", text.lower().replace("'", "").replace("’", ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).translate(_AR_FOLD)
    tokens = _TOKEN.findall(text)
    out = []
    for t in tokens:
        if t in _ARTICLES:
            continue
        if t.startswith("ال") and len(t) > 4:
            t = t[2:]
        out.append(_SYNONYMS.get(t, t))
    return " ".join(out or tokens)


_COORDS = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*°?\s*[NnشS]?\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*°?\s*[EeقW]?\s*$")


def parse_coordinates(text: str) -> tuple[float, float] | None:
    """Accept '24.7136, 46.6753' (lat, lon) when it falls inside the Saudi bounds."""
    m = _COORDS.match(text.replace("،", ","))
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    w, s, e, n = SAUDI_BOUNDS
    return (lat, lon) if s <= lat <= n and w <= lon <= e else None


# --------------------------------------------------------------------------- places
@dataclass
class Place:
    kind: str
    en: str
    ar: str
    lat: float
    lon: float
    city_en: str = ""
    city_ar: str = ""
    score: int = 0
    detail: str = ""  # what it is, e.g. "Pharmacy" (falls back to the kind's label)
    area: str = ""    # neighbourhood it sits in

    @property
    def title(self) -> str:
        return self.en or self.ar or self.detail or KIND_LABELS.get(self.kind, ("Place", ""))[0]

    @property
    def subtitle(self) -> str:
        label = self.detail or KIND_LABELS.get(self.kind, ("Place", ""))[0]
        where = []
        for part in (self.area, self.city_en or self.city_ar):
            if part and part != self.title and part not in where:
                where.append(part)
        return f"{label} · {', '.join(where)}" if where else label

    def to_dict(self) -> dict:
        return {"kind": self.kind, "en": self.en, "ar": self.ar, "lat": self.lat, "lon": self.lon,
                "title": self.title, "subtitle": self.subtitle}


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 12742.0 * math.asin(min(1.0, math.sqrt(a)))


COLUMNS = "kind,en,ar,lat,lon,city_en,city_ar,score,detail,area"


class SavedPlaces:
    """Places the user named themselves ("My home", "Office"...), kept in a small JSON file."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.items: list[dict] = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            self.items = []

    def _write(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)  # never leaves a half-written file behind

    def add(self, name: str, lat: float, lon: float, where: str = "") -> None:
        self.items = [s for s in self.items if s["name"].lower() != name.lower()]  # same name: replace it
        self.items.append({"name": name, "lat": round(lat, 6), "lon": round(lon, 6), "where": where})
        self._write()

    def remove(self, name: str) -> None:
        self.items = [s for s in self.items if s["name"] != name]
        self._write()

    def rename(self, old: str, new: str) -> None:
        for s in self.items:
            if s["name"] == old:
                s["name"] = new
        self._write()

    @staticmethod
    def place(s: dict) -> Place:
        return Place("saved", s["name"], "", s["lat"], s["lon"], detail="Saved place", area=s.get("where", ""))

    def places(self) -> list[Place]:
        return [self.place(s) for s in sorted(self.items, key=lambda s: s["name"].lower())]

    def match(self, query: str) -> list[Place]:
        """Saved places whose name has a word starting with every word typed: "home" finds "My home"."""
        tokens = normalize(query).split() or query.lower().split()
        if not tokens:
            return []
        hits = []
        for s in self.items:
            words = normalize(s["name"]).split() + s["name"].lower().split()
            if all(any(w.startswith(t) for w in words) for t in tokens):
                hits.append(self.place(s))
        return hits


class Gazetteer:
    """Bilingual search and nearby-POI lookups. Entirely offline."""

    def __init__(self, path: Path):
        self.db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(places)")}
        if "detail" not in have:  # data built before streets and generic places were added
            global COLUMNS
            COLUMNS = "kind,en,ar,lat,lon,city_en,city_ar,score,'',''"
        self.curated = [
            (Place(k, en, ar, lat, lon, c_en, c_ar, CURATED_SCORE[k]),
             normalize(f"{en} {ar} {c_en} {c_ar} {extra}").split())
            for k, en, ar, lat, lon, c_en, c_ar, extra in CURATED]

    def search(self, query: str, near: tuple[float, float] = RIYADH, limit: int = 8) -> list[Place]:
        coords = parse_coordinates(query)
        if coords:
            return [Place("pin", f"{coords[0]:.5f}, {coords[1]:.5f}", "", *coords)]
        norm = normalize(query)
        if len(norm) < 2 and not norm.isdigit():
            return []
        found = self._match(norm, near)
        if not found:
            found = self._fuzzy(norm)
        results: list[Place] = []
        for _, place in found:
            label = normalize(place.title)
            duplicate = any(
                (normalize(p.title) == label or (p.ar and p.ar == place.ar))
                and (distance_km(p.lat, p.lon, place.lat, place.lon) < (25 if "city" in (p.kind, place.kind) else 2))
                for p in results)
            if not duplicate:
                results.append(place)
                if len(results) == limit:
                    break
        return results

    def _match(self, norm: str, near) -> list[tuple[float, Place]]:
        tokens = norm.split()
        hits = [p for p, words in self.curated
                if all(any(w.startswith(t) for w in words) for t in tokens)]
        fts = " ".join(f'"{t}"*' for t in tokens)
        # The best-known matches nationwide, plus the best ones near the map centre, so a small local
        # street is not crowded out by hundreds of same-named places elsewhere.
        d = 0.35
        rows = self.db.execute(
            f"SELECT {COLUMNS} FROM places WHERE id IN "
            "(SELECT rowid FROM places_fts WHERE places_fts MATCH ?) ORDER BY score DESC LIMIT 250",
            (fts,)).fetchall()
        rows += self.db.execute(
            f"SELECT {COLUMNS} FROM places WHERE id IN "
            "(SELECT rowid FROM places_fts WHERE places_fts MATCH ?) "
            "AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? ORDER BY score DESC LIMIT 250",
            (fts, near[0] - d, near[0] + d, near[1] - d, near[1] + d)).fetchall()
        hits += [Place(*r) for r in dict.fromkeys(rows)]
        return sorted(((self._rank(p, norm, near), p) for p in hits), key=lambda r: -r[0])

    @staticmethod
    def _rank(p: Place, norm: str, near) -> float:
        rank = float(p.score)
        labels = [normalize(p.en), normalize(p.ar)]
        short = p.kind == "city" and any(label.split(" ")[0] == norm for label in labels)  # مكة for مكة المكرمة
        if norm in labels or short:
            rank += 60
        elif any(label.startswith(norm) for label in labels):
            rank += 30
        elif any(f" {norm}" in label for label in labels):
            rank += 12
        elif p.detail and normalize(p.detail).startswith(norm):
            rank += 5  # a category search like "pharmacy": the nearest ones win on distance
        else:
            rank -= 25  # only the city or an alias matched
        small = p.kind in ("poi", "street", "mosque", "fuel", "cafe")
        if small and p.detail and normalize(p.detail).startswith(norm):
            # "pharmacy" means the nearest pharmacy, not one in another city that is literally named "Pharmacy".
            rank = min(rank, p.score + 20.0)
        # Local results first, but famous places stay visible from anywhere. A shop or a side street
        # in another city is almost never what someone means, so small places fall off faster.
        d = math.log10(1 + distance_km(p.lat, p.lon, *near))
        return rank - (min(60.0, 18 * d) if small else min(30.0, 8 * d))

    def _fuzzy(self, norm: str) -> list[tuple[float, Place]]:
        scored = []
        for p, _ in self.curated:
            ratio = max(difflib.SequenceMatcher(None, norm, normalize(n)).ratio() for n in (p.en, p.ar) if n)
            if ratio > 0.68:
                scored.append((ratio, p))
        return sorted(scored, key=lambda r: -r[0])

    def pois(self, kind: str, west: float, south: float, east: float, north: float, limit: int = 400) -> list[Place]:
        rows = self.db.execute(
            f"SELECT {COLUMNS} FROM places WHERE kind=? AND lat BETWEEN ? AND ? "
            "AND lon BETWEEN ? AND ? ORDER BY score DESC, id LIMIT ?",
            (kind, south, north, west, east, limit)).fetchall()
        return [Place(*r) for r in rows]

    def nearest_label(self, lat: float, lon: float) -> str:
        """Best local description of a dropped pin, e.g. 'Near Al Olaya, Riyadh'."""
        d = 0.03
        rows = self.db.execute(
            f"SELECT {COLUMNS} FROM places WHERE kind IN "
            "('district','town','village','city') AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
            (lat - d, lat + d, lon - d, lon + d)).fetchall()
        if not rows:
            return f"{lat:.5f}, {lon:.5f}"
        p = min((Place(*r) for r in rows), key=lambda p: distance_km(lat, lon, p.lat, p.lon))
        city = p.city_en or p.city_ar
        return f"Near {p.title}, {city}" if city and city != p.title else f"Near {p.title}"
