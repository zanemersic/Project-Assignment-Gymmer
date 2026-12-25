"""Run with: python -m unittest test_start_project"""
import contextlib
import getpass
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote_plus, urlsplit

import start_project as sp

REPO = Path(__file__).resolve().parent
real_run, real_which = subprocess.run, shutil.which


class StartProjectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.input = mock.Mock(side_effect=AssertionError("unexpected prompt"))
        self.getpass = mock.Mock(side_effect=AssertionError("unexpected password prompt"))
        self.run = mock.Mock(return_value=mock.Mock(returncode=0))
        self.out = io.StringIO()
        for patch in (
            mock.patch.object(sp, "PROJECT_ROOT", self.root),
            mock.patch.object(sp, "get_default_ip", return_value="192.0.2.1"),
            mock.patch("builtins.input", self.input),
            mock.patch.object(sp.getpass, "getpass", self.getpass),
            mock.patch.object(sp.subprocess, "run", self.run),
            mock.patch.object(sp.subprocess, "Popen", side_effect=AssertionError("service started")),
            mock.patch.object(sp.shutil, "which", side_effect=lambda name: name),
            contextlib.redirect_stdout(self.out),
        ):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)

    def create(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"KEEP={name}\n")

    def assert_kept(self, *names):
        for name in names:
            self.assertEqual((self.root / name).read_text(), f"KEEP={name}\n")

    def existing(self):
        return [name for name in sp.ENV_FILES if (self.root / name).exists()]

    def test_all_present_prompts_for_nothing(self):
        self.create(*sp.ENV_FILES)
        sp.setup_envs()
        self.assert_kept(*sp.ENV_FILES)

    def test_only_orv_missing_asks_only_for_its_key(self):
        others = [name for name in sp.ENV_FILES if name != "ORV/.env"]
        self.create(*others)
        self.input.side_effect = [""]
        sp.setup_envs()
        self.assertEqual((self.root / "ORV/.env").read_text(), "")
        self.assert_kept(*others)

    def test_only_mobile_missing_asks_only_for_ip(self):
        others = sp.ENV_FILES[:3]
        self.create(*others)
        self.input.side_effect = ["192.0.2.9"]
        sp.setup_envs()
        self.assertIn("EXPO_PUBLIC_API_URL=http://192.0.2.9:8000\n",
                      (self.root / "RAI/frontend/mobile/.env").read_text())
        self.assert_kept(*others)

    def test_all_missing_works_from_another_directory(self):
        password = " p@ss:/?#%$ +š"
        self.input.side_effect = ["", "", "user@x", "key"]  # IP, empty then valid username, ORV key
        self.getpass.side_effect = ["", password]
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as elsewhere:
            os.chdir(elsewhere)
            try:
                sp.setup_envs()
                self.assertEqual(os.listdir(elsewhere), [])
            finally:
                os.chdir(cwd)
        self.assertEqual(self.existing(), sp.ENV_FILES)
        env = dict(line.split("=", 1) for line in (self.root / "RAI/backend/.env").read_text().splitlines())
        self.assertEqual(list(env), ["MONGO_URI", "DB_NAME", "TEST_DB_NAME", "MQTT_PORT"])
        uri = urlsplit(env["MONGO_URI"])
        self.assertEqual((unquote_plus(uri.username), unquote_plus(uri.password)), ("user@x", password))
        self.assertEqual((uri.scheme, uri.hostname, uri.query), ("mongodb+srv", sp.MONGO_HOST, "appName=RAI"))
        self.assertNotIn(password, self.out.getvalue())
        self.assertNotIn(uri.password, self.out.getvalue())

    def test_plain_credentials_give_the_same_uri_as_before(self):
        self.assertEqual(sp.build_mongo_uri("user", "Secret1"),
                         "mongodb+srv://user:Secret1@rai.fnzoqrv.mongodb.net/?appName=RAI")

    def test_write_env_never_overwrites(self):
        self.create("NPO/.env")
        with self.assertRaisesRegex(SystemExit, "was not changed"):
            sp.write_env("NPO/.env", "NEW=1\n")
        self.assert_kept("NPO/.env")

    def test_cancelled_or_unsafe_prompt_creates_nothing(self):
        for error, message in ((KeyboardInterrupt, "cancelled"), (EOFError, "interactive terminal"),
                               (getpass.GetPassWarning, "interactive terminal")):
            with self.subTest(error=error.__name__):
                self.input.side_effect = ["", "user"]
                self.getpass.side_effect = error
                with self.assertRaisesRegex(SystemExit, message):
                    sp.main([])
                self.assertEqual(self.existing(), [])

    def assert_prerequisite_error(self, *patterns):
        for system in ("Windows", "Linux"):
            with self.subTest(system=system), mock.patch.object(sp.platform, "system", return_value=system):
                with self.assertRaises(SystemExit) as caught:
                    sp.main([])
                for pattern in (*patterns, "Docker Desktop" if system == "Windows" else "Linux|linux|systemctl|Engine"):
                    self.assertRegex(str(caught.exception), pattern)
        self.assertEqual(self.existing(), [])

    def test_missing_executables_are_reported_together(self):
        with mock.patch.object(sp.shutil, "which", return_value=None):
            self.assert_prerequisite_error("docker, node, npm", "nodejs.org")
        self.run.assert_not_called()

    def test_compose_unavailable(self):
        self.run.return_value.returncode = 1
        self.assert_prerequisite_error("Docker Compose v2")

    def test_daemon_unreachable(self):
        self.run.side_effect = lambda cmd, **_: mock.Mock(returncode=int("compose" not in cmd))
        self.assert_prerequisite_error("Cannot connect to the Docker daemon")

    def test_daemon_check_is_bounded(self):
        def run(cmd, timeout, **_):
            if "compose" in cmd:
                return mock.Mock(returncode=0)
            raise subprocess.TimeoutExpired(cmd, timeout)
        self.run.side_effect = run
        self.assert_prerequisite_error("no response within 20 seconds")

    def test_commands_run_relative_to_the_script(self):
        sp.run_cmd(["docker", "compose", "up", "-d"], cwd="NPO")
        self.assertEqual(self.run.call_args.kwargs["cwd"], self.root / "NPO")

    def launch(self, *argv, running="", fail=(), failing_checks=(), dying=(), busy=(), expo_exit=None, stop=True,
               ready_timeout=0, lock="lock 1"):
        """Run main with mocked processes and probes. Returns (exit code, service commands).

        fail: parts of commands that fail. failing_checks: names of checks that never pass.
        dying: names of checks that pass only once.
        expo_exit: exit codes that successive polls of Expo return. stop: press Ctrl+C when all is ready.
        """
        self.create(*[name for name in sp.ENV_FILES if not (self.root / name).exists()])
        mobile = self.root / sp.MOBILE_DIR
        (mobile / "package-lock.json").write_text(lock)
        commands = []

        def run(cmd, **_):
            line = " ".join(cmd)
            if "version" in cmd:
                return mock.Mock(returncode=0)
            if "ps" in cmd:
                return mock.Mock(stdout=running)
            commands.append(line)
            for text in fail:
                if text in line:
                    raise subprocess.CalledProcessError(1, cmd)
            if cmd[-1] == "ci":
                (mobile / "node_modules").mkdir(exist_ok=True)

        self.expo = mock.Mock(pid=42, returncode=None)
        polls = iter(expo_exit or [])

        def poll():
            self.expo.returncode = next(polls, self.expo.returncode)
            return self.expo.returncode
        self.expo.poll.side_effect = poll

        def popen(cmd, **_):
            commands.append(" ".join(cmd))
            return self.expo

        passed = set()

        def probe(name):
            if name in failing_checks or name in dying and name in passed:
                raise ConnectionRefusedError("refused")
            passed.add(name)
            return "ok"
        real_checks = sp.docker_checks
        checks = lambda *args: [(n, m, lambda n=n: probe(n), h) for n, m, _, h in real_checks(*args)]
        self.run.side_effect = run
        self.out.seek(0)
        self.out.truncate()
        with mock.patch.object(sp.platform, "system", return_value="Linux"), \
                mock.patch.object(sp.subprocess, "Popen", side_effect=popen), \
                mock.patch.object(sp, "docker_checks", checks), \
                mock.patch.object(sp, "probe_http", side_effect=lambda *_: probe("Expo")), \
                mock.patch.object(sp, "port_in_use", side_effect=lambda port: port in busy), \
                mock.patch.object(sp, "READY_TIMEOUT", ready_timeout), \
                mock.patch.object(sp.time, "sleep", side_effect=KeyboardInterrupt if stop else None):
            try:
                sp.main(list(argv))
                code = 0
            except SystemExit as e:
                code = e.code
        return code, commands

    UP_NPO = "docker compose up -d --no-deps mosquitto"
    UP = "docker compose up -d --no-deps orv-api rai-backend rai-web"
    STOP = ["docker compose stop orv-api rai-backend rai-web", "docker compose stop mosquitto"]
    EXPO = "node node_modules/expo/bin/cli start --go --lan --port 8081"
    READY = "All selected services are ready"

    def test_default_start_does_not_rebuild_and_installs_once(self):
        self.assertEqual(self.launch(), (0, [self.UP_NPO, self.UP, "npm ci", self.EXPO, *self.STOP]))
        self.assertIn(self.READY, self.out.getvalue())
        self.expo.terminate.assert_called_once()
        self.assertEqual(self.launch(), (0, [self.UP_NPO, self.UP, self.EXPO, *self.STOP]))
        self.assertIn("npm ci", self.launch(lock="lock 2")[1])

    def test_start_options(self):
        _, commands = self.launch("--build", "--expo-port", "8090")
        self.assertEqual(commands[:4], [
            self.UP_NPO, "docker compose up -d --no-deps --build --renew-anon-volumes orv-api rai-backend rai-web",
            "npm ci", self.EXPO.replace("8081", "8090")])
        _, commands = self.launch("--ppr")
        self.assertEqual(commands[1], "docker compose -f docker-compose.yml -f docker-compose.ppr.yml "
                                      "up -d --no-deps orv-api rai-backend rai-web")
        self.assertIn("MPI in ORV", self.out.getvalue())

    def test_no_mobile_runs_until_ctrl_c(self):
        # Without Ctrl+C the launcher must still be waiting after many polls.
        naps = mock.Mock(side_effect=[None] * 50 + [KeyboardInterrupt])
        with mock.patch.object(sp, "plan_services", return_value={}), mock.patch.object(sp, "wait_ready"), \
                mock.patch.object(sp.time, "sleep", naps), self.assertRaises(KeyboardInterrupt):
            sp.run_services(sp.parse_args(["--no-mobile"]), [], [])
        self.assertEqual(naps.call_count, 51)
        self.assertEqual(self.launch("--no-mobile"), (0, [self.UP_NPO, self.UP, *self.STOP]))

    def test_running_services_are_reused_and_not_stopped(self):
        self.assertEqual(self.launch("--no-mobile", running="mosquitto\norv-api\n"), (0, [
            "docker compose up -d --no-deps rai-backend rai-web", "docker compose stop rai-backend rai-web"]))
        self.assertRegex(self.out.getvalue(), "WARNING: These containers keep the configuration .* --ppr")
        self.assertIn("docker compose stop orv-api\n", self.out.getvalue())
        self.assertEqual(self.launch("--no-mobile", running="mosquitto orv-api rai-backend rai-web"), (0, []))

    def test_build_and_ppr_refuse_to_recreate_running_services(self):
        for option in ("--build", "--ppr"):
            with self.subTest(option=option):
                self.assertEqual(self.launch(option, running="rai-backend"), (1, []))
                self.assertIn("docker compose stop rai-backend", self.out.getvalue())

    DEMO = "docker compose -f docker-compose.yml -f docker-compose.demo.yml "
    UP_DEMO = DEMO + "up -d --no-deps --force-recreate demo-mongo orv-api rai-backend rai-web"
    SEED = DEMO + "exec -T rai-backend python -m scripts.seed_demo"
    STOP_DEMO = [DEMO + "stop demo-mongo orv-api rai-backend rai-web", STOP[1]]
    LOGIN = "test@test.com / testtest"

    def test_demo_seeds_before_it_reports_readiness(self):
        self.assertEqual(self.launch("--demo", "--no-mobile"),
                         (0, [self.UP_NPO, self.UP_DEMO, self.SEED, *self.STOP_DEMO]))
        output = self.out.getvalue()
        self.assertLess(output.index("seed_demo"), output.index(self.READY))
        self.assertLess(output.index(self.READY), output.index(self.LOGIN))
        self.launch("--no-mobile")
        self.assertNotIn(self.LOGIN, self.out.getvalue())

    def test_demo_with_ppr_and_expo_port(self):
        self.assertEqual(self.launch("--demo", "--ppr", "--expo-port", "8090"), (0, [
            self.UP_NPO, self.UP_DEMO.replace("-f docker-compose.demo.yml",
                                              "-f docker-compose.ppr.yml -f docker-compose.demo.yml"),
            "npm ci", self.SEED, self.EXPO.replace("8081", "8090"), *self.STOP_DEMO]))
        self.assertIn("[ OK ] MPI in ORV", self.out.getvalue())

    def test_failed_demo_start_is_cleaned_up(self):
        for options, commands in (({"fail": ["seed_demo"]}, [self.UP_NPO, self.UP_DEMO, self.SEED]),
                                  ({"failing_checks": ["RAI backend"]}, [self.UP_NPO, self.UP_DEMO])):
            with self.subTest(options=options):
                self.assertEqual(self.launch("--demo", "--no-mobile", **options), (1, [*commands, *self.STOP_DEMO]))
                self.assertNotIn(self.READY, self.out.getvalue())
                self.assertNotIn(self.LOGIN, self.out.getvalue())
                self.assertNotIn("Atlas", self.out.getvalue())

    def test_demo_and_normal_containers_are_not_mixed(self):
        for options, running, hint in (
            (["--demo"], "rai-backend", "docker compose stop rai-backend"),
            (["--demo"], "demo-mongo rai-backend", self.DEMO + "stop demo-mongo rai-backend"),
            ([], "demo-mongo rai-backend", self.DEMO + "stop demo-mongo rai-backend"),
        ):
            with self.subTest(options=options, running=running):
                self.assertEqual(self.launch(*options, running=running), (1, []))
                self.assertIn(f"Stop them first, in {self.root}: {hint}\n", self.out.getvalue())
        # The broker has no demo configuration.
        self.assertEqual(self.launch("--demo", "--no-mobile", running="mosquitto"),
                         (0, [self.UP_DEMO, self.SEED, self.STOP_DEMO[0]]))

    def test_demo_needs_no_backend_env(self):
        others = [name for name in sp.ENV_FILES if name != "RAI/backend/.env"]
        self.create(*others)
        sp.setup_envs(demo=True)
        sp.warn_loopback_endpoints()
        self.assertEqual(self.existing(), others)
        self.assert_kept(*others)

    def test_port_conflicts_start_nothing(self):
        self.assertEqual(self.launch(busy=[8081]), (1, []))
        self.assertIn("--expo-port", self.out.getvalue())
        self.assertEqual(self.launch(busy=[8001]), (1, []))
        self.assertIn("needed by orv-api", self.out.getvalue())
        # The ports of running services and an unused Expo port are no conflict.
        self.assertEqual(self.launch("--no-mobile", running="mosquitto orv-api rai-backend rai-web",
                                     busy=[1883, 5173, 8000, 8001, 8081, 9001])[0], 0)

    def test_partial_start_is_cleaned_up(self):
        self.assertEqual(self.launch(fail=["up -d --no-deps orv-api"]), (1, [self.UP_NPO, self.UP, *self.STOP]))
        self.assertEqual(self.launch(fail=["up -d --no-deps mosquitto"]), (1, [self.UP_NPO, self.STOP[1]]))
        self.assertEqual(self.launch(fail=["npm ci"]), (1, [self.UP_NPO, self.UP, "npm ci", *self.STOP]))
        self.assertNotIn(self.READY, self.out.getvalue())

    def test_unready_service_is_reported_and_cleaned_up(self):
        # The slow npm ci comes before the checks, so that their result is not outdated.
        self.assertEqual(self.launch(failing_checks=["RAI backend"]),
                         (1, [self.UP_NPO, self.UP, "npm ci", *self.STOP]))
        output = self.out.getvalue()
        self.assertIn("[ OK ] ORV API", output)
        self.assertIn("[FAIL] RAI backend: refused", output)
        self.assertIn("MONGO_URI", output)
        self.assertNotIn(self.READY, output)

    def test_service_that_stops_during_startup_is_no_success(self):
        for options in ([], ["--no-mobile"]):
            with self.subTest(options=options):
                code, commands = self.launch(*options, dying=["RAI backend"])
                self.assertEqual((code, commands[-2:]), (1, self.STOP))
                self.assertIn("[ OK ] RAI backend", self.out.getvalue())
                self.assertIn("[FAIL] RAI backend", self.out.getvalue())
                self.assertNotIn(self.READY, self.out.getvalue())

    def test_docker_checks_probe_the_real_services(self):
        with mock.patch.object(sp, "probe_http") as http, mock.patch.object(sp, "probe_mqtt") as mqtt, \
                mock.patch.object(sp, "probe_container") as container:
            checks = {name: probe for name, _, probe, _ in sp.docker_checks(ppr=False)}
            for name, probe, args in (
                ("MQTT broker", mqtt, ()),
                ("ORV API", http, ("http://127.0.0.1:8001/openapi.json",)),
                ("RAI backend", http, ("http://127.0.0.1:8000/health/db",)),
                ("Web app", http, ("http://127.0.0.1:5173/",)),
                ("Backend to ORV", container, ("rai-backend", "python", "-c", sp.BACKEND_TO_ORV)),
                ("Backend to MQTT", container, ("rai-backend", "python", "-c", sp.BACKEND_TO_MQTT)),
            ):
                with self.subTest(name=name):
                    probe.reset_mock(side_effect=True)
                    check = checks.pop(name)
                    check()
                    probe.assert_called_once_with(*args)
                    probe.side_effect = ValueError("down")
                    self.assertRaises(ValueError, check)
            self.assertEqual(checks, {})

    def test_expo_failures(self):
        everything = [self.UP_NPO, self.UP, "npm ci", self.EXPO, *self.STOP]
        self.assertEqual(self.launch(expo_exit=[1]), (1, everything))
        self.assertIn("stopped during startup (exit code 1)", self.out.getvalue())
        self.assertNotIn(self.READY, self.out.getvalue())
        self.assertEqual(self.launch(failing_checks=["Expo"], lock="2"), (1, everything))
        self.expo.terminate.assert_called_once()

    def test_expo_termination_after_startup(self):
        code, commands = self.launch(expo_exit=[*[None] * 20, 7], stop=False)
        self.assertEqual((code, commands[-2:]), (1, self.STOP))
        self.assertIn("stopped unexpectedly (exit code 7)", self.out.getvalue())
        self.expo.terminate.assert_not_called()
        code, commands = self.launch(expo_exit=[*[None] * 20, 0], stop=False)
        self.assertEqual((code, commands[-2:]), (0, self.STOP))

    def test_cleanup_continues_after_failures(self):
        code, commands = self.launch(fail=["stop orv-api"])
        self.assertEqual((code, commands[-2:]), (1, self.STOP))
        output = self.out.getvalue()
        self.assertIn("stop manually", output)
        self.assertNotIn("Everything started by this run has been stopped", output)

        for error in (OSError("denied"), KeyboardInterrupt()):
            process = mock.Mock(pid=1)
            process.poll.return_value = None
            process.terminate.side_effect = error
            self.run.reset_mock(side_effect=True)
            self.assertFalse(sp.stop_services([("NPO", ["mosquitto"])], [process]))
            self.run.assert_called_once()

    def test_expo_is_killed_if_it_ignores_terminate(self):
        process = mock.Mock(pid=1)
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired("expo", 10), 0]
        self.assertTrue(sp.stop_services([], [process]))
        process.kill.assert_called_once()

    def test_wait_ready_retries_until_the_deadline(self):
        clock = iter(range(1000))
        probe = mock.Mock(side_effect=[OSError("starting"), ValueError("HTTP 503"), "url"])
        with mock.patch.object(sp.time, "monotonic", side_effect=lambda: next(clock)), \
                mock.patch.object(sp.time, "sleep"), mock.patch.object(sp, "READY_TIMEOUT", 5):
            sp.wait_ready([("A", "health", probe, "hint")])
            self.assertEqual(probe.call_count, 3)
            probe.side_effect = OSError("down")
            with self.assertRaisesRegex(sp.StartupError, "within 5 seconds: A"):
                sp.wait_ready([("A", "health", probe, "hint")])
        self.assertLess(probe.call_count, 12)

    def test_container_probe_reports_the_reason(self):
        self.run.return_value = mock.Mock(returncode=1, stderr="Traceback\norv-api:8001: refused\n")
        with self.assertRaisesRegex(ValueError, "^orv-api:8001: refused$"):
            sp.probe_container("rai-backend", "true")
        self.run.side_effect = subprocess.TimeoutExpired("docker", 20)
        with self.assertRaisesRegex(ValueError, "no response"):
            sp.probe_container("rai-backend", "true")

    def test_failed_install_is_retried(self):
        mobile = self.root / sp.MOBILE_DIR
        mobile.mkdir(parents=True)
        (mobile / "package-lock.json").write_text("lock")
        self.run.side_effect = subprocess.CalledProcessError(1, "npm")
        for _ in range(2):
            with self.assertRaises(subprocess.CalledProcessError):
                sp.install_mobile_dependencies()

    def test_no_mobile_needs_neither_node_nor_mobile_env(self):
        self.create(*sp.ENV_FILES[:3])
        with mock.patch.object(sp, "find_executable", side_effect=lambda n: n if n == "docker" else None):
            sp.check_prerequisites(mobile=False)
        sp.setup_envs(mobile=False)
        self.assertEqual(self.existing(), sp.ENV_FILES[:3])

    def test_setup_starts_and_checks_nothing(self):
        self.create(*sp.ENV_FILES[1:])
        self.input.side_effect = [""]
        sp.main(["--setup"])
        self.assertEqual(self.existing(), sp.ENV_FILES)
        self.run.assert_not_called()

    def test_invalid_options_are_rejected(self):
        for argv in (["--expo-port", "0"], ["--expo-port", "65536"], ["--expo-port", "x"], ["--setup", "--build"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    sp.parse_args(argv)

    def test_windows_uses_cmd_launchers_without_a_shell(self):
        files = {"npm": "npm", "npm.cmd": "C:\\Program Files\\nodejs\\npm.cmd", "docker.exe": "docker.exe"}
        with mock.patch.object(sp.platform, "system", return_value="Windows"), \
                mock.patch.object(sp.shutil, "which", side_effect=files.get):
            sp.run_cmd(["npm", "ci"])
            self.assertEqual(self.run.call_args.args[0], [files["npm.cmd"], "ci"])
            self.assertFalse(self.run.call_args.kwargs.get("shell"))
            self.assertEqual(sp.find_executable("docker"), "docker.exe")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_new_env_files_are_private(self):
        old_umask = os.umask(0)
        self.addCleanup(os.umask, old_umask)
        sp.write_env("RAI/backend/.env", "A=1\n")
        self.assertEqual(stat.S_IMODE((self.root / "RAI/backend/.env").stat().st_mode), 0o600)

    def test_loopback_warning_keeps_values_private(self):
        path = self.root / "RAI/backend/.env"
        path.parent.mkdir(parents=True)
        for value, warned in (("http://127.0.0.1:8001", True), ('"http://localhost:8001/ppr"', True),
                              ("http://192.0.2.5:8001/ppr", False), ("http://localhost.example:8001", False)):
            with self.subTest(value=value):
                path.write_text(f"MONGO_URI=secret\n# ORV_API_URL=http://localhost\nORV_API_URL={value}\n")
                self.out.seek(0)
                self.out.truncate()
                sp.warn_loopback_endpoints()
                self.assertEqual("ORV_API_URL" in self.out.getvalue(), warned)
                self.assertNotIn("secret", self.out.getvalue())
        path.write_bytes("# geslo za račun\nORV_API_URL=http://localhost:8001\n".encode("cp1250"))
        self.out.truncate(0)
        sp.warn_loopback_endpoints()
        self.assertIn("ORV_API_URL", self.out.getvalue())


class ProbeTest(unittest.TestCase):
    """The probes against small local servers on free ports."""

    def serve(self, reply):
        """Answer each TCP connection with reply(request). Returns the port."""
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)

        def loop():
            while True:
                try:
                    connection, _ = server.accept()
                except OSError:
                    return
                with connection:
                    connection.sendall(reply(connection.recv(4096)))
        threading.Thread(target=loop, daemon=True).start()
        return server.getsockname()[1]

    def serve_http(self, status, body=""):
        return self.serve(lambda _: f"HTTP/1.0 {status} X\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())

    def test_http(self):
        url = f"http://127.0.0.1:{self.serve_http(200, 'packager-status:running')}/"
        self.assertEqual(sp.probe_http(url, "packager-status:running"), url)
        with self.assertRaisesRegex(ValueError, "unexpected response"):
            sp.probe_http(url, "something else")
        with self.assertRaisesRegex(ValueError, "HTTP 503"):
            sp.probe_http(f"http://127.0.0.1:{self.serve_http(503)}/")

    def test_dropped_connection_counts_as_not_ready(self):
        # Docker does this while the program in the container is not listening yet.
        url = f"http://127.0.0.1:{self.serve(lambda _: b'')}/"
        with mock.patch.object(sp, "READY_TIMEOUT", 0), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sp.StartupError):
                sp.wait_ready([("A", "", lambda: sp.probe_http(url), "")])

    def test_mqtt(self):
        connect = socket.create_connection
        for reply, ok in ((b"\x20\x02\x00\x00", True), (b"\x20\x02\x00\x05", False), (b"", False)):
            requests = []
            port = self.serve(lambda request: requests.append(request) or reply)
            with self.subTest(reply=reply), mock.patch.object(
                    sp.socket, "create_connection", lambda _, timeout: connect(("127.0.0.1", port), timeout)):
                if ok:
                    sp.probe_mqtt()
                else:
                    self.assertRaises((ValueError, OSError), sp.probe_mqtt)
            self.assertEqual(requests[0][1], len(requests[0]) - 2)  # The packet length field is correct.

    def test_port_in_use(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            self.assertTrue(sp.port_in_use(port))
        self.assertFalse(sp.port_in_use(port))

    def test_backend_scripts(self):
        def run(script, **env):
            return real_run([sys.executable, "-c", script], env=os.environ | {"NO_PROXY": "*"} | env,
                            capture_output=True, text=True, timeout=30)
        for status, code in ((405, 0), (404, 1)):
            port = self.serve_http(status)
            result = run(sp.BACKEND_TO_ORV, ORV_API_URL=f"http://127.0.0.1:{port}/ppr")
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertIn(f"127.0.0.1:{port}/ppr", result.stdout + result.stderr)
        self.assertEqual(run(sp.BACKEND_TO_MQTT, MQTT_BROKER_HOST="127.0.0.1", MQTT_PORT=str(port)).returncode, 0)
        result = run(sp.BACKEND_TO_MQTT, MQTT_BROKER_HOST="missing.invalid", MQTT_PORT="1883")
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing.invalid:1883", result.stderr)


class DockerIgnoreTest(unittest.TestCase):
    def test_images_that_copy_everything_exclude_env_files(self):
        # Fixed depths instead of "**", which would also search node_modules.
        dockerfiles = [path for depth in range(4) for path in REPO.glob("*/" * depth + "Dockerfile")]
        folders = {path.parent.relative_to(REPO).as_posix() for path in dockerfiles
                   if re.search(r"^(COPY|ADD)\s+(--\S+\s+)*\./?\s", path.read_text(encoding="utf-8"), re.M | re.I)}
        self.assertLessEqual({"ORV", "RAI/backend", "RAI/frontend/web"}, folders)
        for folder in folders:
            with self.subTest(folder=folder):
                ignore = REPO / folder / ".dockerignore"
                self.assertTrue(ignore.is_file(), "missing .dockerignore")
                rules = ignore.read_text(encoding="utf-8").splitlines()
                self.assertIn("**/.env*", rules)
                self.assertFalse([rule for rule in rules if rule.startswith("!") and ".env" in rule])


class NetworkConfigTest(unittest.TestCase):
    @unittest.skipUnless(real_which("docker"), "Docker is not installed")
    def test_compose_defaults_and_overrides(self):
        def config(backend_env, files=(), orv_env="", **shell):
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                shutil.copy(REPO / "docker-compose.yml", root)
                shutil.copy(REPO / "docker-compose.ppr.yml", root)
                shutil.copy(REPO / "docker-compose.demo.yml", root)
                (root / "RAI/backend").mkdir(parents=True)
                (root / "ORV").mkdir()
                (root / "ORV/.env").write_text(orv_env)
                shutil.copy(REPO / "RAI/backend/docker.env", root / "RAI/backend")
                if backend_env is not None:
                    (root / "RAI/backend/.env").write_text(backend_env)
                env = {k: v for k, v in os.environ.items() if k != "VITE_API_BASE_URL"} | shell
                result = real_run(["docker", "compose", *files, "config", "--format", "json"], cwd=root, env=env,
                                  capture_output=True, text=True, timeout=60, check=True)
            return json.loads(result.stdout)["services"]

        services = config("MONGO_URI=x\n")
        backend = services["rai-backend"]
        self.assertEqual(backend["environment"], {
            "MONGO_URI": "x", "ORV_API_URL": "http://orv-api:8001", "MQTT_BROKER_HOST": "host.docker.internal"})
        self.assertIn("host-gateway", str(backend["extra_hosts"]))
        self.assertIsNone(services["rai-web"]["environment"].get("VITE_API_BASE_URL"))

        services = config("ORV_API_URL=http://192.0.2.5:8001/ppr\nMQTT_BROKER_HOST=192.0.2.6\n",
                          VITE_API_BASE_URL="https://api.example")
        self.assertEqual(services["rai-backend"]["environment"], {
            "ORV_API_URL": "http://192.0.2.5:8001/ppr", "MQTT_BROKER_HOST": "192.0.2.6"})
        self.assertEqual(services["rai-web"]["environment"]["VITE_API_BASE_URL"], "https://api.example")
        self.assertEqual({name: [int(port["published"]) for port in service["ports"]]
                          for name, service in services.items()}, sp.SERVICES["."])

        services = config("ORV_API_URL=http://192.0.2.5:8001\nMQTT_BROKER_HOST=192.0.2.6\n",
                          files=["-f", "docker-compose.yml", "-f", "docker-compose.ppr.yml"],
                          orv_env="PPR_HOSTFILE=/hosts\nPPR_BINARY=/bin/x\nPPR_PROCESSES=2\n")
        self.assertEqual(services["rai-backend"]["environment"], {
            "ORV_API_URL": "http://orv-api:8001/ppr", "MQTT_BROKER_HOST": "192.0.2.6"})
        self.assertEqual(services["orv-api"]["environment"], {
            "PPR_HOSTFILE": "", "PPR_BINARY": "", "PPR_PROCESSES": "2"})

        demo = {"MONGO_URI": "mongodb://demo-mongo:27017", "DB_NAME": "gymmer_demo"}
        atlas = "MONGO_URI=mongodb+srv://u:p@atlas.example\nDB_NAME=gymmer\n"
        for backend_env, ppr, expected in (
            (None, False, {"ORV_API_URL": "http://orv-api:8001", "MQTT_BROKER_HOST": "host.docker.internal"}),
            (atlas + "ORV_API_URL=http://192.0.2.5:8001\nMQTT_BROKER_HOST=192.0.2.6\n", False,
             {"ORV_API_URL": "http://192.0.2.5:8001", "MQTT_BROKER_HOST": "192.0.2.6"}),
            (atlas, True, {"ORV_API_URL": "http://orv-api:8001/ppr", "MQTT_BROKER_HOST": "host.docker.internal"}),
        ):
            with self.subTest(backend_env=backend_env, ppr=ppr):
                services = config(backend_env, files=sp.compose(ppr=ppr, demo=True)[2:],
                                  MONGO_URI="mongodb+srv://shell.example", DB_NAME="gymmer")
                self.assertEqual(services["rai-backend"]["environment"], demo | expected)
                self.assertNotIn("ports", services[sp.DEMO_SERVICE])
                self.assertNotIn("network_mode", services[sp.DEMO_SERVICE])

    @unittest.skipUnless(real_which("node"), "Node.js is not installed")
    def test_web_api_url(self):
        source = (REPO / "RAI/frontend/web/src/config/api.js").read_text(encoding="utf-8")
        self.assertIn("import.meta.env", source)
        for configured, host, expected in (
            (None, "192.168.1.5", "http://192.168.1.5:8000"),
            (None, "localhost", "http://localhost:8000"),
            ("https://api.example/", "192.168.1.5", "https://api.example"),
        ):
            with self.subTest(configured=configured, host=host):
                env = json.dumps({"VITE_API_BASE_URL": configured} if configured else {})
                script = (f"const window = {{location: {{hostname: {json.dumps(host)}}}}};\n"
                          + source.replace("import.meta.env", f"({env})") + "\nconsole.log(API_BASE_URL);")
                result = real_run(["node", "--input-type=module"], input=script, capture_output=True,
                                  text=True, encoding="utf-8", timeout=30, check=True)
                self.assertEqual(result.stdout.strip(), expected)


if __name__ == "__main__":
    unittest.main()
