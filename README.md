# 🏋️ Gymmer - College Project Assignment

## 📖 Overview
**Gymmer** is a comprehensive multi-tier application designed to handle gym and fitness management. It spans several domains of software engineering, incorporating a mobile app, a web dashboard, and computer vision capabilities—specifically featuring photo recognition for both food and gym machines.

## 📸 Gallery
![App Screenshot 1](img/image.png)

## 🛠️ Tech Stack
* **Frontend (Web):** React, JavaScript, TypeScript
* **Frontend (Mobile):** React Native
* **Backend:** Python, FastAPI
* **Containerization:** Docker, Docker Compose

## 📂 Repository Structure
| Folder | Content |
|---|---|
| `RAI/` | FastAPI backend (`backend`), React web app (`frontend/web`) and Expo mobile app (`frontend/mobile`) |
| `ORV/` | Computer vision: food and gym equipment recognition, served by FastAPI |
| `PPR/` | MPI program in C++ that corrects image contrast before food recognition, local or distributed |
| `NPO/` | MQTT broker, shared message types and MQTT tests for live activity data |
| `RGA/` | `GymmerAR`, the Unity AR app for Android. It is built separately and is not started by the launcher |
| `docs/` | Project documentation |
| `start_project.py` | Launcher for all services except Unity. Its tests are in `test_start_project.py` |

`PPR`, `ORV`, `NPO`, `RAI` and `RGA/GymmerAR` have their own README files with details.

## ⚙️ Prerequisites
* Docker with Docker Compose 2.17 or newer. On Windows, use Docker Desktop.
* Python 3.9 or newer. The launcher needs no packages.
* Node.js LTS with npm, only for the mobile app.
* The Expo Go app on a phone in the same network, only for the mobile app.
* A MongoDB Atlas user for the project database, not needed for `--demo`.

The first start builds the Docker images. The ORV image installs PyTorch with CUDA libraries, which is a download of about 3 GB.

## 🚀 Getting Started
```bash
git clone https://github.com/zanemersic/Project-Assignment-Gymmer.git
cd Project-Assignment-Gymmer
python start_project.py
```

The launcher checks the prerequisites, asks for the values of missing `.env` files, starts the services and waits until they respond. Then scan the QR code with Expo Go or open the web app. Press Ctrl+C to stop.

### Launcher options
| Option | Effect |
|---|---|
| `--setup` | Create missing `.env` files, then exit without starting services |
| `--build` | Rebuild the Docker images. Use it after changes to a Dockerfile, to `requirements.txt`, to the web `package.json` or to `PPR` |
| `--ppr` | Use the local MPI endpoint of ORV for food recognition, only for this run. No `.env` file changes |
| `--demo` | Use a local demo database instead of MongoDB Atlas, see [Demo mode](#demo-mode) |
| `--no-mobile` | Start only the Docker services. Node.js and the mobile `.env` file are then not needed |
| `--expo-port PORT` | Port of the Expo server, `8081` by default |

`npm ci` runs only when the mobile dependencies are missing or `package-lock.json` has changed.

### Demo mode
`python start_project.py --demo` starts a separate MongoDB container and fills its database `gymmer_demo` with a demo account, foods, and 14 days of food entries and activity. It needs no Atlas credentials and does not use `MONGO_URI` and `DB_NAME` from `RAI/backend/.env`. Other values in that file still apply. It can be combined with `--build`, `--ppr`, `--no-mobile` and `--expo-port`, and needs Docker Compose 2.24.4 or newer.

* Log in with `test@test.com` / `testtest`. **These fixed credentials are public and only for demonstrations.** Other devices in the network can reach the backend, so do not enter personal data.
* **Every start with `--demo` resets the demo account:** its food entries, activity, profile, nutrition target and password. The 14 days then end today.
* The demo database has no published port. Other accounts and their data stay until you remove the container. **`--demo --build` also removes them**, because the container then gets new, empty storage.
* Start the demo on the day of the presentation, and not shortly after midnight. The demo data uses UTC days, but the web app uses the local date. In Slovenia, today is therefore empty until 01:00, or until 02:00 in summer. A demo that runs past midnight also has no data for the new day until you restart it.
* Demo and normal containers are not mixed. If the others still run, the launcher stops with an error and shows the command to stop them.

### Service addresses
Use the LAN address of the computer instead of `localhost` on other devices.

| Service | Address |
|---|---|
| Web app | `http://localhost:5173` |
| Backend API | `http://localhost:8000/docs` |
| ORV API | `http://localhost:8001/docs` |
| MQTT broker | `localhost:1883` (TCP), `ws://localhost:9001` (WebSocket, used by the phone) |
| Expo | `http://localhost:8081` |

## 🔧 Configuration and Networking
The launcher creates only missing files and never changes existing ones. Git ignores all of them.

| File | Values |
|---|---|
| `NPO/.env` | LAN address and port of the MQTT broker |
| `ORV/.env` | `ROBOFLOW_API_KEY` (optional), `PPR_*` settings (optional). The file must exist |
| `RAI/backend/.env` | `MONGO_URI`, `DB_NAME`, `TEST_DB_NAME`, `MQTT_PORT` |
| `RAI/frontend/mobile/.env` | LAN addresses of the backend and the MQTT broker for the phone |

* Enter the MongoDB password as is, because the launcher URL-encodes it.
* **Backend to ORV and MQTT:** in Docker, `RAI/backend/docker.env` sets the addresses `orv-api:8001` and `host.docker.internal`. `ORV_API_URL` and `MQTT_BROKER_HOST` in `RAI/backend/.env` override them, for example for ORV on another computer. Do not set them to `localhost`: inside a container, that is the container itself.
* **Web app to backend:** the web app calls port 8000 of the computer that serves the page. To use another API, set `VITE_API_BASE_URL` in the shell or in `RAI/frontend/web/.env`. The backend accepts browser requests from private IPv4 addresses on port 5173.
* **Changed LAN address:** update `RAI/frontend/mobile/.env`, because the phone uses the address saved there.

## 🧮 PPR: Local and Distributed
| | Local | Several physical computers |
|---|---|---|
| Start | `python start_project.py --ppr` | Manual setup, see [`PPR/README.md`](PPR/README.md) and [`ORV/README.md`](ORV/README.md) |
| MPI processes | 4 in the ORV container, change with `PPR_PROCESSES` in `ORV/.env` | On the computers listed in `PPR_HOSTFILE` |
| ORV | In Docker | Runs directly on Linux or WSL, not in Docker |
| Backend setting | None | `ORV_API_URL=http://<orv-ip>:<port>/ppr` in `RAI/backend/.env` |

The launcher does not start distributed MPI, and `--ppr` ignores `PPR_HOSTFILE`. The launcher always starts its own ORV container on port 8001, so run a native ORV server on the same computer on another port.

## 🛑 Shutdown
Ctrl+C, a failed start and an Expo crash stop everything that this run started, and nothing else. Containers that were already running are reused and stay running. They keep the configuration they were started with, including `--ppr`, and the launcher warns about this. Stopped containers are kept, so the next start is faster. To remove them, run `docker compose down` in the repository root and in `NPO`. This keeps the demo database. To remove it too, run `docker compose -f docker-compose.yml -f docker-compose.demo.yml down --volumes` in the repository root. The next demo then starts with an empty database. After this command or `--demo --build`, Docker can keep the old data on disk as an unused anonymous volume. `docker volume ls --filter dangling=true` lists such volumes, including those of other projects.

Closing the terminal window or killing the launcher skips this cleanup. Then run `docker compose stop` in both folders. After `--demo`, run `docker compose -f docker-compose.yml -f docker-compose.demo.yml stop` in the repository root instead.

## 🩺 Troubleshooting
In the status report, `connectivity` means that a service responds. `health` means that it also reaches its database.

| Problem | Solution |
|---|---|
| `Cannot connect to the Docker daemon` | Start Docker Desktop, or on Linux run `sudo systemctl start docker` |
| `Port ... is already in use` | Stop the other program. For Expo, use `--expo-port 8090` |
| `[FAIL] RAI backend: HTTP 503` | Check `MONGO_URI`, the internet connection and the IP access list in MongoDB Atlas |
| `[FAIL] Backend to ORV` or `Backend to MQTT` | Remove an old `ORV_API_URL` or `MQTT_BROKER_HOST` from `RAI/backend/.env` |
| `[FAIL] MPI in ORV` | The image is old. Run with `--ppr --build` |
| `--build, --ppr and --demo must recreate containers` or `Containers from --demo already run` | Run the `docker compose stop` command from the message, then try again |
| The phone or another device cannot connect | Use the same network and allow ports 5173, 8000, 9001 and the Expo port in the firewall |
| Any other failed service | Run `docker compose logs <service>` in the repository root, or in `NPO` for `mosquitto` |

### Known limitations
* After startup, the launcher monitors only Expo. It does not report a container that stops later.
* All checks are required, so one unreachable service stops the whole start.
* Changes to the ORV Python code need a restart of the ORV container.
* The web app does not reach the backend from other devices by host name, IPv6 or public address.
* Images built before the `.dockerignore` files were added can still contain credentials from `.env` files, also in older layers. Do not distribute them. Rebuild with `python start_project.py --build` first, and change any credentials in images that were already shared.

## ✅ Verification
Acceptance test on 25 December 2026, Windows 11, Docker Desktop 29.8.0. It used a separate copy of the project, a local MongoDB database and no real credentials.

**Live, with real containers, Expo and Ctrl+C in a real terminal:**

| Test | Result |
|---|---|
| Normal start with Docker and Expo on port 8090, including `npm ci` | Passed |
| `--no-mobile` | Passed |
| `--ppr`, food prediction through the backend with 4 MPI processes in the container | Passed |
| Backend to ORV and to the MQTT broker through `host.docker.internal` | Passed |
| MQTT message from TCP port 1883 to a WebSocket client on port 9001 | Passed |
| Web app, backend, ORV and Expo through the LAN address, from the same computer and from a WSL virtual machine on it | Passed |
| Android bundle from the Expo server | Passed |
| Ctrl+C during and after startup, containers that already ran stay running | Passed |
| Port conflict, unreachable database and killed Expo process: error, cleanup and successful restart | Passed |

**Simulated:** the launcher tests replace Docker, Expo and the services with mocks. They also cover missing programs, an unavailable Docker daemon, timeouts and failed cleanup.

**Not tested:**
* `--build` and an ORV image built from the current `ORV/Dockerfile`, because of the CUDA download. The live tests used an existing ORV image with the CPU version of PyTorch.
* A physical phone or a second physical computer, and MongoDB Atlas.
* The launcher with Docker Engine on native Linux. The simulated tests pass on Ubuntu.
* Distributed MPI through the launcher. A separate test on two computers is described in `PPR/README.md`.

## 👨‍💻 Development & CI/CD
Run the launcher tests with `python -m unittest test_start_project`. They start no services. GitHub Actions runs them on Linux and Windows.

Code quality is enforced via Git hooks managed by Husky. Continuous integration standards are automatically checked upon code pushes using GitHub Actions workflows located in `.github/workflows/`.

## 📄 License
This project is available under the [MIT License](LICENSE).
