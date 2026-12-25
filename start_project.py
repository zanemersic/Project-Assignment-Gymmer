import argparse
import getpass
import hashlib
import http.client
import os
import subprocess
import platform
import re
import shutil
import sys
import socket
import time
import urllib.error
import urllib.request
import warnings
from pathlib import Path
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parent
ENV_FILES = ["NPO/.env", "ORV/.env", "RAI/backend/.env", "RAI/frontend/mobile/.env"]
MOBILE_DIR = "RAI/frontend/mobile"
MONGO_HOST = "rai.fnzoqrv.mongodb.net"
CHECK_TIMEOUT = 20
READY_TIMEOUT = 120
# Compose project folder: {service: published ports}
SERVICES = {
    "NPO": {"mosquitto": [1883, 9001]},
    ".": {"orv-api": [8001], "rai-backend": [8000], "rai-web": [5173]},
}
DEMO_SERVICE = "demo-mongo"  # Only in docker-compose.demo.yml, without a published port

# These run inside the backend container, with the endpoints that the backend really uses.
BACKEND_TO_ORV = """
import os, sys, urllib.error, urllib.parse, urllib.request
url = os.environ.get("ORV_API_URL") or "http://127.0.0.1:8001"
parts = urllib.parse.urlsplit(url)
shown = f"{parts.hostname}:{parts.port or ''}{parts.path}"
try:
    code = urllib.request.urlopen(url + "/predict/food", timeout=5).status
except urllib.error.HTTPError as e:
    code = e.code
except Exception as e:
    sys.exit(f"{shown}: {e}")
# The endpoint accepts only POST, so 405 proves that it exists without running a prediction.
if code != 405:
    sys.exit(f"{shown}: HTTP {code}, no prediction endpoint")
print(shown)
"""
BACKEND_TO_MQTT = """
import os, socket, sys
address = os.environ.get("MQTT_BROKER_HOST") or "127.0.0.1", int(os.environ.get("MQTT_PORT") or 1883)
try:
    socket.create_connection(address, timeout=5).close()
except Exception as e:
    sys.exit(f"{address[0]}:{address[1]}: {e}")
print(f"{address[0]}:{address[1]}")
"""

class StartupError(Exception):
    """A service could not be started or did not become ready."""

def get_default_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def find_executable(name):
    # On Windows, name the launcher type explicitly: npm also ships as a shell script
    # that Windows cannot run, and as npm.ps1, which the PowerShell execution policy may block.
    if platform.system() == "Windows":
        return shutil.which(name + ".exe") or shutil.which(name + ".cmd")
    return shutil.which(name)

def write_env(name, content):
    path = PROJECT_ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # "x" refuses to open an existing path, so a file can never be overwritten.
        # Mode 0600 applies from creation on Linux. Windows keeps the folder's permissions.
        with open(path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(content)
    except FileExistsError:
        sys.exit(f"ERROR: {path} already exists or is not a regular file. It was not changed. "
                 "Check it, then run this script again.")
    print(f"Created: {path}")

def prompt_required(read, prompt):
    while not (value := read(prompt)).strip():
        print("A value is required.")
    return value

def build_mongo_uri(username, password):
    return f"mongodb+srv://{quote(username, safe='')}:{quote(password, safe='')}@{MONGO_HOST}/?appName=RAI"

def setup_envs(mobile=True, demo=False):
    print("\n--- Environment Setup (.env) ---")
    missing = [name for name in ENV_FILES if not (PROJECT_ROOT / name).is_file()
               and (mobile or not name.startswith(MOBILE_DIR))
               # Demo mode needs no Atlas credentials, and Compose then treats this file as optional.
               and not (demo and name == "RAI/backend/.env")]
    if not missing:
        print("All required .env files already exist. Skipping setup.\n")
        return

    print("Missing files: " + ", ".join(missing))
    print("Existing .env files will not be changed.")

    # Ask for everything first, so cancelling a prompt leaves no files behind.
    contents = {}
    if {"NPO/.env", "RAI/frontend/mobile/.env"} & set(missing):
        default_ip = get_default_ip()
        ip_address = input(f"Enter your local IP address [{default_ip}]: ").strip() or default_ip
        contents["NPO/.env"] = f"MQTT_BROKER_HOST={ip_address}\nMQTT_PORT=1883\n"
        contents["RAI/frontend/mobile/.env"] = f"""EXPO_PUBLIC_API_URL=http://{ip_address}:8000
EXPO_PUBLIC_MQTT_BROKER_URL={ip_address}
EXPO_PUBLIC_MQTT_PORT=9001
"""

    if "RAI/backend/.env" in missing:
        mongo_user = prompt_required(input, "Enter MongoDB username: ").strip()
        # Without a terminal getpass would echo the password, so treat its warning as an error.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            mongo_pass = prompt_required(
                getpass.getpass, "Enter MongoDB password (hidden, type it as is, not URL-encoded): ")
        # ORV_API_URL and MQTT_BROKER_HOST are left out on purpose: Docker takes them from
        # RAI/backend/docker.env and a native backend uses the localhost defaults in config.py.
        contents["RAI/backend/.env"] = f"""MONGO_URI={build_mongo_uri(mongo_user, mongo_pass)}
DB_NAME=gymmer
TEST_DB_NAME=rai_test_local
MQTT_PORT=1883
"""

    if "ORV/.env" in missing:
        roboflow_key = input("Enter ROBOFLOW_API_KEY for ORV (optional, press Enter to skip): ").strip()
        # Docker Compose needs the file even when there is no key.
        contents["ORV/.env"] = f"ROBOFLOW_API_KEY={roboflow_key}\n" if roboflow_key else ""

    for name in missing:
        write_env(name, contents[name])
    print("All .env files are ready!\n")

def warn_loopback_endpoints(ppr=False):
    """Inside the backend container, localhost is the container itself, not this computer."""
    path = PROJECT_ROOT / "RAI/backend/.env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        key, _, value = line.partition("=")
        key = key.removeprefix("export ").strip()
        if key in (("MQTT_BROKER_HOST",) if ppr else ("ORV_API_URL", "MQTT_BROKER_HOST")) and re.match(
                r"""\s*["']?(https?://)?(localhost|127\.[\d.]+|\[?::1\]?)(?![\w.-])""", value):
            print(f"WARNING: {key} in RAI/backend/.env points to localhost, which does not work from the "
                  "backend container. Remove the line to use the Docker default, or use a LAN address.")

def check_command(cmd, problem, hint):
    """Exit with the hint if cmd fails. Its own error output stays visible to the user."""
    try:
        code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              timeout=CHECK_TIMEOUT).returncode
    except subprocess.TimeoutExpired:
        sys.exit(f"ERROR: {problem} (no response within {CHECK_TIMEOUT} seconds).\n{hint}")
    except OSError as e:
        sys.exit(f"ERROR: {problem} ({e}).\n{hint}")
    if code != 0:
        sys.exit(f"ERROR: {problem}.\n{hint}")

def check_prerequisites(mobile=True):
    print("\n--- Checking Prerequisites ---")
    windows = platform.system() == "Windows"
    docker_hint = ("Install Docker Desktop: https://docs.docker.com/desktop/setup/install/windows-install/"
                   if windows else "Install Docker Engine: https://docs.docker.com/engine/install/")
    node_hint = ("Install Node.js LTS, which includes npm: https://nodejs.org/"
                 if windows else
                 "Install Node.js LTS with npm from your package manager or https://nodejs.org/")
    hints = {"docker": docker_hint}
    if mobile:
        hints.update(node=node_hint, npm=node_hint)

    missing = [name for name in hints if find_executable(name) is None]
    if missing:
        steps = "\n".join(dict.fromkeys(hints[name] for name in missing))
        sys.exit(f"ERROR: Not found on PATH: {', '.join(missing)}.\n{steps}\n"
                 "Then open a new terminal and run this script again.")

    docker = find_executable("docker")
    check_command(
        [docker, "compose", "version"],
        "Docker Compose v2 ('docker compose') is not available",
        "Update Docker Desktop, which includes Compose." if windows else
        "Install the Compose plugin: https://docs.docker.com/compose/install/linux/")
    # Unlike "docker info", this fails on every Docker version when the daemon is unreachable.
    check_command(
        [docker, "version", "--format", "{{.Server.Version}}"],
        "Cannot connect to the Docker daemon",
        "Start Docker Desktop, wait until it reports that the engine is running, then try again." if windows else
        "Start it with 'sudo systemctl start docker' (or start Docker Desktop).\n"
        "If the error above says 'permission denied', run 'sudo usermod -aG docker $USER', "
        "then log out and back in.")
    print("All prerequisites are available.")

def resolve(cmd):
    return [find_executable(cmd[0]) or cmd[0], *cmd[1:]]

def compose(cwd=".", ppr=False, demo=False):
    """Return the start of a Compose command, with the override files that it needs."""
    overrides = [name for name, used in (("ppr", ppr), ("demo", demo)) if used] if cwd == "." else []
    files = ["docker-compose.yml", *(f"docker-compose.{name}.yml" for name in overrides)] if overrides else []
    return ["docker", "compose", *(part for file in files for part in ("-f", file))]

def run_cmd(cmd, cwd=".", wait=True, stdin=None):
    print(f"Running in '{cwd}': {' '.join(cmd)}")
    
    cmd = resolve(cmd)
    cwd = PROJECT_ROOT / cwd
    if wait:
        subprocess.run(cmd, cwd=cwd, stdin=stdin, check=True)
    else:
        return subprocess.Popen(cmd, cwd=cwd)

def install_mobile_dependencies():
    """Run npm ci unless node_modules was installed from the current lockfile."""
    mobile = PROJECT_ROOT / MOBILE_DIR
    lock_hash = hashlib.sha256((mobile / "package-lock.json").read_bytes()).hexdigest()
    # npm ci deletes node_modules first, so a failed install also removes this marker.
    marker = mobile / "node_modules" / ".gymmer-lock-hash"
    if marker.is_file() and marker.read_text(encoding="utf-8") == lock_hash:
        print("Mobile dependencies are up to date. Skipping npm ci.")
        return
    run_cmd(["npm", "ci"], cwd=MOBILE_DIR)
    marker.write_text(lock_hash, encoding="utf-8")

def port_in_use(port):
    try:
        socket.create_connection(("localhost", port), timeout=0.5).close()
        return True
    except OSError:
        return False

def running_services(cwd):
    result = subprocess.run(
        resolve(["docker", "compose", "ps", "--services", "--status", "running",
                 "--status", "restarting", "--status", "paused"]),
        cwd=PROJECT_ROOT / cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
        timeout=CHECK_TIMEOUT, check=True)
    return set(result.stdout.split())

def plan_services(args):
    """Return {folder: services to start}. Services that already run are left alone."""
    plan = {}
    for cwd, services in SERVICES.items():
        known = set(services)
        if cwd == ".":
            known.add(DEMO_SERVICE)  # Also without --demo, to detect containers of an earlier demo
            if args.demo:
                services = {DEMO_SERVICE: [], **services}
        running = running_services(cwd) & known
        if running:
            stop_hint = " ".join([*compose(cwd, demo=DEMO_SERVICE in running), "stop", *sorted(running)])
            print(f"Already running, will not be restarted or stopped: {', '.join(sorted(running))}")
            print("WARNING: These containers keep the configuration they were started with, including --ppr and old "
                  f".env values.\nTo apply the current one, first run in {PROJECT_ROOT / cwd}: {stop_hint}")
            if cwd == "." and (args.build or args.ppr or args.demo):
                raise StartupError(
                    "--build, --ppr and --demo must recreate containers, but some already run.\n"
                    f"Stop them first, in {PROJECT_ROOT}: {stop_hint}")
            if DEMO_SERVICE in running:
                raise StartupError("Containers from --demo already run. They use the demo database.\n"
                                   f"Stop them first, in {PROJECT_ROOT}: {stop_hint}")
        plan[cwd] = [name for name in services if name not in running]
        for name in plan[cwd]:
            for port in services[name]:
                if port_in_use(port):
                    raise StartupError(f"Port {port}, needed by {name}, is already in use by another program.\n"
                                       "Stop that program, or its container (see 'docker ps'), then try again.")
    if not args.no_mobile and port_in_use(args.expo_port):
        raise StartupError(f"Port {args.expo_port}, needed by Expo, is already in use. Expo may already run in "
                           "another terminal.\nStop it, or choose another port with --expo-port.")
    return plan

# Each probe returns a description, or raises OSError or ValueError with the reason.

def probe_http(url, expected=""):
    # No proxy: the services are on this computer.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=5) as response:
            if expected not in response.read().decode("utf-8", "replace"):
                raise ValueError(f"unexpected response from {url}")
    except urllib.error.HTTPError as e:
        raise ValueError(f"HTTP {e.code} from {url}") from None
    return url

def probe_mqtt():
    # A plain TCP connection is not enough: Docker accepts it even before the broker listens.
    with socket.create_connection(("127.0.0.1", 1883), timeout=5) as s:
        s.sendall(b"\x10\x0c\x00\x04MQTT\x04\x02\x00\x3c\x00\x00")  # MQTT 3.1.1 CONNECT, clean session
        if s.recv(4) != b"\x20\x02\x00\x00":
            raise ValueError("the broker did not accept an MQTT connection")
    return "localhost:1883"

def probe_container(service, *cmd):
    try:
        result = subprocess.run(
            resolve(["docker", "compose", "exec", "-T", service, *cmd]), cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=CHECK_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ValueError(f"no response within {CHECK_TIMEOUT} seconds") from None
    if result.returncode != 0:
        raise ValueError((result.stderr.strip() or f"exit code {result.returncode}").splitlines()[-1])
    return result.stdout.strip()

def docker_checks(ppr, demo=False):
    """Return (name, what a success proves, probe, hint) for every Docker service and connection."""
    env_hint = "Check {} in RAI/backend/.env. Without that line, the local service is used."
    checks = [
        ("MQTT broker", "connectivity: accepts MQTT clients", probe_mqtt,
         "In NPO, run: docker compose logs mosquitto"),
        ("ORV API", "connectivity: API responds, models not tested",
         lambda: probe_http("http://127.0.0.1:8001/openapi.json"), "Run: docker compose logs orv-api"),
        ("RAI backend", "health: API and MongoDB respond",
         lambda: probe_http("http://127.0.0.1:8000/health/db"),
         f"Run: {' '.join(compose(demo=True))} logs rai-backend {DEMO_SERVICE}" if demo else
         "Run: docker compose logs rai-backend. For HTTP 503 or a timeout, check MONGO_URI in RAI/backend/.env, "
         "the internet connection and the IP access list in MongoDB Atlas."),
        ("Web app", "connectivity: page is served",
         lambda: probe_http("http://127.0.0.1:5173/"), "Run: docker compose logs rai-web"),
        ("Backend to ORV", "connectivity: prediction endpoint exists",
         lambda: probe_container("rai-backend", "python", "-c", BACKEND_TO_ORV),
         "Run: docker compose logs orv-api" if ppr else env_hint.format("ORV_API_URL")),
        ("Backend to MQTT", "connectivity: TCP connection only",
         lambda: probe_container("rai-backend", "python", "-c", BACKEND_TO_MQTT),
         env_hint.format("MQTT_BROKER_HOST")),
    ]
    if ppr:
        checks.append((
            "MPI in ORV", "installation: mpirun and the MPI program exist, not executed",
            lambda: probe_container("orv-api", "sh", "-c", "command -v mpirun && test -x /PPR/build/contrast_mpi")
            and "/PPR/build/contrast_mpi", "The ORV image may be old. Run again with --ppr --build."))
    return checks

def wait_ready(checks, expo=None):
    """Poll until every check passes. Report each result and raise StartupError if any is missing."""
    deadline = time.monotonic() + READY_TIMEOUT
    pending = {name: "not checked" for name, *_ in checks}
    while True:
        for name, meaning, probe, _ in checks:
            if name not in pending:
                continue
            if expo and expo.poll() is not None:
                raise StartupError(f"Expo stopped during startup (exit code {expo.returncode}). See its output above.\n"
                                   f"If packages are missing, delete {MOBILE_DIR}/node_modules and try again.")
            try:
                detail = probe()
            except (OSError, ValueError, http.client.HTTPException) as e:
                pending[name] = str(e) or type(e).__name__
            else:
                del pending[name]
                print(f"[ OK ] {name}: {meaning} ({detail})")
        if not pending:
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(1)
    for name, _, _, hint in checks:
        if name in pending:
            print(f"[FAIL] {name}: {pending[name]}\n       {hint}")
    raise StartupError(f"Not ready within {READY_TIMEOUT} seconds: {', '.join(pending)}.")

def stop_services(started, processes):
    """Stop what this run started. One failure does not prevent the other steps. Return True on success."""
    def stop_process(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)

    steps = [(f"Expo (process {p.pid})", lambda p=p: stop_process(p)) for p in processes]
    for cwd, services in reversed(started):
        cmd = [*compose(cwd, demo=DEMO_SERVICE in services), "stop", *services]
        steps.append((f"{', '.join(services)} (in {PROJECT_ROOT / cwd}: {' '.join(cmd)})",
                      lambda cmd=cmd, cwd=cwd: subprocess.run(
                          resolve(cmd), cwd=PROJECT_ROOT / cwd, stdin=subprocess.DEVNULL, timeout=60, check=True)))
    failed = []
    for name, stop in steps:
        print(f"Stopping {name}")
        try:
            stop()
        except (Exception, KeyboardInterrupt) as e:
            failed.append(name)
            print(f"ERROR: Could not stop it: {e or type(e).__name__}")
    if failed:
        print("\nStill running, stop manually:\n  " + "\n  ".join(failed))
    elif steps:
        print("\nEverything started by this run has been stopped.")
    return not failed

def port_number(value):
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return port

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Configure and start the Gymmer services.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--setup", action="store_true",
                      help="create missing .env files, then exit without starting services")
    mode.add_argument("--build", action="store_true",
                      help="rebuild the Docker images, needed after Dockerfile, dependency or PPR changes")
    parser.add_argument("--ppr", action="store_true",
                        help="use the local MPI endpoint of ORV for food recognition, only for this run")
    parser.add_argument("--demo", action="store_true",
                        help="use a local demo database and reset its demo account, without MongoDB Atlas")
    parser.add_argument("--no-mobile", action="store_true", help="use only the Docker services, without Expo")
    parser.add_argument("--expo-port", type=port_number, default=8081, metavar="PORT",
                        help="port of the Expo server (default: %(default)s)")
    return parser.parse_args(argv)

def run_services(args, started, processes):
    """Start everything and wait. Records in started and processes what this run must stop again."""
    print("\n--- Starting Docker Services ---")
    for cwd, services in plan_services(args).items():
        if not services:
            continue
        # Without renewed volumes, the web container keeps its old node_modules after a rebuild.
        flags = ["--build", "--renew-anon-volumes"] if args.build and cwd == "." else []
        if args.demo and cwd == ".":
            # "docker compose down" keeps demo-mongo but removes its network, so it could not start again.
            flags.append("--force-recreate")
        # Recorded first, because an interrupted "up" can leave some containers running.
        started.append((cwd, services))
        # --no-deps keeps Compose from recreating a dependency that already runs.
        run_cmd([*compose(cwd, args.ppr, args.demo), "up", "-d", "--no-deps", *flags, *services], cwd=cwd)

    if not args.no_mobile:
        print("\n--- Preparing RAI Mobile Frontend (Native Expo) ---")
        # Before the checks, because it can take minutes in which a checked service could stop.
        install_mobile_dependencies()

    print(f"\n--- Waiting for Docker Services (up to {READY_TIMEOUT} seconds) ---")
    wait_ready(docker_checks(args.ppr, args.demo))

    if args.demo:
        print("\n--- Resetting Demo Data ---")
        run_cmd([*compose(demo=True), "exec", "-T", "rai-backend", "python", "-m", "scripts.seed_demo"],
                stdin=subprocess.DEVNULL)

    expo = None
    if not args.no_mobile:
        print("\n--- Starting RAI Mobile Frontend (Native Expo) ---")
        # Run by node directly: stopping an npx wrapper would leave the Expo server running.
        expo = run_cmd(["node", "node_modules/expo/bin/cli", "start", "--go", "--lan", "--port", str(args.expo_port)],
                       cwd=MOBILE_DIR, wait=False)
        processes.append(expo)
        wait_ready([("Expo", "connectivity: Metro responds, app not tested",
                     lambda: probe_http(f"http://127.0.0.1:{args.expo_port}/status", "packager-status:running"),
                     "See the Expo output above.")], expo)

    print("\n--- Confirming That All Services Are Still Ready ---")
    wait_ready(docker_checks(args.ppr, args.demo), expo)

    local_ip = get_default_ip()
    print("\n" + "=" * 60)
    print("All selected services are ready.")
    print("=" * 60)
    print("RAI Backend API Docs:   http://localhost:8000/docs")
    print("ORV API Docs:           http://localhost:8001/docs")
    print("Web Frontend (Local):   http://localhost:5173")
    print(f"Web Frontend (Network): http://{local_ip}:5173")
    if expo:
        print(f"Mobile API Target:      http://{local_ip}:8000")
        print("\nScan the QR code in the Expo output above with your phone.")
    if args.demo:
        # The same values as in RAI/backend/scripts/seed_demo.py.
        print("\nDemo login:             test@test.com / testtest (for demonstrations only)")
    print("\nPress CTRL+C to stop everything that this run started.")
    print("=" * 60 + "\n")

    # Polling keeps Ctrl+C responsive on Windows, where a blocking wait ignores it.
    while expo is None or expo.poll() is None:
        time.sleep(1)
    if expo.returncode != 0:
        raise StartupError(f"Expo stopped unexpectedly (exit code {expo.returncode}). See its output above.")
    # Expo handles Ctrl+C in its own terminal interface and then exits with code 0.
    print("\nExpo was closed.")

def main(argv=None):
    args = parse_args(argv)
    mobile = not args.no_mobile
    try:
        if not args.setup:
            check_prerequisites(mobile)
        setup_envs(mobile, args.demo)
        if args.setup:
            return
        warn_loopback_endpoints(args.ppr)
    except KeyboardInterrupt:
        sys.exit("\nSetup cancelled. No services were started.")
    except (EOFError, getpass.GetPassWarning):
        sys.exit("\nERROR: Missing .env values must be entered in an interactive terminal. "
                 "Run this script in one, or create the files from the example files next to them.")
    except OSError as e:
        sys.exit(f"\nERROR: Could not read or create a .env file: {e}\nCheck the folder permissions and free disk space.")

    started, processes, failed = [], [], False
    try:
        run_services(args, started, processes)
    except KeyboardInterrupt:
        print("\nStopping...")
    except (StartupError, OSError, subprocess.SubprocessError) as e:
        failed = True
        print(f"\nERROR: {e}")
        if isinstance(e, subprocess.SubprocessError):
            print("See the output above for the cause.")
    finally:
        # Also runs for unexpected errors, which then still show their traceback.
        stopped = stop_services(started, processes)
    if failed or not stopped:
        sys.exit(1)

if __name__ == "__main__":
    main()