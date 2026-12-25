"""Offline native-window and frozen-entry contracts; no GUI, sockets or real keys."""
import builtins
import contextlib
import ctypes
import io
import posixpath
import re
import struct
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kit import __version__
from kit.app import __main__ as entry, desktop, server, worker, schedule
from kit.live import run, common, engine, config
from kit.resources import resource_path


class ClosingEvent:
    def __iadd__(self, callback):
        self.callback = callback
        return self


class DesktopTests(unittest.TestCase):
    def test_dispatch_run_argv_codes_and_no_gui(self):
        args = ["--config", "synthetic.ini", "--targets", "synthetic.json", "--once", "--dry-run"]
        for code in (0, 1, 3, 4):
            with patch.object(run, "main", return_value=code) as runner, patch.object(desktop, "main") as gui:
                self.assertEqual(entry.main(["--run-cli"] + args), code)
            runner.assert_called_once_with(args)
            gui.assert_not_called()
        with patch.object(run, "main", side_effect=SystemExit(4)), self.assertRaises(SystemExit) as error:
            entry.main(["--run-cli"] + args)
        self.assertEqual(error.exception.code, 4)

    def test_worker_schedule_and_browser_dispatch(self):
        for flag, module, args in (("--worker", worker, ["license", "binance_um", "", ""]),
                                   ("--schedule", schedule, ["--config", "synthetic.ini", "--mode", "paper"])):
            with patch.object(module, "main", return_value=3) as target:
                self.assertEqual(entry.main([flag] + args), 3)
            target.assert_called_once_with(args)
        with patch.object(sys, "frozen", False, create=True), patch.object(server, "main") as browser:
            entry.main([])
            browser.assert_called_once_with()
        with patch.object(sys, "frozen", True, create=True), patch.object(desktop, "main") as gui:
            entry.main([])
            entry.main(["--window"])
            self.assertEqual(gui.call_count, 2)

    @unittest.skipUnless(sys.platform == "win32", "Windows windowed child handles")
    def test_windowed_child_reattaches_inherited_output_pipe(self):
        import msvcrt
        import os
        kernel, output = Mock(), io.StringIO()
        for handle in (123, None, 0, ctypes.c_void_p(-1).value):
            kernel.GetStdHandle.return_value = handle
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "stdout", None), patch.object(sys, "stderr", None), patch.object(ctypes, "WinDLL", return_value=kernel), patch.object(msvcrt, "open_osfhandle", return_value=17) as attach, patch("builtins.open", return_value=output) as stream:
                entry.child_output()
                self.assertIs(sys.stdout, output)
                self.assertIs(sys.stderr, output)
                if handle == 123:
                    attach.assert_called_once_with(123, os.O_WRONLY)
                else:
                    attach.assert_not_called()
                stream.assert_called_once_with(17 if handle == 123 else os.devnull, "w", encoding="utf-8", errors="replace", buffering=1)

    def test_real_checkout_dispatch_exit_without_gui(self):
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "kit/app/__main__.py"), "--run-cli"],
                                cwd=ROOT, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--config", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_frozen_commands_keep_arguments_and_credentials_in_environment(self):
        ini = ROOT / "tests/synthetic.ini"
        with patch.object(sys, "frozen", True, create=True):
            for mode, suffix in (("paper", []), ("dry", ["--dry-run"]), ("live", ["--live"]), ("demo", ["--live"])):
                command = server.run_command(ini, mode)
                self.assertEqual(command, [sys.executable, "--run-cli", "--config", str(ini), "--targets",
                                           str(ini.with_name("targets.json")), "--once"] + suffix)
            child = Mock()
            env = {"KIT_BINANCE_UM_API_KEY": "synthetic-desktop-only"}
            with patch.object(server.subprocess, "Popen", return_value=child) as spawn:
                self.assertIs(server.spawn_run(ini, "paper", env), child)
                self.assertIs(spawn.call_args.kwargs["env"], env)
                self.assertNotIn("synthetic-desktop-only", str(spawn.call_args.args[0]))
            with patch.object(Path, "home", return_value=ROOT / "tests/synthetic-home"), patch.object(server, "KeyStore"):
                app = server.App()
            self.assertEqual(server.child_command("worker"), [sys.executable, "--worker"])
            result = types.SimpleNamespace(returncode=0, stdout='{"status":"missing"}')
            with patch.object(server.subprocess, "run", return_value=result) as read:
                app.worker("license", env=env)
                self.assertEqual(read.call_args.args[0], [sys.executable, "--worker", "license", "binance_um", "", ""])
                self.assertIs(read.call_args.kwargs["env"], env)
            self.assertIn("--schedule", app.schedule()["paper"]["windows"])

    def test_missing_webview_falls_back_once(self):
        original = builtins.__import__

        def importing(name, *args, **kwargs):
            if name == "webview":
                raise ModuleNotFoundError("synthetic missing webview")
            return original(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=importing), patch.object(server, "main", return_value=7) as browser, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(desktop.main(), 7)
        browser.assert_called_once_with()
        self.assertEqual(output.getvalue(), "pywebview is not installed; opening the local app in your browser.\n")

    def window_case(self, active=False, confirm=True, startup_error=False):
        app = types.SimpleNamespace(lock=threading.RLock(), active=active, closing=False,
                                    run_thread=Mock() if active else None)
        http, event, closed = Mock(), ClosingEvent(), ClosingEvent()
        window = Mock(events=types.SimpleNamespace(closing=event, closed=closed))
        window.create_confirmation_dialog.return_value = confirm
        webview = types.SimpleNamespace(settings={}, create_window=Mock(return_value=window), start=Mock())
        url = "http://127.0.0.1:43210/#t=synthetic-session"
        expected_close = not active or confirm

        def start(**kwargs):
            if startup_error:
                raise RuntimeError("synthetic renderer failure")
            self.assertEqual(event.callback(), expected_close)
            self.assertEqual(app.closing, expected_close)
            if active:
                self.assertEqual(app.run_thread.join.call_count, int(confirm))
                window.create_confirmation_dialog.assert_called_once()
            else:
                window.create_confirmation_dialog.assert_not_called()
            with patch.object(server, "serve") as serve:
                thread.call_args.kwargs["target"]()
                serve.assert_called_once_with(app, http)
                window.destroy.assert_called_once_with()
            closed.callback()

        webview.start.side_effect = start
        with patch.dict(sys.modules, {"webview": webview}), patch.object(server, "create_server", return_value=(app, http, url)), patch.object(desktop.threading, "Thread") as thread, patch.object(server.webbrowser, "open", side_effect=AssertionError("no browser")):
            if startup_error:
                with self.assertRaises(RuntimeError):
                    desktop.main()
            else:
                desktop.main()
            thread.return_value.start.assert_called_once_with()
            http.shutdown.assert_called_once_with()
            thread.return_value.join.assert_called_once_with()
            with patch.object(server, "serve") as serve:
                thread.call_args.kwargs["target"]()
                serve.assert_called_once_with(app, http)
                self.assertEqual(window.destroy.call_count, 0 if startup_error else 1)
        self.assertEqual(webview.settings["ALLOW_FILE_URLS"], False)
        self.assertEqual(webview.settings["OPEN_DEVTOOLS_IN_DEBUG"], False)
        webview.create_window.assert_called_once_with(
            "Noah Edge Crypto Futures Order Kit", url=url,
            width=1200, height=820, min_size=(1024, 700), js_api=None)
        self.assertEqual(webview.start.call_args.kwargs,
                         dict(debug=False, http_server=False, private_mode=True,
                              **({"gui": "edgechromium"} if sys.platform == "win32" else {})))

    def test_window_security_and_idle_close(self):
        self.window_case()

    def test_active_close_cancel_then_confirm_waits_for_collector(self):
        self.window_case(active=True, confirm=False)
        self.window_case(active=True, confirm=True)

    def test_renderer_failure_still_stops_server_and_waits_for_run(self):
        self.window_case(active=True, startup_error=True)

    def test_close_prevents_new_runs(self):
        with patch.object(Path, "home", return_value=ROOT / "tests/synthetic-home"), patch.object(server, "KeyStore"):
            app = server.App()
        app.closing = True
        with self.assertRaisesRegex(ValueError, "app is closing"), patch.object(app, "start_run", side_effect=AssertionError("no new run")):
            app.action("/api/run", {"mode": "live"})

    def test_resource_paths_source_and_meipass(self):
        paths = ["kit/app/static/" + name for name in ("index.html", "app.js", "app.css")]
        paths += ["kit/access/public_key.json", "kit/live/broker_ids.json", "kit/live/referral_ids.json", "kit/live/disclosure.txt"]
        for name in paths:
            self.assertEqual(resource_path(name), ROOT / name)
            self.assertTrue(resource_path(name).is_file())
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp)
            for name in paths:
                target = bundle / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / name).read_bytes())
            with patch.object(sys, "_MEIPASS", str(bundle), create=True):
                for name in paths:
                    self.assertEqual(resource_path(name), bundle / name)
                    self.assertEqual(resource_path(name).read_bytes(), (ROOT / name).read_bytes())
                self.assertEqual(common.broker_id("binance_um"), "")
                self.assertIn("Configured broker IDs:", engine.disclosure(config.Settings(), ""))

    def package_gaps(self, build_script):
        """Documents and pictures that a text inside the Windows package names, but that the package does not hold."""
        guides, top = (re.findall(r"'([^']+)'", names) for names in re.findall(r"foreach \(\$doc in @\(([^)]*)\)\)", build_script))
        inside = ({"docs/" + n for n in guides} | set(top) |  # the rest is what NoahEdgeKit.spec takes along
                  {p.relative_to(ROOT).as_posix() for folder in ("kit/app/static", "kit/live") for p in (ROOT / folder).iterdir()
                   if folder.endswith("static") or p.suffix in (".json", ".txt")})
        texts = {n for n in inside if n.endswith((".md", ".txt", ".html", ".js"))}
        gaps = []
        for name in sorted(texts):
            folder = "" if name.startswith("kit/") else name.rpartition("/")[0]
            for sentence in re.split(r"(?<=\.)\s+|\n\s*\n", (ROOT / name).read_text(encoding="utf-8")):
                for found in re.findall(r"[\w./-]*\w\.(?:md|txt|png|jpe?g|gif|svg|pdf)\b", sentence):
                    if found.endswith("LIVE_CONFIRM.txt") or found == "/favicon.svg":
                        continue  # written by the app; served by the app
                    places = {posixpath.normpath(posixpath.join(folder, found)), found}
                    marked = "in the source" in " ".join(sentence.split()).lower() and any((ROOT / p).is_file() for p in places)
                    if not places & inside and not marked:
                        gaps.append((name, found))
        return gaps

    def test_every_document_and_picture_named_in_the_package_is_in_it(self):
        script = (ROOT / "packaging/build_windows.ps1").read_text(encoding="utf-8")
        self.assertEqual(self.package_gaps(script), [])
        for left_out in ("'BASIS.md', ", "'RELEASE_VERIFY.md', ", ", 'images/window.png'"):
            self.assertEqual(script.count(left_out), 1)
            named = "docs/" + left_out.strip("', ")
            gaps = self.package_gaps(script.replace(left_out, ""))
            self.assertIn(("README.md", named), gaps)  # the check can fail
        for name in re.findall(r"'([^']+)'", re.search(r"@\((.*?)\)", script).group(1)):
            self.assertTrue((ROOT / "docs" / name).is_file(), name)

    def test_app_and_runner_need_no_added_packages(self):
        code = ("import sys; sys.path.insert(0, " + repr(str(ROOT)) + "); "
                "import kit.app, kit.app.server, kit.app.desktop, kit.app.worker, kit.app.schedule, kit.live.run; "
                "assert not any(n.split('.')[0] in {'numpy', 'pandas', 'lightgbm'} for n in sys.modules)")
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=ROOT,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_frozen_event_hash_binds_executable_and_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp)
            exe = bundle / "NoahEdgeKit.exe"
            exe.write_bytes(b"synthetic-executable-v1")
            resource = bundle / "kit/live/broker_ids.json"
            resource.parent.mkdir(parents=True)
            resource.write_text("{}")
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "_MEIPASS", str(bundle), create=True), patch.object(sys, "executable", str(exe)):
                first = engine.module_hash()
                exe.write_bytes(b"synthetic-executable-v2")
                second = engine.module_hash()
                resource.write_text('{"synthetic":true}')
                third = engine.module_hash()
            self.assertEqual(len(first), 64)
            self.assertEqual(len({first, second, third}), 3)

    def test_generated_icon_png_dimensions_and_crc(self):
        raw = (ROOT / "packaging/icon/NoahEdgeKit.ico").read_bytes()
        self.assertEqual(struct.unpack_from("<3H", raw), (0, 1, 4))
        for i, size in enumerate((16, 32, 48, 256)):
            w, h, colors, reserved, planes, bits, length, offset = struct.unpack_from("<4B2H2I", raw, 6 + 16 * i)
            self.assertEqual((w or 256, h or 256, planes, bits), (size, size, 1, 32))
            png = raw[offset:offset + length]
            self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack_from(">2I", png, 16), (size, size))
            pos = 8
            while pos < len(png):
                count = struct.unpack_from(">I", png, pos)[0]
                chunk = png[pos + 4:pos + 8 + count]
                self.assertEqual(zlib.crc32(chunk), struct.unpack_from(">I", png, pos + 8 + count)[0])
                pos += 12 + count
            self.assertEqual(pos, len(png))
        self.assertEqual(__version__, "1.1.4")


def main():
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(DesktopTests))
    print("Desktop offline: %d tests, %d failures, %d errors" %
          (result.testsRun, len(result.failures), len(result.errors)))
    assert result.wasSuccessful(), "Desktop offline suite failed"


if __name__ == "__main__":
    main()
