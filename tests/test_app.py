"""Offline local-app security and integration contracts. All credentials are synthetic."""
import contextlib
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from kit.app import keystore, schedule, server, worker
from kit.live import config
from kit.live.engine import Engine, Stop
from kit.live.common import Account, Instrument
from kit.live.keys import Credentials
from test_referral_gate import signed, TEST_KEY, HOLDER, UID, NOW

KEY = "synthetic-app-key-id-1234"
SECRET = "synthetic-app-secret/with+characters"


class FakeSocket:
    def __init__(self, raw):
        self.raw, self.sent = io.BytesIO(raw), bytearray()

    def makefile(self, *args):
        return self.raw

    def sendall(self, data):
        self.sent.extend(data)

    def settimeout(self, seconds):
        pass


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        for mock in (patch.object(Path, "home", return_value=self.home),
                     patch.object(tempfile, "tempdir", str(self.root)),
                     patch.object(keystore, "KIT_ROOT", self.root / "kit"),
                     patch.dict(os.environ, {"KIT_LICENSE_FILE": str(self.root / "license.json")}),
                     patch("socket.create_connection", side_effect=AssertionError("network forbidden"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.app = server.App()
        # No real local files, sockets, keys or external API calls are used.
        self.fake_server = types.SimpleNamespace(app=self.app, server_address=("127.0.0.1", 43123))

    def request(self, path="/api/output", method="GET", data=None, headers=None, body=None):
        hdr = {"Host": "127.0.0.1:43123", "X-Kit-Token": self.app.token}
        if method == "POST":
            hdr.update({"Origin": "http://127.0.0.1:43123", "Content-Type": "application/json"})
        hdr.update(headers or {})
        raw_body = json.dumps(data if data is not None else {}).encode() if body is None else body
        if method == "POST":
            hdr.setdefault("Content-Length", str(len(raw_body)))
        request = (method + " " + path + " HTTP/1.0\r\n" + "".join(k + ": " + v + "\r\n" for k, v in hdr.items() if v is not None) + "\r\n").encode()
        sock = FakeSocket(request + (raw_body if method == "POST" else b""))
        console = io.StringIO()
        with contextlib.redirect_stderr(console), contextlib.redirect_stdout(console):
            server.Handler(sock, ("127.0.0.1", 55555), self.fake_server)
        self.assertEqual(console.getvalue(), "")
        header, payload = bytes(sock.sent).split(b"\r\n\r\n", 1)
        lines = header.decode().split("\r\n")
        return int(lines[0].split()[1]), dict(line.split(": ", 1) for line in lines[1:]), payload

    def save_settings(self, **changes):
        values = json.loads(json.dumps(asdict(self.app.cfg), default=str))
        values["state_dir"] = str(self.root / "state")
        values.update(strategy="targets")  # the existing cases exercise My own targets; Basis has its own tests
        values.update(changes)
        return self.app.save_settings(values)

    def save_keys(self, slot="verify"):
        return self.app.store.save("binance_um", slot, KEY, SECRET)

    def targets(self, source="my-own-targets"):
        return dict(cut="2026-11-10T00:00:00Z", source=source, weights={"BTCUSDT": "0.05"})

    def reviewed(self, mode="live"):
        _, _, digests = server.review_files(self.app.ini)
        return dict(mode=mode, **digests, understand=True,
                    confirmation=server.app_confirmation(self.app.cfg, digests["settings_sha256"]))

    def test_token_and_host_on_every_api_method(self):
        self.assertEqual(len(bytes.fromhex(self.app.token)), 32)
        for method in ("GET", "POST", "HEAD", "OPTIONS"):
            for token in (None, "wrong", ""):
                self.assertEqual(self.request(method=method, headers={"X-Kit-Token": token})[0], 401)
        for host in (None, "evil.example:43123", "127.0.0.1", "127.0.0.1:1", "localhost:43123.evil", "[::1]:43123"):
            self.assertEqual(self.request("/", headers={"Host": host})[0], 403)
        for host in ("127.0.0.1:43123", "localhost:43123"):
            self.assertEqual(self.request(headers={"Host": host})[0], 200)
        for header, value, expected in (("Host", "127.0.0.1:43123\r\nHost: localhost:43123", 403),
                                        ("X-Kit-Token", self.app.token + "\r\nX-Kit-Token: " + self.app.token, 401)):
            self.assertEqual(self.request(headers={header: value})[0], expected)

    def test_origin_content_type_and_body_cap(self):
        for origin in (None, "null", "http://evil.example", "http://localhost:43123", "http://127.0.0.1:1"):
            self.assertEqual(self.request("/api/heartbeat", "POST", headers={"Origin": origin})[0], 403)
        for kind in (None, "text/plain", "application/x-www-form-urlencoded"):
            self.assertEqual(self.request("/api/heartbeat", "POST", headers={"Content-Type": kind})[0], 415)
        self.assertEqual(self.request("/api/heartbeat", "POST", headers={"Content-Type": "application/json; charset=utf-8"})[0], 200)
        self.assertEqual(self.request("/api/heartbeat", "POST", headers={"Host": "localhost:43123", "Origin": "http://localhost:43123"})[0], 200)
        for path in ("/api/license/import", "/api/keys/save"):
            self.assertEqual(self.request(path, "POST", headers={"Content-Length": str(server.BODY_LIMIT + 1)}, body=b"")[0], 413)
        for headers in ({"Content-Length": "-1"}, {"Content-Length": None}, {"Transfer-Encoding": "chunked"}):
            self.assertEqual(self.request("/api/heartbeat", "POST", headers=headers)[0], 400)
        self.assertEqual(self.request("/api/heartbeat", "POST", body=b'{"a":1,"a":2}')[0], 400)
        self.assertEqual(self.request("/api/heartbeat", "POST", body=b'{"a":NaN}')[0], 400)
        self.assertEqual(self.request("/api/heartbeat", "POST", body=b'{"a":"' + b"x" * (server.BODY_LIMIT - 8) + b'"}')[0], 200)

    def test_security_headers_on_static_success_and_errors(self):
        cases = [("/", "GET", {}), ("/app.js", "GET", {}), ("/app.css", "GET", {}),
                 ("/api/output", "GET", {}), ("/missing", "GET", {}),
                 ("/api/output", "GET", {"X-Kit-Token": None}),
                 ("/", "GET", {"Host": "evil"}),
                 ("/api/heartbeat", "POST", {"Origin": "null"})]
        for path, method, request_headers in cases:
            _, headers, _ = self.request(path, method, headers=request_headers)
            for name, value in server.SECURITY_HEADERS.items():
                self.assertEqual(headers[name], value)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(self.request("/../gate.py")[0], 404)
        self.assertEqual(self.request("/api/unknown", headers={"X-Kit-Token": None})[0], 401)

    def test_keys_never_returned_or_logged_and_delete(self):
        code, _, payload = self.request("/api/keys/save", "POST", dict(slot="verify", key=KEY, secret=SECRET))
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(payload), dict(saved=True, last4="1234"))
        self.assertNotIn(KEY.encode(), payload)
        self.assertNotIn(SECRET.encode(), payload)
        with patch.object(self.app, "license_status", return_value=dict(status="missing", expiry="", uid_count=0)):
            payload = self.request("/api/status")[2].decode()
        self.assertNotIn(KEY, payload)
        self.assertNotIn(SECRET, payload)
        self.assertFalse((ROOT / "keys").exists())
        self.request("/api/keys/delete", "POST", {"slot": "all"})
        self.assertFalse(self.app.store.path("binance_um", "verify").exists())
        with self.assertRaises(ValueError):
            self.app.store.path("../outside", "verify")
        with patch.object(keystore, "KIT_ROOT", self.home), self.assertRaises(ValueError):
            keystore.KeyStore()

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_dpapi_round_trip_current_user_and_ciphertext(self):
        self.save_keys()
        raw = self.app.store.path("binance_um", "verify").read_bytes()
        self.assertNotIn(KEY.encode(), raw)
        self.assertNotIn(SECRET.encode(), raw)
        loaded = self.app.store.load("binance_um", "verify")
        self.assertEqual((loaded.identity, loaded.signing), (KEY, SECRET))
        with self.assertRaises(OSError):
            keystore.dpapi(b"not-a-DPAPI-blob", True)

    @unittest.skipIf(os.name == "nt", "POSIX file-mode check")
    def test_posix_permissions_and_round_trip(self):
        self.save_keys()
        self.assertEqual(stat.S_IMODE(self.app.store.root.stat().st_mode), 0o700)
        path = self.app.store.path("binance_um", "verify")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(self.app.store.load("binance_um", "verify").signing, SECRET)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.app.store.load("binance_um", "verify")

    def local_worker(self, action, slot="", env=None):
        # Exercise the real gate signature implementation with a TEST-ONLY public key.
        with patch.dict(os.environ, env or {}, clear=False), patch.object(worker.gate, "PUBLIC_KEY", TEST_KEY):
            try:
                return worker.license_info(self.app.venue)
            except worker.gate.AccessError as error:
                return dict(error="refused", status=str(error))

    def test_license_import_bad_signature_refused_before_destination_write(self):
        item = signed()
        item["uids"].append("123")
        destination = server.App.license_path()
        with patch.object(self.app, "worker", side_effect=self.local_worker):
            code, _, payload = self.request("/api/license/import", "POST", {"license": item})
        self.assertEqual(code, 400)
        self.assertFalse(destination.exists())
        self.assertNotIn(HOLDER.encode(), payload)
        with patch.object(self.app, "worker", side_effect=self.local_worker):
            today = datetime.now(timezone.utc)  # the import runs on the real clock, so a fixed end date would expire
            result = self.app.import_license(signed(
                issued_utc=(today - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                expires_utc=(today + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.assertEqual(result["status"], "valid")
        self.assertEqual(result["uid_count"], 2)
        self.assertNotIn(HOLDER, str(result))
        self.assertTrue(destination.exists())
        before = destination.read_bytes()
        with patch.object(self.app, "worker", side_effect=self.local_worker), self.assertRaises(ValueError):
            self.app.import_license(item)
        self.assertEqual(destination.read_bytes(), before)
        with patch.object(self.app, "worker", side_effect=AssertionError("duplicate JSON refused before gate")), self.assertRaises(ValueError):
            self.app.import_license('{"v":1,"v":1}')

    def test_shared_config_validation_and_safe_paths(self):
        for changes in (dict(max_symbols=50), dict(max_clock_offset_ms=501), dict(max_order_usdt=0),
                        dict(cut_utc="24:00"), dict(max_gross_usdt="NaN"), dict(max_late_min=121),
                        dict(state_dir=str(self.app.store.root)), dict(host="evil.example"),
                        dict(state_dir="state\n[bad]")):
            with self.assertRaises(ValueError):
                self.save_settings(**changes)
        result = self.save_settings()
        self.assertEqual(config.load(result["path"]).max_symbols, 49)
        self.assertEqual(Path(self.app.cfg.state_dir), self.root / "state")
        self.assertEqual(Path(result["path"]).read_text(), result["ini"])
        with self.assertRaises(ValueError):
            self.app.action("/api/exchange", {"venue": "okx_swap"})

    def test_stop_reserved_destinations_refused_by_app_and_cli_without_changes(self):
        self.save_settings()
        self.app.targets(self.targets())
        self.save_keys()
        state = Path(self.app.cfg.state_dir)
        key = self.app.store.path("binance_um", "verify")
        before = {p: p.read_bytes() for p in (key, self.app.ini, self.app.ini.with_name("targets.json"))}
        cli = self.root / "custom-active.ini"
        forbidden = [self.app.store.root, key, key.with_name("future-key.bin"),
                     self.home / ".noahedge/locks", self.home / ".noahedge/locks/future.lock",
                     self.home / ".noahedge/license.json", server.App.license_path(),
                     self.app.ini, cli, cli.with_name("targets.json"), state,
                     state / "LIVE_CONFIRM.txt", state / "referral_ok.json",
                     state / "state_bybit_linear_live.json", state / "paper_binance_um.json",
                     state / "daily_binance_um_live.csv.part", state / "LOCK_binance_um_live",
                     state / ".app-future", state / ".write_future.json"]
        forbidden += [state / folder / "future/file" for folder in ("snapshots", "logs", "runs")]
        for destination in forbidden:
            with self.subTest(destination=destination):
                if destination != cli:
                    with self.assertRaisesRegex(ValueError, "STOP"):
                        self.save_settings(kill_switch_file=str(destination))
                text = "[live]\nstate_dir=%s\nkill_switch_file=%s\n" % (state, destination)
                with self.assertRaisesRegex(ValueError, "STOP"):
                    config.load(cli, text=text)
        for path, raw in before.items():
            self.assertEqual(path.read_bytes(), raw)
        eng = Engine.__new__(Engine)
        eng.cfg, eng.mode, eng.log = self.app.cfg, "live", Mock()
        eng.cfg.kill_switch_file = str(key)
        with self.assertRaisesRegex(Stop, "STOP"):
            eng.kill("order state unknown")
        self.assertEqual(key.read_bytes(), before[key])

    def test_stop_existing_non_stop_files_and_mode_suffixes_refused(self):
        self.save_settings()
        base = self.root / "custom-halt"
        for mode in ("live", "paper", "dry", "demo"):
            path = Path(str(base) + ("" if mode == "live" else "_" + mode))
            path.write_bytes(b"unrelated saved data\n")
            with self.subTest(mode=mode):
                with self.assertRaisesRegex(ValueError, "kit STOP"):
                    self.save_settings(kill_switch_file=str(base))
                with self.assertRaisesRegex(ValueError, "kit STOP"):
                    config.Settings(state_dir=str(self.root / "state"), kill_switch_file=str(base))
                self.assertEqual(path.read_bytes(), b"unrelated saved data\n")
            path.unlink()

    def test_legacy_windows_stop_contents_accepted_but_hard_links_refused(self):
        self.save_settings(kill_switch_file="")
        path = self.app.cfg.stop_file("live")
        path.write_bytes(b"order state unknown\r\n")
        self.assertEqual(config.load(self.app.ini).stop_file("live"), path)
        self.save_settings(kill_switch_file="")
        link = self.root / "hard-linked-stop"
        os.link(path, link)
        try:
            with self.assertRaisesRegex(ValueError, "kit STOP"):
                self.save_settings(kill_switch_file=str(link))
            self.assertEqual(path.read_bytes(), b"order state unknown\r\n")
        finally:
            link.unlink()

    def test_default_and_custom_kit_stop_files_remain_valid_and_are_preserved(self):
        for destination in ("", str(self.root / "halts/custom")):
            self.save_settings(kill_switch_file=destination)
            for mode in ("live", "paper", "dry", "demo"):
                eng = Engine.__new__(Engine)
                eng.cfg, eng.mode, eng.log = self.app.cfg, mode, Mock()
                path = eng.cfg.stop_file(mode)
                with self.assertRaisesRegex(Stop, "daily loss limit reached"):
                    eng.kill("daily loss limit reached")
                self.assertEqual(path.read_bytes(), b"daily loss limit reached\n")
                config.load(self.app.ini)
                with self.assertRaisesRegex(Stop, "order state unknown"):
                    eng.kill("order state unknown")
                self.assertEqual(path.read_bytes(), b"daily loss limit reached\n")
                with self.assertRaisesRegex(Stop, "kill switch present"):
                    eng.check_stop()

    def test_stop_write_cannot_overwrite_a_file_created_after_validation(self):
        self.save_settings(kill_switch_file="")
        eng = Engine.__new__(Engine)
        eng.cfg, eng.mode, eng.log = self.app.cfg, "live", Mock()
        path = eng.cfg.stop_file("live")
        validate = eng.cfg.validate_stop_paths

        def substitute():
            validate()
            path.write_bytes(b"new unrelated file")

        with patch.object(eng.cfg, "validate_stop_paths", side_effect=substitute):
            with self.assertRaisesRegex(Stop, "order state unknown"):
                eng.kill("order state unknown")
        self.assertEqual(path.read_bytes(), b"new unrelated file")

    def test_cli_stop_cannot_alias_custom_targets_or_key_file_before_access(self):
        from kit.live import run
        cfg = config.Settings(state_dir=str(self.root / "state"), kill_switch_file=str(self.root / "custom.json"))
        for field in ("targets", "keys_file"):
            args = types.SimpleNamespace(targets=None, keys_file=None)
            setattr(args, field, cfg.kill_switch_file)
            with self.subTest(field=field), patch.object(run, "authorize") as access:
                with self.assertRaisesRegex(ValueError, "STOP"):
                    run.execute(args, cfg)
                access.assert_not_called()

    def test_stop_resolved_links_into_reserved_folders_are_refused(self):
        self.save_settings()
        self.save_keys()
        state = Path(self.app.cfg.state_dir)
        destinations = [self.app.store.root, self.home / ".noahedge/locks", state / "snapshots"]
        for index, destination in enumerate(destinations):
            destination.mkdir(parents=True, exist_ok=True)
            link = self.root / ("linked-" + str(index))
            if os.name == "nt":
                # Junctions require no symlink privilege on Windows.
                result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(destination)],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
            else:
                link.symlink_to(destination, target_is_directory=True)
            try:
                base = link / "future"
                with self.assertRaisesRegex(ValueError, "STOP"):
                    self.save_settings(kill_switch_file=str(base))
                text = "[live]\nstate_dir=%s\nkill_switch_file=%s\n" % (state, base)
                with self.assertRaisesRegex(ValueError, "STOP"):
                    config.load(state / "app.ini", text=text)
            finally:
                if os.name == "nt":
                    link.rmdir()
                else:
                    link.unlink()

    def test_runner_hygiene_guard_detects_new_files_and_empty_folders(self):
        from run_all import check_tree, tree_entries
        before = tree_entries(self.root)
        check_tree(self.root, before)
        folder = self.root / "leaked-empty-folder"
        folder.mkdir()
        with self.assertRaisesRegex(AssertionError, "leaked-empty-folder"):
            check_tree(self.root, before)
        folder.rmdir()
        file = self.root / "leaked-file"
        file.write_text("synthetic")
        with self.assertRaisesRegex(AssertionError, "leaked-file"):
            check_tree(self.root, before)
        file.unlink()
        check_tree(self.root, before)

    def test_live_and_demo_confirmation_before_credentials_or_child(self):
        for mode, environment in (("live", "production"), ("demo", "demo")):
            self.save_settings(environment=environment)
            self.app.targets(self.targets())
            path = Path(self.app.cfg.state_dir) / "LIVE_CONFIRM.txt"
            for payload in ({"mode": mode}, {"mode": mode, "confirmation": self.app.cfg.confirmation(), "understand": False},
                            {"mode": mode, "confirmation": "wrong", "understand": True}):
                payload = dict(dict(self.reviewed(mode), confirmation="", understand=False), **payload)
                with patch.object(self.app, "environment", side_effect=AssertionError("must confirm first")), patch.object(subprocess, "Popen", side_effect=AssertionError("no child")):
                    with self.assertRaises(ValueError):
                        self.app.start_run(payload)
                self.assertFalse(path.exists())

    def test_child_credentials_environment_only_and_output_redaction(self):
        self.save_settings()
        self.app.targets(self.targets())
        self.save_keys("trading")
        stdout = io.StringIO(KEY + " " + SECRET + " " + quote(SECRET, safe="") + "\nDone\n")
        child = types.SimpleNamespace(stdout=stdout, wait=lambda: 0)
        with patch.object(subprocess, "Popen", return_value=child) as spawn, patch.object(server.threading, "Thread") as thread:
            self.app.start_run(self.reviewed())
            args, kwargs = spawn.call_args
            command = args[0]
            self.assertEqual(command[1:3], ["-I", "-B"])
            self.assertEqual(kwargs["cwd"], str(ROOT))
            self.assertNotIn(KEY, str(command))
            self.assertNotIn(SECRET, str(command))
            self.assertEqual(kwargs["env"]["KIT_BINANCE_UM_API_KEY"], KEY)
            self.assertEqual(kwargs["env"]["KIT_BINANCE_UM_API_SECRET"], SECRET)
            self.assertNotIn("KIT_BINANCE_UM_VERIFY_API_KEY", kwargs["env"])
            thread.assert_called_once()
        self.app.collect(child, [KEY, SECRET])
        self.assertNotIn(KEY, self.app.output)
        self.assertNotIn(SECRET, self.app.output)
        self.assertNotIn(quote(SECRET, safe=""), self.app.output)
        self.assertEqual(self.app.result["code"], 0)
        for path in (self.root / "state").rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY, path.read_text())
                self.assertNotIn(SECRET, path.read_text())

    def test_worker_environment_only_and_ambient_keys_removed(self):
        self.save_settings()
        self.save_keys()
        result = types.SimpleNamespace(returncode=0, stdout='{"uid":"123","warning":"read only"}')
        with patch.dict(os.environ, {"KIT_BYBIT_LINEAR_API_KEY": "ambient-value"}), patch.object(subprocess, "run", return_value=result) as run:
            payload = self.app.action("/api/connection", {"slot": "verify"})
        args, kwargs = run.call_args
        self.assertNotIn(KEY, str(args[0]))
        self.assertEqual(kwargs["env"]["KIT_BINANCE_UM_VERIFY_API_KEY"], KEY)
        self.assertNotIn("KIT_BYBIT_LINEAR_API_KEY", kwargs["env"])
        self.assertNotIn(KEY, str(payload))

    def test_targets_provenance_finite_weights_and_current_cut(self):
        self.save_settings()
        targets = self.targets("my-own-list")
        summary = self.app.targets(targets)
        saved = json.loads(self.app.ini.with_name("targets.json").read_text())
        self.assertEqual(saved["source"], "my-own-list")
        self.assertEqual(summary["gross"], "0.05")
        self.assertIn("unknown", summary)
        for weight in ("NaN", "Infinity", True, "1.1"):
            bad = self.targets()
            bad["weights"]["BTCUSDT"] = weight
            with self.assertRaises(ValueError):
                self.app.targets(bad)

    def test_history_counts_and_idle_active_run_quit_guard(self):
        self.save_settings()
        path = Path(self.app.cfg.state_dir) / "logs/2026-11-10_binance_um_paper.jsonl"
        path.parent.mkdir()
        events = [dict(event="start", mode="paper"), dict(event="order"), dict(event="skip"),
                  dict(event="request_failure"), dict(event="stop")]
        path.write_text("\n".join(json.dumps(e) for e in events))
        row = self.app.history()[0]
        self.assertEqual([row[k] for k in ("orders", "skips", "stops", "errors")], [1, 1, 1, 1])
        self.assertTrue(self.app.idle(self.app.last_heartbeat + 901))
        self.app.active = True
        self.assertFalse(self.app.idle(self.app.last_heartbeat + 9999))
        with self.assertRaises(ValueError):
            self.app.action("/api/quit", {})
        self.assertFalse(self.app.closing)

    def test_browser_quit_refuses_run_already_queued_on_the_action_lock(self):
        self.app.server = Mock()
        queued, shutdown = threading.Event(), threading.Event()
        self.app.server.shutdown.side_effect = shutdown.set
        responses = []
        lock = self.app.lock

        class ObservedLock:
            def __enter__(inner):
                if threading.current_thread() is thread:
                    queued.set()
                lock.acquire()

            def __exit__(inner, *args):
                lock.release()

        def run_request():
            responses.append(self.request("/api/run", "POST", {"mode": "live"}))

        thread = threading.Thread(target=run_request)
        self.app.lock = ObservedLock()
        with patch.object(self.app, "start_run") as start, patch.object(server, "spawn_run") as spawn:
            with self.app.lock:
                thread.start()
                self.assertTrue(queued.wait(5))
                self.assertEqual(self.app.action("/api/quit", {}), dict(quit=True))
                self.assertTrue(self.app.closing)
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertTrue(shutdown.wait(5))
            start.assert_not_called()
            spawn.assert_not_called()
        self.assertEqual(responses[0][0], 400)
        self.assertIn("app is closing", json.loads(responses[0][2])["error"])
        with self.assertRaisesRegex(ValueError, "app is closing"):
            self.app.start_run({"mode": "paper"})

    def test_idle_shutdown_checks_and_sets_closing_under_the_same_lock(self):
        http, stopped = Mock(), Mock()
        stopped.wait.side_effect = [False, True]
        self.app.last_heartbeat = 0

        def idle():
            self.assertTrue(self.app.lock._is_owned())
            return True

        with patch.object(self.app, "idle", side_effect=idle), patch.object(server.threading, "Event", return_value=stopped), patch.object(server.threading, "Thread") as thread:
            http.serve_forever.side_effect = lambda **kwargs: thread.call_args.kwargs["target"]()
            server.serve(self.app, http)
        self.assertTrue(self.app.closing)
        http.shutdown.assert_called_once_with()
        with patch.object(self.app, "start_run") as start:
            self.assertEqual(self.request("/api/run", "POST", {"mode": "paper"})[0], 400)
            start.assert_not_called()

    def test_idle_close_preserves_active_runs_and_fresh_heartbeats(self):
        self.app.active = True
        self.app.last_heartbeat = 0
        self.assertFalse(self.app.begin_close(idle=True))
        self.assertFalse(self.app.closing)
        self.app.server = Mock()
        with self.app.lock, self.assertRaisesRegex(ValueError, "run to finish"):
            self.app.action("/api/quit", {})
        self.app.server.shutdown.assert_not_called()
        self.assertFalse(self.app.closing)
        self.app.active = False
        self.app.action("/api/heartbeat", {})
        self.assertFalse(self.app.begin_close(idle=True))
        self.assertFalse(self.app.closing)

    def test_schedule_uses_saved_keys_without_creating_confirmation(self):
        self.save_settings()
        self.save_keys("trading")
        child = types.SimpleNamespace(stdout=io.StringIO(SECRET + "\n"), wait=lambda: 3)
        with patch.object(schedule, "spawn_run", return_value=child) as spawn, contextlib.redirect_stdout(io.StringIO()) as output:
            code = schedule.main(["--config", str(self.app.ini), "--mode", "dry"])
        self.assertEqual(code, 3)
        self.assertNotIn(SECRET, output.getvalue())
        self.assertFalse(Path(self.app.cfg.state_dir).joinpath("LIVE_CONFIRM.txt").exists())
        self.assertEqual(spawn.call_args[0][2]["KIT_BINANCE_UM_API_KEY"], KEY)
        # Live needs the confirmation the app wrote for these exact settings; without it nothing starts.
        with patch.object(schedule, "spawn_run") as spawn, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(schedule.main(["--config", str(self.app.ini), "--mode", "live"]), 1)
        spawn.assert_not_called()
        self.assertFalse(Path(self.app.cfg.state_dir).joinpath("LIVE_CONFIRM.txt").exists())

    def test_loopback_random_port_browser_fragment_and_shutdown(self):
        fake = types.SimpleNamespace(server_address=("127.0.0.1", 43210), serve_forever=lambda **kw: None,
                                     server_close=lambda: None)
        with patch.object(server, "LocalServer", return_value=fake) as bind, patch.object(server.webbrowser, "open", return_value=True) as browser, patch.object(server.threading, "Thread"), contextlib.redirect_stdout(io.StringIO()):
            server.main()
        self.assertEqual(bind.call_args[0][0], ("127.0.0.1", 0))
        url = browser.call_args[0][0]
        self.assertTrue(url.startswith("http://127.0.0.1:43210/#c="))
        self.assertEqual(len(bytes.fromhex(url.split("#c=")[1])), 16)  # a one-time code, never the 32-byte token
        self.assertNotIn("#t=", url)

    def test_real_worker_bootstrap_refuses_invalid_license_without_network(self):
        path = self.root / "invalid.json"
        path.write_text('{"sig":"invalid"}')
        env = server.clean_environment()
        env["KIT_LICENSE_FILE"] = str(path)
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "kit/app/worker.py"),
                                 "license", "binance_um", "", ""], cwd=str(ROOT), env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0)
        self.assertIn("error", json.loads(result.stdout))
        self.assertEqual(result.stderr, "")

    def test_connection_withdrawal_warning_and_demo_reads_no_account_number(self):
        cfg = self.app.cfg
        credentials = Credentials(KEY, SECRET)
        signer = types.SimpleNamespace(sign=lambda *a: ("", {}, ""))
        fake_http = types.SimpleNamespace(host="fapi.binance.com", request=lambda *a: {"enableWithdrawals": True})
        endpoint = (None, None, lambda *a: signer)
        with patch.object(worker.keys, "load", return_value=credentials), patch.object(worker.gate, "own_uid", return_value=(UID, None)), patch.object(worker.gate, "verify", return_value=True), patch.object(worker, "Transport", return_value=fake_http), patch.dict(worker.gate.UID_ENDPOINTS, {"binance_um": endpoint}):
            result = worker.connection(cfg, "trading")
        self.assertIn("WARNING", result["warning"])
        self.assertIn("withdrawal permission", result["warning"])
        self.assertEqual(result["account"], "verified")
        fake_adapter = types.SimpleNamespace(http=types.SimpleNamespace(sync=lambda *a: None),
                                             account=lambda: Account(config.number(1000), withdraw=None))
        with patch.object(worker.keys, "load", return_value=Credentials("synthetic-demo", "synthetic-demo-secret")) as load, patch.object(worker.gate, "own_uid", side_effect=AssertionError("license read")), patch.object(worker.run, "adapter", return_value=fake_adapter) as adapter:
            result = worker.connection(cfg, "demo")
        self.assertEqual([c.kwargs["environment"] for c in load.call_args_list], ["demo"])
        self.assertEqual(adapter.call_args[0][0].environment, "demo")
        self.assertNotIn("uid", result)
        self.assertIn("Demo needs no license", result["warning"])

    def test_practice_needs_no_license_and_no_real_account_key(self):
        self.assertEqual({m: server.SLOTS_FOR[m] for m in ("paper", "demo")}, dict(paper=(), demo=("demo",)))
        self.save_settings()
        self.app.targets(self.targets())
        with patch.object(server, "spawn_run") as spawn, patch.object(server.threading, "Thread"):
            self.app.start_run(self.reviewed("paper"))  # no key slot is saved here
        self.assertFalse([k for k in spawn.call_args[0][2] if k.startswith("KIT_") and "_API_" in k])
        self.app.active = False
        for mode in ("dry", "live"):
            with self.assertRaisesRegex(ValueError, "Save the trading key slot first"):
                self.app.start_run(self.reviewed(mode))
        js = (server.STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn('({paper: [], demo: ["demo"], dry: ["trading"], live: ["trading"]})', js)

    def test_unknown_target_preview_uses_shared_planner(self):
        self.save_settings()
        targets = self.targets()
        targets["weights"]["UNKNOWNUSDT"] = "0.01"
        self.app.targets(targets)
        instrument = Instrument("BTCUSDT", "BTC", "0.01", "0.01", "1000", "0.1")
        adapter = types.SimpleNamespace(instruments=lambda: {"BTCUSDT": instrument}, marks=lambda: {"BTCUSDT": config.number(100)})
        with patch.object(sys, "argv", ["worker", "targets", "binance_um", "", str(self.app.ini)]), patch.object(worker.gate, "verify", return_value=True), patch.object(worker.run, "adapter", return_value=adapter), contextlib.redirect_stdout(io.StringIO()) as output:
            worker.main()
        result = json.loads(output.getvalue())
        self.assertEqual(result["unknown"], ["UNKNOWNUSDT"])
        self.assertFalse(self.app.cfg.allow_partial_book)

    def test_nonzero_results_warn_and_heartbeat_deadline_is_preserved(self):
        original = self.app.last_heartbeat
        for code in (1, 3, 4):
            child = types.SimpleNamespace(stdout=io.StringIO("refused\n"), wait=lambda: code)
            self.app.collect(child, [])
            self.assertEqual(self.app.result["code"], code)
            self.assertIn("Nothing manages open positions", self.app.result["warning"])
            self.assertEqual(self.app.last_heartbeat, original)

    def test_duplicate_target_upload_does_not_replace_saved_file(self):
        self.save_settings()
        self.app.targets(self.targets())
        path = self.app.ini.with_name("targets.json")
        before = path.read_bytes()
        self.assertEqual(self.request("/api/targets", "POST", {"file": '{"cut":"a","cut":"b"}'})[0], 400)
        self.assertEqual(path.read_bytes(), before)

    def test_static_files_are_local_and_have_no_inline_code(self):
        from html.parser import HTMLParser

        class Inspect(HTMLParser):
            def handle_starttag(inner, tag, pairs):
                attrs = dict(pairs)
                self.assertFalse(any(k.startswith("on") or k == "style" for k in attrs))
                if tag in ("script", "link", "img", "iframe"):
                    url = attrs.get("src", attrs.get("href", ""))
                    self.assertTrue(url.startswith("/"), (tag, url))
                self.assertNotEqual(tag, "style")
        Inspect().feed((server.STATIC / "index.html").read_text())
        js = (server.STATIC / "app.js").read_text()
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("https://", js)
        self.assertIn('try { localStorage', js)

    def test_run_refuses_missing_or_stale_digests_before_credentials(self):
        self.save_settings()
        self.app.targets(self.targets())
        for mode in ("paper", "dry", "demo", "live"):
            payload = self.reviewed(mode)
            for field in ("settings_sha256", "targets_sha256"):
                for bad in (None, "0" * 64):
                    with patch.object(self.app, "environment", side_effect=AssertionError("no keys")), patch.object(server, "spawn_run") as spawn:
                        with self.assertRaisesRegex(ValueError, "changed"):
                            self.app.start_run(dict(payload, **{field: bad}))
                    spawn.assert_not_called()
        for filename in ("app.ini", "targets.json"):
            payload = self.reviewed("paper")
            path = self.app.ini.with_name(filename)
            before = path.read_bytes()
            path.write_bytes(before + b"\n")
            self.assertEqual(self.request("/api/run", "POST", payload)[0], 400)
            path.write_bytes(before)

    def test_non_confirmation_settings_change_requires_full_review(self):
        self.save_settings()
        self.app.targets(self.targets())
        old = self.reviewed()
        original = self.app.cfg.confirmation()
        self.save_settings(max_symbols=48, symbol_map={"BTCUSDT": "ETHUSDT"})
        self.assertEqual(original, self.app.cfg.confirmation())
        new = self.reviewed()
        self.assertNotEqual(old["settings_sha256"], new["settings_sha256"])
        self.assertNotEqual(old["confirmation"], new["confirmation"])
        with patch.object(self.app, "environment", side_effect=AssertionError("no keys")):
            with self.assertRaisesRegex(ValueError, "exact confirmation"):
                self.app.start_run(dict(new, confirmation=old["confirmation"]))

    def test_child_uses_immutable_exact_snapshot_after_editable_files_change(self):
        self.save_settings()
        self.app.targets(self.targets())
        reviewed = self.reviewed()
        expected = [self.app.ini.read_bytes(), self.app.ini.with_name("targets.json").read_bytes()]
        child = types.SimpleNamespace(stdout=io.StringIO(), wait=lambda: 0)

        def launch(ini, mode, env):
            self.app.ini.write_text("changed after validation")
            self.app.ini.with_name("targets.json").write_text("changed after validation")
            self.assertNotEqual(ini, self.app.ini)
            self.assertTrue(ini.is_relative_to(Path(self.app.cfg.state_dir) / "snapshots"))
            self.assertEqual([ini.read_bytes(), ini.with_name("targets.json").read_bytes()], expected)
            self.assertEqual(config.load(ini).max_symbols, 49)
            for path in (ini, ini.with_name("targets.json")):
                self.assertFalse(path.stat().st_mode & stat.S_IWUSR)
                if os.name == "nt":
                    with self.assertRaises(PermissionError):
                        path.write_bytes(b"overwrite must fail")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(ini.parent.stat().st_mode), 0o500)
            return child

        with patch.object(self.app, "environment", return_value=({}, [])), patch.object(server, "spawn_run", side_effect=launch), patch.object(server.threading, "Thread"):
            self.app.start_run(reviewed)
        self.app.collect(child, [])

    @unittest.skipUnless(os.name == "nt", "Windows snapshot DACL")
    def test_snapshot_directory_has_protected_user_dacl(self):
        import ctypes
        from ctypes import wintypes
        folder = self.root / "private-snapshot"
        server.private_directory(folder)
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        descriptor, sddl = ctypes.c_void_p(), wintypes.LPWSTR()
        self.assertEqual(advapi.GetNamedSecurityInfoW(str(folder), 1, 4, None, None, None, None, ctypes.byref(descriptor)), 0)
        try:
            self.assertTrue(advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, 4, ctypes.byref(sddl), None))
            try:
                text = sddl.value
                self.assertTrue(text.startswith("D:P"))
                for group in ("WD", "BU", "AU", "BA", "RC"):
                    self.assertNotIn(";;;" + group + ")", text)
            finally:
                kernel.LocalFree(sddl)
        finally:
            kernel.LocalFree(descriptor)
        (folder / "probe").write_text("synthetic")

    def test_status_digests_describe_the_exact_displayed_bytes(self):
        self.save_settings()
        self.app.targets(self.targets())
        with patch.object(self.app, "license_status", return_value={}):
            result = self.app.status()
        for raw, digest in (("ini_text", "settings_sha256"), ("targets_text", "targets_sha256")):
            self.assertEqual(hashlib.sha256(result[raw].encode()).hexdigest(), result[digest])
        self.assertIn(result["settings_sha256"], result["confirmation"])

    def test_running_mode_comes_from_server_until_collector_finishes(self):
        self.save_settings()
        self.app.targets(self.targets())
        child = types.SimpleNamespace(stdout=io.StringIO(), wait=lambda: 0)
        with patch.object(self.app, "environment", return_value=({}, [])), patch.object(server, "spawn_run", return_value=child), patch.object(server.threading, "Thread"):
            result = self.app.start_run(self.reviewed())
        self.assertEqual(result["running_mode"], "live")
        self.assertEqual(json.loads(self.request("/api/output")[2])["running_mode"], "live")
        for path in ("/api/run", "/api/settings", "/api/exchange"):
            self.assertEqual(self.request(path, "POST", dict(mode="paper"))[0], 400)
        with patch.object(self.app, "license_status", return_value={}):
            self.assertEqual(self.app.status()["running_mode"], "live")
        self.app.collect(child, [])
        self.assertIsNone(json.loads(self.request("/api/output")[2])["running_mode"])

    def test_history_sorts_start_times_across_modes_and_legacy_logs(self):
        self.save_settings()
        logs = Path(self.app.cfg.state_dir) / "logs"
        logs.mkdir()
        for name, events, modified in (
                ("z-paper.jsonl", [dict(event="start", mode="paper", started_utc="2026-11-10T01:00:00Z")], 1900000000),
                ("a-live.jsonl", [dict(event="start", mode="live", started_utc="2026-11-10T03:00:00Z"),
                                  dict(event="end", cut="2026-11-01T00:00:00Z"),
                                  dict(event="start", mode="dry", started_utc="2026-11-10T02:00:00+00:00")], 1),
                ("legacy.jsonl", [dict(event="start", mode="demo")], 2)):
            path = logs / name
            path.write_text("\n".join(json.dumps(e) for e in events))
            os.utime(path, (modified, modified))
        self.assertEqual([r["mode"] for r in self.app.history()], ["live", "dry", "paper", "demo"])
        with patch.object(self.app, "license_status", return_value={}):
            self.assertTrue(self.app.status()["last_run"].startswith("live:"))

    def test_handler_admission_happens_before_thread_creation_and_releases(self):
        http = server.LocalServer.__new__(server.LocalServer)
        http.handlers = threading.BoundedSemaphore(2)
        with patch.object(server.ThreadingHTTPServer, "process_request") as spawn, patch.object(http, "shutdown_request") as close:
            for number in range(3):
                http.process_request(number, ("127.0.0.1", number))
            self.assertEqual(spawn.call_count, 2)
            close.assert_called_once_with(2)
        with patch.object(server.ThreadingHTTPServer, "process_request_thread", side_effect=RuntimeError("failed handler")):
            with self.assertRaises(RuntimeError):
                http.process_request_thread(0, ("127.0.0.1", 0))
        with patch.object(server.ThreadingHTTPServer, "process_request", side_effect=RuntimeError("failed spawn")):
            with self.assertRaises(RuntimeError):
                http.process_request(3, ("127.0.0.1", 3))
        self.assertTrue(http.handlers.acquire(blocking=False))
        self.assertFalse(http.handlers.acquire(blocking=False))

    def test_absolute_deadline_covers_request_line_headers_and_body(self):
        # A slow client can make progress within every socket timeout; that never resets the timer.
        for stage in ("line", "headers", "body"):
            raw = ("POST /api/heartbeat HTTP/1.0\r\nHost: 127.0.0.1:43123\r\n"
                   "X-Kit-Token: " + self.app.token + "\r\nOrigin: http://127.0.0.1:43123\r\n"
                   "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}").encode()
            sock = FakeSocket(raw)
            sock.shutdown = unittest.mock.Mock()
            sock.settimeout = unittest.mock.Mock()

            class Trickle(io.BytesIO):
                lines = 0

                def expire(inner):
                    timer.call_args.args[1]()
                    sock.shutdown.assert_called_once_with(server.socket.SHUT_RDWR)
                    raise server.socket.timeout("absolute deadline")

                def readline(inner, *args):
                    inner.lines += 1
                    if (stage == "line" and inner.lines == 1 or
                            stage == "headers" and inner.lines == 3):
                        # Earlier request/header bytes were delivered without any inactivity timeout.
                        inner.expire()
                    return super().readline(*args)

                def read(inner, *args):
                    if stage == "body":
                        inner.expire()
                    return super().read(*args)

            sock.raw = Trickle(raw)
            with patch.object(server.threading, "Timer") as timer, patch.object(self.app, "action") as action:
                server.Handler(sock, ("127.0.0.1", 12345), self.fake_server)
            action.assert_not_called()
            sock.settimeout.assert_called_once_with(15)
            timer.assert_called_once()
            self.assertEqual(timer.call_args.args[0], server.REQUEST_DEADLINE)
            timer.return_value.start.assert_called_once_with()
            timer.return_value.cancel.assert_called_once_with()

    def test_polish_and_packaged_schedule_contracts(self):
        html = (server.STATIC / "index.html").read_text()
        js = (server.STATIC / "app.js").read_text()
        css = (server.STATIC / "app.css").read_text()
        self.assertIn("Noah Edge", html)
        self.assertNotIn("NoahEdge", html)
        self.assertIn("Crypto Futures Order Kit", html)
        self.assertIn('id="residency"', html.split('id="license"', 1)[1].split("</section>", 1)[0])  # the country sentence on the license screen
        self.assertIn('$("residency").textContent = state.residency', js)
        self.assertIn('id="request-country" required', html)
        self.assertIn('Country I live in: ', js)
        for kind in ("license", "targets"):
            self.assertIn("Choose " + kind + " file...", html)
            self.assertIn('id="' + kind + '-file" type="file"', html)
            self.assertIn('id="' + kind + '-filename"', html)
        self.assertIn(".file-picker:focus-within", css)
        self.assertIn(".sidebar-content{position:sticky", css)
        self.assertIn("min-height:100vh", css)
        self.assertIn('el.disabled = state.active', js)
        self.assertIn('el.value === state.running_mode', js)
        self.assertIn("LIVE - real orders in progress", js)
        self.assertIn('state.running_mode === "live" ? "red" : "amber"', js)
        self.assertNotIn("toUpperCase()", js)
        for path in ("/favicon.svg", "/favicon.ico"):
            code, headers, body = self.request(path)
            self.assertEqual(code, 200)
            self.assertTrue(headers["Content-Type"].startswith("image/svg+xml"))
            self.assertEqual(body, (ROOT / "packaging/icon/NoahEdgeKit.svg").read_bytes())
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(self.root / "NoahEdgeKit.exe")):
            command = self.app.schedule()["live"]["windows"]
            self.assertIn("NoahEdgeKit.exe --schedule", command)
            self.assertNotIn("python", command.lower())
        with patch.object(sys, "frozen", False, create=True):
            self.assertIn("kit", self.app.schedule()["paper"]["windows"])

    # ---- built-in Basis strategy
    def test_basis_is_the_default_on_binance_only_and_saved_in_the_settings(self):
        self.assertEqual(self.app.cfg.strategy, "basis")
        self.app.action("/api/exchange", {"venue": "bybit_linear"})
        self.assertEqual(self.app.cfg.strategy, "targets")
        self.app.action("/api/exchange", {"venue": "binance_um"})
        self.assertEqual(config.Settings().strategy, "targets")  # a settings file without the key keeps meaning targets
        self.save_settings(strategy="basis", allow_multi_assets_switch=True, paper_btc="0.5")
        loaded = config.load(self.app.ini)
        self.assertEqual((loaded.strategy, loaded.allow_multi_assets_switch, str(loaded.paper_btc)), ("basis", True, "0.5"))
        with self.assertRaises(ValueError):
            self.save_settings(strategy="other")
        with self.assertRaises(ValueError):
            self.save_settings(paper_eth="-1")

    def test_first_paper_run_with_everything_as_found_is_done(self):
        from kit.live import run
        from test_live_basis import BasisExchange
        self.assertEqual((str(self.app.cfg.paper_btc), str(self.app.cfg.paper_eth)), ("0.01", "0.1"))
        self.assertEqual((config.Settings().paper_btc, config.Settings().paper_eth), (0, 0))  # the command line keeps 0
        js = (server.STATIC / "app.js").read_text(encoding="utf-8")
        for key in ("paper_btc", "paper_eth"):
            self.assertIn("example, not a recommendation", js.split("    " + key + ": [", 1)[1].split("]", 1)[0])
        found = json.loads(json.dumps(asdict(self.app.cfg), default=str))

        def child(ini, mode, env, **basis):
            command = server.run_command(ini, mode, **basis)
            exchange, output = BasisExchange(), io.StringIO()
            _, venue = exchange.bind(self.root / "mock")
            with patch.object(run, "adapter", return_value=venue), contextlib.redirect_stdout(output):
                code = run.main(command[command.index("--config"):])
            self.assertEqual(exchange.placed, [])
            return types.SimpleNamespace(stdout=io.StringIO(output.getvalue()), wait=lambda: code)

        for changes, text in ((dict(paper_btc="0", paper_eth="0"), server.EXIT_TEXT[1]), ({}, "Done")):  # the first case is how it was before
            self.app.save_settings(dict(found, **changes))
            with patch.object(server, "spawn_run", side_effect=child):
                self.app.start_run(self.reviewed("paper"))
                self.app.run_thread.join()
            self.assertEqual(self.app.result["text"], text, self.app.output)

    def test_buttons_can_be_read_and_one_request_has_no_s(self):
        html = (server.STATIC / "index.html").read_text(encoding="utf-8")
        css = (server.STATIC / "app.css").read_text(encoding="utf-8")
        self.assertIn('<button id="left-drop" class="secondary">', html)  # the page's normal colours in light and dark
        self.assertIn("button.secondary{background:var(--surface);color:var(--text)", css)
        self.assertNotRegex(css, r"(?<!button)\.danger\b")  # red text only on a plain button, never on the green or the red one
        self.assertIn("button.danger.secondary{color:var(--red)}", css)
        self.assertEqual([server.plural(n, "request") for n in (0, 1, 2)], ["0 requests", "1 request", "2 requests"])

    def test_suggested_limits_are_read_from_the_run_output(self):
        from kit.live import basis
        from kit.live.config import number as D
        text = basis.limits_text({"BTCUSDT": D("0.1"), "ETHUSDT": D("1.5")}, {"BTCUSDT": D(20000), "ETHUSDT": D(1000)})
        self.assertIn("max_gross_usdt >= 5300, max_order_usdt >= 400, max_orders_per_run >= 11", text)
        self.assertEqual(server.suggested_limits("noise\nBasis refused: x. " + text + "\n"),
                         dict(max_gross_usdt="5300", max_order_usdt="400", max_orders_per_run="11"))
        self.assertIsNone(server.suggested_limits("binance_um dry: preflight passed"))
        self.assertIsNone(server.suggested_limits(""))
        # the endpoint data: output carries the suggestion; the page only fills fields, it never saves
        self.app.output = text
        self.assertEqual(server.suggested_limits(self.app.output)["max_gross_usdt"], "5300")
        js = (server.ROOT / "kit/app/static/app.js").read_text(encoding="utf-8")
        self.assertIn("Use these limits", (server.ROOT / "kit/app/static/index.html").read_text(encoding="utf-8"))
        self.assertNotIn('api("settings", Object.assign({}, lastLimits', js)

    def test_basis_commands(self):
        ini = self.root / "x" / "app.ini"
        base = server.child_command("run-cli") + ["--config", str(ini)]
        self.assertEqual(server.run_command(ini, "live", strategy="basis"), base + ["--basis", "--once", "--live"])
        self.assertEqual(server.run_command(ini, "paper", strategy="basis"), base + ["--basis", "--once"])
        self.assertEqual(server.run_command(ini, "dry", strategy="basis", close=True, switch_off=True),
                         base + ["--close-hedge", "--switch-multi-assets-off", "--once", "--dry-run"])
        self.assertEqual(server.run_command(ini, "demo", strategy="basis", close=True), base + ["--close-hedge", "--once", "--live"])
        self.assertEqual(server.run_command(ini, "paper"), base + ["--targets", str(ini.with_name("targets.json")), "--once"])

    def start(self, payload):
        with patch.object(self.app, "environment", return_value=({}, [])), patch.object(server, "spawn_run") as spawn, \
                patch.object(server.threading, "Thread"):
            self.app.start_run(payload)
        return spawn

    def test_basis_run_needs_no_targets_and_close_needs_the_same_confirmation(self):
        self.save_settings(strategy="basis")
        self.assertFalse(self.app.ini.with_name("targets.json").exists())
        spawn = self.start(self.reviewed("paper"))
        self.assertEqual(spawn.call_args.kwargs, dict(strategy="basis", close=False, switch_off=False))
        self.app.active = False
        closing = self.reviewed("live")
        spawn = self.start(dict(closing, action="close", switch_off=True, confirmation=closing["confirmation"] + " switch_off=on"))
        self.assertEqual(spawn.call_args.kwargs, dict(strategy="basis", close=True, switch_off=True))
        self.app.active = False
        with patch.object(self.app, "environment", side_effect=AssertionError("no keys")), patch.object(server, "spawn_run") as spawn:
            with self.assertRaisesRegex(ValueError, "Type the exact confirmation"):
                self.app.start_run(dict(self.reviewed("live"), action="close", confirmation="wrong"))
            with self.assertRaisesRegex(ValueError, "Basis: Close hedge"):
                self.app.start_run(dict(self.reviewed("paper"), action="close"))
        spawn.assert_not_called()

    def test_basis_is_refused_on_bybit_and_targets_runs_are_unchanged(self):
        self.app.action("/api/exchange", {"venue": "bybit_linear"})
        self.save_settings(venue="bybit_linear", strategy="basis")
        with patch.object(self.app, "environment", side_effect=AssertionError("no keys")), patch.object(server, "spawn_run") as spawn:
            with self.assertRaisesRegex(ValueError, "Basis: not available yet on this exchange"):
                self.app.start_run(self.reviewed("paper"))
        spawn.assert_not_called()
        self.app.action("/api/exchange", {"venue": "binance_um"})
        self.save_settings(strategy="targets")
        self.app.targets(self.targets())
        spawn = self.start(self.reviewed("paper"))
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.kwargs, {})

    def test_changing_the_switch_permission_changes_the_confirmation_line(self):
        self.save_settings(strategy="basis")
        off = server.app_confirmation(self.app.cfg, "0" * 64)
        self.save_settings(strategy="basis", allow_multi_assets_switch=True)
        self.assertEqual(server.app_confirmation(self.app.cfg, "0" * 64).replace(" allow_multi_assets_switch=on", ""), off)
        self.assertIn(" allow_multi_assets_switch=on", server.app_confirmation(self.app.cfg, "0" * 64))

    def test_schedule_runs_basis_when_the_settings_say_so(self):
        self.save_settings(strategy="basis")
        self.save_keys("trading")
        child = types.SimpleNamespace(stdout=io.StringIO(""), wait=lambda: 0)
        with patch.object(schedule, "spawn_run", return_value=child) as spawn, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(schedule.main(["--config", str(self.app.ini), "--mode", "dry"]), 0)
        self.assertEqual(spawn.call_args.kwargs, dict(strategy="basis"))

    # ---- the box for an order without a final result
    def demo_box(self, **changes):
        from live_mock import CUT, MockExchange
        self.save_settings(environment="demo", **changes)
        self.app.targets(dict(cut=CUT, source="own", weights={"ETHUSDT": "0.05"}))
        self.save_keys("demo")
        return MockExchange("binance_um")

    def click(self, ex, **extra):
        """A real start_run; its child is the same command line, run in this process against the mock exchange."""
        from kit.live import run
        from kit.live.http import Transport
        build = run.adapter

        def adapter(cfg, credentials=None, transport=None):
            return build(cfg, credentials, Transport(cfg.venue, cfg.environment, cfg.host, send=ex.send, now=lambda: ex.t,
                                                     monotonic=lambda: ex.t, sleep=ex.sleep))

        def spawn(ini, mode, env, **flags):
            command, out = server.run_command(ini, mode, **flags), io.StringIO()
            with patch.object(run, "adapter", adapter), patch.dict(os.environ, env), contextlib.redirect_stdout(out):
                code = run.main(command[command.index("--config"):])
            return types.SimpleNamespace(stdout=io.StringIO(out.getvalue()), wait=lambda: code)

        with patch.object(server, "spawn_run", side_effect=spawn):
            self.app.start_run(dict(self.reviewed("demo"), **extra))
        self.app.run_thread.join(20)
        return self.app.result["code"]

    def box(self):
        return self.app.status()["left_open"]["demo"]

    def test_box_filled_order_without_an_answer_is_not_sent_twice(self):
        ex = self.demo_box()
        self.assertIsNone(self.box())
        ex.faults, ex.lookup_fails = ["after_timeout"], True
        self.assertEqual(self.click(ex), 1)
        self.assertIn("No answer came from the exchange", self.app.result["headline"])
        order = self.box()["order"]
        self.assertEqual(set(order), {"symbol", "side", "quantity", "client_id"})
        self.assertEqual((order["symbol"], order["side"]), ("ETHUSDT", "BUY"))
        self.assertEqual(self.click(ex), 1)  # the normal button still refuses
        ex.lookup_fails = False
        self.assertEqual(self.click(ex, resume=True), 0, self.app.output)
        self.assertEqual(len(ex.placed), 1)
        self.assertIsNone(self.box())
        self.assertFalse(self.app.cfg.stop_file("demo").exists())
        with self.assertRaisesRegex(ValueError, "no order or run is left open"):
            self.click(ex, resume=True)

    def test_box_sends_no_order_before_the_positions_are_read_again(self):
        from live_mock import CUT, D
        ex = self.demo_box()
        self.app.targets(dict(cut=CUT, source="own", weights={"ETHUSDT": "0.05", "BTCUSDT": "0.05"}))
        ex.faults, ex.lookup_fails = ["after_timeout"], True
        self.assertEqual(self.click(ex), 1)
        self.assertEqual(len(ex.placed), 1)
        done = ex.placed[0]["symbol"]
        other = "BTCUSDT" if done == "ETHUSDT" else "ETHUSDT"
        ex.positions[other] = D("0.2")  # done by hand on the exchange's screen while the kit was stopped
        ex.lookup_fails, before = False, len(ex.requests)
        self.assertEqual(self.click(ex, resume=True), 0, self.app.output)
        seen = [(r["method"], r["path"]) for r in ex.requests[before:]]
        sent = next(i for i, (method, _) in enumerate(seen) if method == "POST")
        asked, read = seen.index(("GET", "/fapi/v1/order")), seen.index(("GET", "/fapi/v3/positionRisk"))
        self.assertLess(asked, read)  # first the open question, then the positions, only then an order
        self.assertLess(read, sent)
        self.assertEqual((ex.placed[1]["symbol"], D(ex.placed[1]["quantity"])), (other, D("0.3")))  # 0.5 wanted, 0.2 is there
        self.assertEqual((len(ex.placed), ex.positions[done], ex.positions[other]), (2, D("0.5"), D("0.5")))

    def test_box_order_that_never_arrived_is_placed_once(self):
        ex = self.demo_box()
        ex.faults = ["before_timeout"]
        self.assertEqual(self.click(ex), 1)
        self.assertEqual(self.click(ex, resume=True), 1)  # the exchange does not know the order: stops again
        self.assertEqual(self.app.cfg.stop_file("demo").read_text().strip(), server.UNKNOWN_ORDER)
        number = self.box()["order"]["client_id"]
        for wrong in ("", "K", number + "0", True):
            with self.assertRaisesRegex(ValueError, "Type the order's own number"):
                self.click(ex, clear_order=wrong)
        with self.assertRaisesRegex(ValueError, "Type the order's own number"):
            self.click(ex, clear_order=number, resume=True)
        sent = len(ex.requests)
        self.assertEqual(self.click(ex, clear_order=number), 0, self.app.output)
        self.assertIn("no order is sent", self.app.result["headline"])
        self.assertEqual((len(ex.requests), ex.placed), (sent, []))
        self.assertIsNone(self.box()["order"])  # the STOP is still there, so the box stays
        self.assertEqual(self.click(ex, resume=True), 0, self.app.output)
        self.assertEqual(len(ex.placed), 1)
        self.assertIsNone(self.box())

    def test_box_never_removes_another_stop(self):
        ex = self.demo_box()
        ex.faults, ex.lookup_fails = ["after_timeout"], True
        self.click(ex)
        stop = self.app.cfg.stop_file("demo")
        for reason in ("daily loss limit reached", "manual stop"):
            stop.write_text(reason + "\n")
            code, _, payload = self.request("/api/run", "POST", dict(self.reviewed("demo"), resume=True))
            self.assertEqual(code, 400)
            self.assertIn(reason, json.loads(payload)["error"])
            self.assertEqual(stop.read_text(), reason + "\n")
        self.assertFalse(self.app.active)
        self.assertEqual(len(ex.placed), 1)

    def test_box_keeps_the_checks_and_the_lock_of_a_normal_start(self):
        ex = self.demo_box()
        ex.faults, ex.lookup_fails = ["after_timeout"], True
        self.click(ex)
        ex.lookup_fails = False
        stop, number = self.app.cfg.stop_file("demo"), self.box()["order"]["client_id"]
        for button in (dict(resume=True), dict(clear_order=number)):
            for bad in (dict(settings_sha256="0" * 64), dict(targets_sha256="0" * 64), dict(confirmation="wrong"), dict(understand=False)):
                with self.assertRaises(ValueError):
                    self.click(ex, **dict(button, **bad))
            self.assertTrue(stop.exists())
        lock = Path(self.app.cfg.state_dir) / "LOCK_binance_um_demo"
        lock.write_text("")
        for button in (dict(clear_order=number), dict(resume=True)):
            self.assertEqual(self.click(ex, **button), 1)
            self.assertEqual(self.app.result["headline"], "account run lock present")
            self.assertEqual(self.box()["order"]["client_id"], number)
        lock.unlink()
        self.assertEqual(self.click(ex, resume=True), 0, self.app.output)
        self.assertEqual(len(ex.placed), 1)

    def test_box_covers_a_run_that_stopped_in_the_middle(self):
        from live_mock import CUT
        ex = self.demo_box(max_orders_per_run="1")
        self.app.targets(dict(cut=CUT, source="own", weights={"ETHUSDT": "0.05", "BTCUSDT": "0.05"}))
        self.assertEqual(self.click(ex), 1)
        self.assertEqual(self.box(), dict(order=None, close=False))
        self.assertEqual(self.click(ex), 1)
        self.assertIn("unfinished runs require --resume", self.app.result["headline"])
        self.assertEqual(self.click(ex, resume=True), 0, self.app.output)
        self.assertEqual(len({p["symbol"] for p in ex.placed}), 2)
        self.assertEqual(len(ex.placed), 2)
        self.assertIsNone(self.box())

    def test_box_goes_on_with_close_hedge_and_calls_only_existing_options(self):
        self.save_settings(strategy="basis", environment="demo")
        folder = Path(self.app.cfg.state_dir)
        server.atomic(folder / "state_binance_um_demo.json",
                      dict(pending=dict(symbol="BTCUSDT", side="BUY", quantity="0.01", client_id="KCLOSE", price=None)))
        (folder / "logs").mkdir()
        (folder / "logs/x.jsonl").write_text(json.dumps(dict(event="start", mode="demo", strategy="basis", close_hedge=True)) + "\n")
        self.assertTrue(self.box()["close"])
        ini = self.root / "x" / "app.ini"
        base = server.child_command("run-cli") + ["--config", str(ini)]
        self.assertEqual(server.run_command(ini, "demo", strategy="basis", close=True, resume=True),
                         base + ["--close-hedge", "--once", "--resume", "--live"])
        self.assertEqual(server.run_command(ini, "live", strategy="basis", clear="KCLOSE"),
                         base + ["--clear-pending", "KCLOSE", "--confirm-venue-checked", "--once", "--live"])
        js, html = ((server.STATIC / name).read_text(encoding="utf-8") for name in ("app.js", "index.html"))
        import re
        self.assertFalse({i for i in re.findall(r'\$\("([\w-]+)"\)', js) if 'id="%s"' % i not in html and not i.startswith("cfg-")})
        self.assertIn("One order has no final result", js)
        self.assertIn("Look at your positions and your order list on the exchange's screen first.", html)

    # ---- findings from the 2026-11-11 trial and security review
    def test_session_code_is_swapped_for_the_token_exactly_once(self):
        code = self.app.code
        self.assertEqual(len(bytes.fromhex(code)), 16)
        self.assertNotEqual(code, self.app.token)
        none = {"X-Kit-Token": None}
        self.assertEqual(self.request("/api/session", "POST", dict(code="wrong"), headers=none)[0], 400)
        self.assertEqual(self.request("/api/session", "POST", dict(code=code), headers={"Origin": "http://evil.example", **none})[0], 403)
        status, _, payload = self.request("/api/session", "POST", dict(code=code), headers=none)
        self.assertEqual((status, json.loads(payload)), (200, dict(token=self.app.token)))
        self.assertEqual(self.request("/api/session", "POST", dict(code=code), headers=none)[0], 400)  # used up
        self.assertEqual(self.request("/api/output", headers=none)[0], 401)  # nothing else is open without the token

    def test_loopback_listener_cannot_be_shared_with_another_socket(self):
        import socket
        app, http, url = server.create_server()
        try:
            self.assertIn("/#c=", url)
            port = http.server_address[1]
            other = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.addCleanup(other.close)
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with self.assertRaises(OSError):
                other.bind(("127.0.0.1", port))
        finally:
            http.server_close()

    def test_listing_keys_does_not_decrypt_them(self):
        self.save_keys("verify")
        with patch.object(keystore.KeyStore, "load", side_effect=AssertionError("listing must not decrypt a key")):
            self.assertEqual(self.app.store.status("binance_um", "verify"), dict(saved=True, last4="1234"))
        note = self.app.store.note_path("binance_um", "verify")
        self.assertNotIn(KEY, note.read_text())
        note.unlink()  # keys saved by an older version: decrypted once, then the note exists
        self.assertEqual(self.app.store.status("binance_um", "verify"), dict(saved=True, last4="1234"))
        self.assertTrue(note.exists())
        self.app.store.delete("binance_um", "verify")
        self.assertFalse(note.exists())

    def test_stop_button_writes_the_kit_stop_file_for_the_active_run(self):
        self.save_settings(strategy="basis")
        with self.assertRaisesRegex(ValueError, "not active"):
            self.app.action("/api/stop", {})
        self.start(self.reviewed("live"))
        self.assertTrue(self.app.active)
        self.assertEqual(self.app.action("/api/stop", {}), dict(stopped=True))
        stop = self.app.run_cfg.stop_file("live")
        self.assertEqual(stop.read_text(), "manual stop\n")
        self.app.action("/api/stop", {})  # a second click keeps the file
        with self.assertRaises(ValueError):
            self.app.action("/api/settings", {})  # everything else still waits for the run
        self.app.active = False
        self.save_settings(strategy="basis")  # the kit's own STOP content never blocks saving settings
        self.assertTrue(stop.is_file())

    def test_production_settings_cannot_turn_the_withdrawal_rail_off_in_the_app(self):
        with self.assertRaisesRegex(ValueError, "withdrawal rail"):
            self.save_settings(refuse_withdraw_permission=False)
        self.save_settings(environment="demo", refuse_withdraw_permission=False)  # Demo keys cannot withdraw
        self.assertFalse(self.app.cfg.refuse_withdraw_permission)

    def test_bad_state_folder_gets_a_message_that_names_the_field(self):
        values = json.loads(json.dumps(asdict(self.app.cfg), default=str))
        values["state_dir"] = "state\x01folder"
        status, _, payload = self.request("/api/settings", "POST", values)
        self.assertEqual(status, 400)
        self.assertIn("State folder", json.loads(payload)["error"])
        self.assertNotIn("check the entered values", json.loads(payload)["error"])

    def test_the_app_remembers_the_last_state_folder_for_each_exchange(self):
        custom = self.root / "demo-state"
        self.save_settings(state_dir=str(custom), environment="demo")
        fresh = server.App()  # a new session, as after closing and reopening the app
        fresh.action("/api/exchange", {"venue": "binance_um"})
        self.assertEqual(Path(fresh.cfg.state_dir), custom.resolve())
        self.assertEqual(fresh.cfg.environment, "demo")
        self.assertEqual(fresh.ini, custom.resolve() / "app.ini")

    def test_license_check_runs_once_until_the_file_changes(self):
        path = self.root / "license.json"
        path.write_text("{}")
        answer = dict(status="valid", expiry="2027-01-01T00:00:00Z", uid_count=1)
        with patch.object(self.app, "worker", return_value=answer) as worker_call:
            self.app.license_status()
            self.app.license_status()
            self.assertEqual(worker_call.call_count, 1)
            self.app.account_status["trading"] = "verified"
            self.assertIn("covered by your license", self.app.license_status()["account"])
            path.write_text('{"changed":1}')
            self.app.license_status()
            self.assertEqual(worker_call.call_count, 2)

    def test_license_cache_never_outlives_the_license(self):
        path = self.root / "license.json"
        path.write_text("{}")
        soon = (datetime.now(timezone.utc) + timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with patch.object(self.app, "worker", return_value=dict(status="valid", expiry=soon, uid_count=1)):
            self.app.license_status()
        self.assertLessEqual(self.app.license_cache[3], 30)
        past = (datetime.now(timezone.utc) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.app.license_cache = None
        with patch.object(self.app, "worker", return_value=dict(status="valid", expiry=past, uid_count=1)) as w:
            self.app.license_status()
            self.app.license_status()
        self.assertEqual(w.call_count, 2)  # an answer past its expiry is never served from the cache

    def test_confirmation_file_binds_the_reviewed_settings_for_scheduled_runs(self):
        self.save_settings(strategy="basis")
        self.save_keys("trading")
        self.start(self.reviewed("live"))
        cfg, ini = self.app.cfg, self.app.ini
        path = Path(cfg.state_dir) / "LIVE_CONFIRM.txt"
        digest = hashlib.sha256(ini.read_bytes()).hexdigest()
        self.assertEqual(path.read_text().splitlines(), [cfg.confirmation(), "settings_sha256=" + digest])
        self.app.active = False
        child = types.SimpleNamespace(stdout=io.StringIO(""), wait=lambda: 0)
        with patch.object(schedule, "spawn_run", return_value=child) as spawn, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(schedule.main(["--config", str(ini), "--mode", "live"]), 0)
            spawn.assert_called_once()
            spawn.reset_mock()
            self.save_settings(strategy="basis", max_symbols=20)  # a setting the one-line confirmation does not show
            self.assertEqual(schedule.main(["--config", str(ini), "--mode", "live"]), 1)
            spawn.assert_not_called()
            self.assertIn("Settings changed since the last reviewed", output.getvalue())
            # a hand-written one-line file (the old format) is refused too
            path.write_text(cfg.confirmation() + "\n")
            self.assertEqual(schedule.main(["--config", str(ini), "--mode", "live"]), 1)
            spawn.assert_not_called()

    def test_confirmation_line_covers_strategy_and_partial_book(self):
        base = config.Settings().confirmation()
        self.assertIn(" strategy=targets allow_partial_book=off", base)
        self.assertNotEqual(base, config.Settings(strategy="basis").confirmation())
        self.assertNotEqual(base, config.Settings(allow_partial_book=True).confirmation())

    def test_close_with_switch_off_needs_switch_off_in_the_typed_line(self):
        self.save_settings(strategy="basis")
        base = self.reviewed("live")
        with patch.object(self.app, "environment", side_effect=AssertionError("no keys")), patch.object(server, "spawn_run") as spawn:
            with self.assertRaisesRegex(ValueError, "Type the exact confirmation"):
                self.app.start_run(dict(base, action="close", switch_off=True))
            spawn.assert_not_called()
        spawn = self.start(dict(base, action="close", switch_off=True, confirmation=base["confirmation"] + " switch_off=on"))
        self.assertTrue(spawn.call_args.kwargs["switch_off"])

    def test_position_warning_only_when_an_order_may_exist(self):
        self.save_settings(strategy="basis")

        def finish(events, mode, code=1):
            self.app.active = False
            self.start(self.reviewed(mode))
            logs = Path(self.app.run_cfg.state_dir) / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).isoformat()
            (logs / (mode + ".jsonl")).write_text("\n".join(json.dumps(e) for e in
                [dict(event="start", mode=mode, started_utc=stamp, strategy="basis")] + events))
            self.app.collect(types.SimpleNamespace(stdout=io.StringIO("noise\nBasis refused: the reason\n"), wait=lambda: code), [])
            return self.app.result

        refused = finish([dict(event="stop")], "live")
        self.assertEqual(refused["warning"], "")
        self.assertIn("before it sent any order", refused["note"])
        self.assertEqual(refused["headline"], "Basis refused: the reason")
        sent = finish([dict(event="order"), dict(event="stop")], "live")
        self.assertIn("Nothing manages open positions", sent["warning"])
        self.assertEqual(finish([], "dry")["warning"], "")
        self.assertEqual(finish([dict(event="stop")], "live", code=0)["warning"], "")

    def test_the_license_expiry_notice_is_shown_once_in_the_run_output(self):
        line = "License expires: 2026-11-23T00:00:00Z (UTC)\n"
        self.app.collect(types.SimpleNamespace(stdout=io.StringIO(line + line + "done\n"), wait=lambda: 0), [])
        self.assertEqual(self.app.output.count("License expires"), 1)
        self.assertEqual(self.app.result["headline"], "done")

    def test_history_tells_open_close_and_refused_runs_apart(self):
        self.save_settings(strategy="basis")
        logs = Path(self.app.cfg.state_dir) / "logs"
        logs.mkdir()
        events = [dict(event="start", mode="demo", strategy="basis", started_utc="2026-11-10T01:00:00Z"),
                  dict(event="plan", close_hedge=True), dict(event="order"), dict(event="end", close_hedge=True, orders_sent=1),
                  dict(event="start", mode="demo", strategy="basis", started_utc="2026-11-10T02:00:00Z"),
                  dict(event="stop"),
                  dict(event="start", mode="demo", strategy="basis", started_utc="2026-11-10T03:00:00Z"),
                  dict(event="plan"), dict(event="order"), dict(event="end", orders_sent=4),
                  dict(event="start", mode="demo", strategy="basis", close_hedge=True, started_utc="2026-11-10T04:00:00Z"),
                  dict(event="stop")]
        (logs / "a.jsonl").write_text("\n".join(json.dumps(e) for e in events))
        rows = {r["started"]: (r["type"], r["result"]) for r in self.app.history()}
        self.assertEqual(sorted(rows.values(), key=str), sorted([
            ("Close hedge", "Finished"), ("Open hedge", "Refused or stopped before any order"), ("Open hedge", "Finished"),
            ("Close hedge", "Refused or stopped before any order")], key=str))

    def test_window_start_failure_shows_one_fixed_sentence(self):
        from kit.app import __main__ as entry
        output = io.StringIO()
        with patch.dict(sys.modules, {"kit.app.desktop": None}), patch.object(sys, "platform", "linux"), \
                contextlib.redirect_stdout(output):
            self.assertEqual(entry.main(["--window"]), 1)
        self.assertEqual(output.getvalue().strip(), entry.START_FAILED)

    def test_connection_flags_transfer_permissions_and_open_ip_keys(self):
        cfg = self.app.cfg
        signer = types.SimpleNamespace(sign=lambda *a: ("", {}, ""))
        endpoint = (None, None, lambda *a: signer)
        for answer, expect in (
                ({"enableWithdrawals": False, "enableInternalTransfer": True}, "WARNING"),
                ({"enableWithdrawals": False, "permitsUniversalTransfer": True}, "WARNING"),
                ({"enableWithdrawals": False, "enableInternalTransfer": False, "ipRestrict": False}, "not limited to your IP"),
                ({"enableWithdrawals": False, "enableInternalTransfer": False, "ipRestrict": True}, "")):
            fake_http = types.SimpleNamespace(host="fapi.binance.com", request=lambda *a, answer=answer: answer)
            with patch.object(worker.keys, "load", return_value=Credentials(KEY, "synthetic-app-signing-text")), patch.object(worker.gate, "own_uid", return_value=(UID, None)), patch.object(worker.gate, "verify", return_value=True), patch.object(worker, "Transport", return_value=fake_http), patch.dict(worker.gate.UID_ENDPOINTS, {"binance_um": endpoint}):
                result = worker.connection(cfg, "trading")
            self.assertTrue(expect in result["warning"] if expect else "WARNING" not in result["warning"] and "IP" not in result["warning"], (answer, result["warning"]))

    def test_page_contracts_for_the_trial_findings(self):
        html = (server.STATIC / "index.html").read_text(encoding="utf-8")
        js = (server.STATIC / "app.js").read_text(encoding="utf-8")
        for needed in ("stop-button", "run-reason", "run-error", "targets-card", "disclosure-box", "close-line-note", "active-setup"):
            self.assertIn('id="' + needed + '"', html)
        for needed in ("Still working on the previous step", "clearRunScreen", "pendingLimits", "switch_off=on", "/api/session",
                       "Click again within 5 seconds", "Test failed: "):
            self.assertIn(needed, js)
        self.assertNotIn("Minimum limits", js)
        self.assertNotIn("[SCREENSHOT", (ROOT / "docs/USER_GUIDE.md").read_text(encoding="utf-8"))


def main():
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(AppTests))
    print("App offline: %d tests, %d failures, %d errors, %d skipped" %
          (result.testsRun, len(result.failures), len(result.errors), len(result.skipped)))
    assert result.wasSuccessful(), "App offline suite failed"


if __name__ == "__main__":
    main()
