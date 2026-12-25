# RAI

RAI contains the web and mobile application with a shared backend API.

## Structure

- `backend/` - Python API and server
- `frontend/web` - React web application
- `frontend/mobile` - React Native mobile application

---

# Prerequisites

Before starting the project, make sure all required `.env` files are correctly configured.

Required locations:

```text
NPO/.env
ORV/.env
RAI/backend/.env
RAI/frontend/mobile/.env
```

If any of these files are missing or incorrectly configured, parts of the system may not work correctly.

---

# Start NPO Services

Navigate to the NPO project and start all required Docker services:

```bash
cd NPO

docker compose up -d
```

Verify that all containers are running before continuing.

---

# Run Backend

Navigate to the backend directory:

```bash
cd backend
```

Create a virtual environment:

```bash
python -m venv .venv
```

Activate the virtual environment:

### Linux/macOS

```bash
source .venv/bin/activate
```

### Windows

```bash
.venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Optional development dependencies:

```bash
pip install -r requirements-dev.txt
```

Start the backend server:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

> The `--host 0.0.0.0` option allows access from other devices on the network and is required for mobile development and tunneling.

After startup the API should be available at:

```text
http://localhost:8000
```

API documentation:

```text
http://localhost:8000/docs
```

### Demo account

`python start_project.py --demo` in the repository root does all of this in Docker. For a native backend, run the seeder yourself.

The seeder creates the account `test@test.com` with the password `testtest`, a completed profile, 60 foods, and 14 days of food entries and activity. It needs a MongoDB server on this computer, or the `demo-mongo` container, and a `DB_NAME` that starts with `gymmer_demo`. It refuses any other target. Run it in the backend directory:

```bash
MONGO_URI=mongodb://127.0.0.1:27017 DB_NAME=gymmer_demo python -m scripts.seed_demo
```

In PowerShell:

```powershell
$env:MONGO_URI = "mongodb://127.0.0.1:27017"; $env:DB_NAME = "gymmer_demo"; python -m scripts.seed_demo
```

Start the backend with the same two variables to use the demo data. Every run resets the food entries, activity, nutrition target, profile and password of the demo account, and moves the 14 days so that they end today. Other accounts in the database stay unchanged.

---

# Run Frontend

## Web Application

```bash
cd frontend/web

npm install

npm run dev
```

---

## Mobile Application

```bash
cd frontend/mobile

npm install

npx expo start
```

If testing on a physical device from another network, you can use:

```bash
npx expo start --tunnel
```

### Import a GPX route

On the **Activity** screen:

1. **Import route** opens the document picker. The file can have any name or type, but it must be
   GPX 1.0 or 1.1, at most 5 MiB, with one continuous track or route.
2. The card shows the route name, the distance and a map with the start and finish.
3. **Replace route** imports another file. If the user cancels or the file is invalid, the current
   route stays. **Remove route** clears it. The route is also lost when the app restarts.
4. **Start as activity** (Android) sends the file to GymmerAR. During a mobile activity it is
   blocked, the same as **AR Workout**.

GymmerAR uses the route after login. If GymmerAR is missing or too old, the app usually asks the user
to install or update it.
The [handoff contract](../RGA/GymmerAR/README.md#imported-route-handoff) describes the intent.
**AR Workout** still opens a free workout.

### Record an activity

On the **Activity** screen:

1. **Start Activity** is active and timed only after GPS updates start. **Cancel Start** stops a
   start in progress. The screen shows denied access, disabled location services and a failed GPS
   start separately. After any of them the activity is idle and can be started again.
2. **Stop Activity** stores the workout on the phone, then adds its distance, minutes and new steps
   to the server totals of that day. Every workout has its own route and distance.
3. A workout that is **Not saved** stays on the phone, also after an app restart, until **Retry**
   saves it or the user discards it. If the server did not confirm an earlier attempt and its totals
   do not match it, the app asks before it adds the workout again.
4. **AR Workout** and **Start as activity** are blocked while an activity is starting or active.

A workout continues while the user is on another tab or on the Location Permissions screen, because
the Activity screen stays mounted. Opening the screen or returning to the app never starts tracking.

Known limitations:

- A logout, an expired login or closing the app during an active workout loses that workout.
- If the Activity screen is replaced while a workout is being saved, for example by a logout and
  login, it can show **Not saved** although the save succeeded. **Retry** does not clear this and
  does not save twice. Starting the next activity clears it.
- There is no background tracking. Location that is turned off during a workout is not detected.
- Only one unsaved workout can be stored. The next one can start after it is saved or discarded.
- The API replaces daily totals and has no session ID. Another client that saves at the same moment,
  or a delayed request, can overwrite newer totals.
- A workout can be saved only to the last 30 days, and not to a day the server has not reached yet.

### Android build

The app uses native modules. After they change, rebuild an installed app; a JavaScript reload is
not enough. Expo Go already contains these modules.

A local build needs JDK 17 and, from the Android SDK Manager with accepted licences:

- Android SDK Platform 36
- Build-Tools 36.0.0 and 35.0.0
- NDK 27.1.12297006 and CMake 3.22.1

Set `JAVA_HOME` and `ANDROID_HOME`, connect a phone with USB debugging and run in `frontend/mobile`:

```bash
npx expo run:android
```

Git ignores the generated `android` folder.

To build an APK that also works without the Expo server, run in `frontend/mobile` (PowerShell):

```powershell
npx expo prebuild --platform android --no-install
New-Item -ItemType Directory -Force android/app/src/main/assets
npx expo export:embed --platform android --dev false --entry-file node_modules/expo-router/entry.js `
    --bundle-output android/app/src/main/assets/index.android.bundle --assets-dest android/app/src/main/res
cd android
./gradlew.bat :app:assembleDebug -PreactNativeArchitectures=arm64-v8a
```

The APK is `android/app/build/outputs/apk/debug/app-debug.apk`. Set `.env` first, because its values are
stored in the APK. The `EXPO_PUBLIC_MQTT_PORT` must be `9001`, the port of the broker in `NPO`.

**Windows path limit:** the native build stops with `ninja: error: Stat(...): Filename longer than 260
characters` when the path of `frontend/mobile` is too long. 69 characters failed and 36 worked. Build from a
clone in a short folder, such as `C:\gymmer`.

### Google Maps key

Expo Go has its own key. Every other Android build needs one for the Live Route map and the route
preview. **The project does not configure a key yet**, so maps will not work in such a build.

1. In Google Cloud, enable **Maps SDK for Android** and create an API key.
2. Restrict the key to that API and to the Android package `com.anonymous.mobile` with the SHA-1
   of the signing certificate. The key can be read from the APK, so the restriction protects it.
3. Add `GOOGLE_MAPS_API_KEY=...` to `frontend/mobile/.env`, which Git ignores. Do not put the key
   in `app.json` and do not use the `EXPO_PUBLIC_` prefix.
4. Create `frontend/mobile/app.config.js`, which extends `app.json`:

   ```js
   module.exports = ({ config }) => ({
     ...config,
     android: {
       ...config.android,
       config: { googleMaps: { apiKey: process.env.GOOGLE_MAPS_API_KEY } },
     },
   });
   ```

5. Run `npx expo prebuild --platform android` and build again.

### Mobile tests

```bash
npm test
```

The tests need Node 22.18 or later, but no phone or backend. CI does not run them yet. Two files run
the real Activity screen and replace the native modules, the network and the login:

- `tests/route-workflow.test.mjs` follows one GPX route from import to the Android intent.
- `lib/activity-session.test.mjs` covers the activity workout: GPS startup failures, saving, retry,
  restart, consecutive workouts and the AR restrictions. Its last test runs them as one flow.

To run only the activity tests:

```bash
node --test lib/activity-session.test.mjs
```

The tests do not cover real GPS, system permission dialogs, tab navigation or the live backend.
Check these on a phone.

Installation on a phone and the open physical checks are in the
[GymmerAR README](../RGA/GymmerAR/README.md#test-the-gpx-workflow-on-a-phone).

---

# Tunneling

## Backend API Tunnel

Expose the backend running on port `8000`:

```bash
npx localtunnel --port 8000
```

After the tunnel is created, update the backend API URL in the mobile application's `.env` file if required.

---

# Full Startup Order

For the smoothest setup, follow this order:

1. Configure all required `.env` files.
2. Start Docker services in the `NPO` project.
3. Start the RAI backend.
4. Verify the backend is reachable via `http://localhost:8000/docs`.
5. Start the mobile or web frontend.
6. If testing on external devices, create a tunnel and update environment variables accordingly.
