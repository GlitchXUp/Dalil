<p align="center"><img src="assets/dalil.png" width="96" alt="Dalil logo"></p>

<h1 align="center">Dalil · دليل</h1>

<p align="center"><b>Find your way across Saudi Arabia</b></p>

<p align="center">Dalil is a free map and navigation app made for Saudi Arabia, for Android and Windows.<br>
Search more than 237,000 places in English or Arabic, tap Start, and follow live directions that speak to you.<br>
Download your city once and it keeps going without internet.</p>

<p align="center"><img src="docs/dalil-preview.webp" width="760" alt="Moving preview of Dalil: search, directions, live navigation, satellite view and the PC version"><br>
<a href="docs/dalil-showcase.mp4?raw=true"><b>▶ Download the full video</b></a> (1 min 35 s, with sound, 8 MB)</p>

<p align="center"><a href="../../releases/latest"><b>⬇ Download the latest version</b></a></p>

---

## What it does

- **Find places in English or Arabic:** more than 237,000 places across Saudi Arabia, such as shops, cafés, mosques, fuel stations and hospitals, plus cities, districts and streets. Search works offline.
- **Directions and live navigation:** a route from where you are, with a turn banner, arrival time and a new route if you take a wrong turn.
- **Spoken directions in English or Arabic,** for example «بعد 300 متر، انعطف يميناً إلى طريق الملك فهد».
- **Works without internet:** download a city's map in advance. Offline routes use the road network built into the app.
- **Saved places:** save "My home" or "Office" once, then type its name to go there.
- **Satellite view** with street names on top (needs internet).
- **Map buttons** that show mosques, fuel stations, cafés, rest areas and hospitals around you.

---

## Download for Android phones

1. On your phone, open the [**latest release**](../../releases/latest) and tap **`Dalil.apk`** to download it.
2. Open the downloaded file. Android will ask you to allow installing apps from your browser or files app. Tap **Settings → Allow**, then go back and tap **Install**.
3. Open **Dalil** and tap **Allow** when it asks for your location.

Needs Android 8 or newer. The app is about 34 MB, and all of Saudi Arabia's places and roads are inside it.

> Android may say the app is from an unknown developer. That's normal for apps that aren't on Google Play.
> To get a new version, install the new `Dalil.apk` over the old one. Your saved places and maps stay.

**Arabic voice:** if spoken directions in Arabic are silent, open the phone's **Settings → Text-to-speech → Install voice data** and add **Arabic**.

---

## Download for Windows (PC)

1. Open the [**latest release**](../../releases/latest) and download **`Dalil-Windows.zip`**.
2. Right-click the zip and choose **Extract All**. Put the folder somewhere you keep apps, such as Documents.
3. Open the **Dalil** folder and double-click **`Dalil.exe`**.
4. Windows may show "Windows protected your PC". Click **More info → Run anyway**. This appears because the app isn't from the Microsoft Store.

Needs Windows 10 or 11 (64-bit). The download is about 200 MB because the map engine is large.

- **My location:** turn on **Settings → Privacy & security → Location**. On a desktop PC this uses Wi-Fi and is accurate to about 100 m.
- **Arabic voice on Windows:** add **Settings → Time & language → Speech → Add voices → Arabic (Saudi Arabia)**, then restart Dalil.
- **If the map is black:** some older graphics cards need a fallback. Start Dalil from PowerShell with
  `$env:DALIL_SOFTWARE_COMPOSITING=1; .\Dalil.exe`

Your settings, saved places and offline maps are kept in `%APPDATA%\Dalil`.

---

## How to use it

| To… | Do this |
| --- | --- |
| Find a place | Type in the search box: English, Arabic, or coordinates like `24.7136, 46.6753` |
| Get directions | Pick a place and tap **Directions**. **From** fills in with your location |
| Drive | Tap **Start**. With **From = My location** it follows your GPS. With any other start it plays a practice drive |
| Change the voice | Tap the 🔊 button on the bottom bar: English → عربي → off |
| Save a place | Tap **Save** on a place, or press and hold the map (right-click on PC) |
| Use it offline | **Offline maps** → pick a city → **Download**, then turn on **Offline Mode** |
| See satellite photos | Tap the **layers** button on the right side of the map |

---

## For developers

Dalil is written in Python with PySide6 (Qt) for Windows, and as a Capacitor web app for Android. Both use the
same map style (MapLibre GL) and the same offline data.

### Run the Windows app from source

Python 3.10 or newer, 64-bit:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

On macOS or Linux, use `python3` and `.venv/bin/python`. Location and voice depend on what the system provides.

### Build the downloads

```powershell
# Windows: dist\Dalil-Windows.zip
.\.venv\Scripts\python -m pip install pyinstaller
.\.venv\Scripts\python tools\build_windows.py
```

The Android app is in [`mobile/`](mobile). Its README explains the build: Node.js, JDK 21 and the Android SDK.

### Tests

```powershell
.\.venv\Scripts\python -m unittest discover tests     # Windows app
cd mobile; node tests/search.test.mjs; node tests/route.test.mjs; node tests/voice.test.mjs   # phone app vs Windows app
```

### Project layout

| Path | What it is |
| --- | --- |
| `main.py` | Window, sidebar, search, saved places, offline manager, location, voice |
| `map_engine.py` | Offline A* router, OSRM client, web view and JavaScript bridge |
| `offline_tiles.py` | Tile cache, local tile server, city downloads |
| `saudi_data.py` | Bilingual search, curated places, saved places |
| `index.html`, `styles.qss` | Map page and the Midnight Asphalt theme |
| `assets/voice.js` | Spoken directions (shared with the phone app) |
| `data/` | Road network (`roads.bin`) and place list (`gazetteer.sqlite`) |
| `tools/` | Rebuild the data from OpenStreetMap and Overture, export it for the phone, build the Windows download |
| `mobile/` | The Android app |

### Good to know

- **Map tiles** come from [OpenFreeMap](https://openfreemap.org). It needs no key and allows in-app offline downloads of up to 3,000 tiles and 50 MB each.
- **Online routes** use the public [OSRM](https://project-osrm.org) demo server, which is for light use. Start and end points are sent to it. If Dalil gets many users, run your own OSRM server and change `OSRM_URL` in `map_engine.py` and `mobile/www/js/router.js`. Offline routes need no server.
- **Offline routes** use main roads down to tertiary streets. They don't know turn restrictions or live traffic.
- **Satellite key:** satellite photos come from Esri World Imagery. Esri's terms ask public apps to use a free [ArcGIS Location Platform](https://location.arcgis.com) key. Save yours as plain text in `assets/esri.key` (and `mobile/www/esri.key`, or run `tools/export_mobile.py` to copy it) before building. Git ignores both files. Keys last up to a year.

---

## Privacy

No accounts, ads or analytics. Online maps and routes use outside services; the [Privacy Policy](PRIVACY.md) says what they receive.

---

## Credits and licenses

- **Code:** [MIT License](LICENSE).
- **Map data:** © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors, available under the Open Database License (ODbL). The files in `data/` and `mobile/www/data/` are derived from it and carry the same license.
- **Extra places:** © [Overture Maps Foundation](https://overturemaps.org), CDLA Permissive 2.0.
- **Map tiles:** [OpenFreeMap](https://openfreemap.org), © [OpenMapTiles](https://openmaptiles.org).
- **Satellite imagery:** © Esri, Maxar, Earthstar Geographics. Online only; it can't be saved for offline use.
- **Map library:** [MapLibre GL JS](https://maplibre.org) (BSD-3-Clause). **Arabic text:** mapbox-gl-rtl-text (BSD-2-Clause).
- **Routing:** [OSRM](https://project-osrm.org) demo server when online.
