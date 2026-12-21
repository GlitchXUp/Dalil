# Dalil for Android

The phone version of Dalil: the same dark map, bilingual offline search, offline routes, live GPS navigation with
spoken directions, saved places and offline city maps.

**Just want the app?** Download `Dalil.apk` from the [latest release](../../../releases/latest). The main
[README](../README.md) explains how to install it.

## How it's built

A [Capacitor](https://capacitorjs.com) app: the screens are plain HTML/CSS/JavaScript in `www/`, wrapped in a
native Android shell.

| Path | What it is |
| --- | --- |
| `www/index.html`, `www/style.css` | Phone screens |
| `www/js/app.js` | Map, search screen, directions, navigation, GPS, saved places, offline maps |
| `www/js/places.js` | Offline search (same rules as `saudi_data.py`) |
| `www/js/router.js` | Offline A* routes and OSRM online routes (same as `map_engine.py`) |
| `www/js/tiles.js` | Map tiles saved for offline use (same limits as `offline_tiles.py`) |
| `www/js/voice.js` | Spoken directions, copied from `../assets/voice.js` |
| `www/data/` | Made by `python tools/export_mobile.py` from `../data` |
| `android/` | The Android project |
| `tests/` | Check that the phone's search, routes and voice match the Windows app |

## Build it

You need Node.js 20+, JDK 21 and the Android SDK (platform 37, build-tools 37). Set `JAVA_HOME` and `ANDROID_HOME`.

```powershell
# from the repository root: pack the offline data and the voice script for the phone
.\.venv\Scripts\python tools\export_mobile.py

cd mobile
npm install
npx cap sync android
cd android
.\gradlew.bat assembleDebug      # test build:   app\build\outputs\apk\debug\app-debug.apk
.\gradlew.bat assembleRelease    # signed build: app\build\outputs\apk\release\app-release.apk
```

A signed release build needs a signing key. `android/app/build.gradle` reads it from
`<your home folder>/android/dalil-signing/keystore.properties` (`storeFile`, `storePassword`, `keyAlias`,
`keyPassword`). Keep that folder backed up and out of the repository: Android only installs updates signed with the
same key.

## Good to know

- Live turn-by-turn uses the phone's GPS. The screen stays on while navigating. Dalil doesn't track you in the background.
- Spoken directions use Android's text-to-speech. Arabic needs the Arabic voice installed in the phone's settings.
- Online routes come from OSRM's public demo server, which is meant for light use.
