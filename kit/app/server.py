"""Loopback-only HTTP app. All mutations require token, Host, Origin and JSON checks."""
import configparser
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from dataclasses import asdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from kit import gate, __version__
from kit.resources import resource_path
from kit.live import config
from kit.live.common import atomic, read_json, symbol_ok
from kit.live.engine import parse_cut
from kit.live.run import current_cut
from .keystore import KeyStore, VENUES, SLOTS

ROOT = config.ROOT
STATIC = resource_path("kit/app/static")
BODY_LIMIT = 1 << 20
HANDLER_LIMIT = 8
REQUEST_DEADLINE = 20
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
SECURITY_HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
EXIT_TEXT = {0: "Done", 1: "Refused or stopped; see STOP and logs", 3: "Not allowed", 4: "Could not verify"}
SLOTS_FOR = {"paper": (), "demo": ("demo",), "dry": ("trading",), "live": ("trading",)}  # saved keys a run needs
UNKNOWN_ORDER = "order state unknown"  # the STOP reason of kit/live/engine.py unknown()
CLEARING = "Clearing the record of this order only; no order is sent. Next: look again, then go on with the other button.\n"
POSITION_WARNING = "Nothing manages open positions until this is fixed. Check the account yourself in the exchange app or website."


def plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def clean_environment():
    # Do not inherit ambient exchange credentials or accidentally mix slots.
    return {k: v for k, v in os.environ.items() if not (k.startswith("KIT_") and "_API_" in k)}


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".app-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def private_directory(path):
    """Create with an owner-only DACL on Windows, mode 700 on POSIX."""
    if os.name != "nt":
        path.mkdir(mode=0o700)
        return
    import ctypes
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]

    class Group(ctypes.Structure):
        _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]

    class Groups(ctypes.Structure):
        _fields_ = [("count", wintypes.DWORD), ("groups", Group * 1)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    convert.restype = wintypes.BOOL
    create = kernel.CreateDirectoryW
    create.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
    create.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                         wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    token, size, sid = wintypes.HANDLE(), wintypes.DWORD(), wintypes.LPWSTR()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        info = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 1, info, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not advapi.ConvertSidToStringSidW(ctypes.cast(info, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.byref(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            sddl = "D:P(A;OICI;FA;;;" + sid.value + ")"
        finally:
            kernel.LocalFree(sid)
        # Restricted Windows tokens also need their own logon SID, never a broad group grant.
        advapi.GetTokenInformation(token, 2, None, 0, ctypes.byref(size))
        info = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 2, info, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        groups = ctypes.cast(ctypes.addressof(info) + Groups.groups.offset, ctypes.POINTER(Group))
        for index in range(ctypes.cast(info, ctypes.POINTER(wintypes.DWORD))[0]):
            if groups[index].attributes & 0xC0000000 != 0xC0000000:
                continue
            if not advapi.ConvertSidToStringSidW(groups[index].sid, ctypes.byref(sid)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                sddl += "(A;OICI;FA;;;" + sid.value + ")"
            finally:
                kernel.LocalFree(sid)
    finally:
        kernel.CloseHandle(token)
    descriptor = ctypes.c_void_p()
    if not convert(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        if not create(str(path), ctypes.byref(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree(descriptor)


def review_files(ini):
    settings = ini.read_bytes() if ini else b""
    target = ini.with_name("targets.json") if ini else None
    targets = target.read_bytes() if target and target.exists() else b""
    digests = dict(settings_sha256=hashlib.sha256(settings).hexdigest() if settings else "",
                   targets_sha256=hashlib.sha256(targets).hexdigest() if targets else "")
    return settings, targets, digests


def app_confirmation(cfg, digest, switch_off=False):
    return cfg.confirmation() + " settings_sha256=" + digest + (" switch_off=on" if switch_off else "")


def confirm_file_text(cfg, digest):
    """LIVE_CONFIRM.txt: line 1 is what the engine compares; line 2 binds the reviewed settings for scheduled runs."""
    return cfg.confirmation() + "\nsettings_sha256=" + digest + "\n"


def run_snapshot(ini, reviewed):
    settings, targets, digests = review_files(ini)
    cfg = config.load(ini, text=settings.decode("utf-8")) if settings else None
    # Basis (the built-in strategy) has no targets file; every other run needs one.
    if not settings or (not targets and cfg.strategy != "basis") or any(reviewed.get(k) != v for k, v in digests.items()):
        raise ValueError("Settings or targets changed; open Run, review both files and confirm again")
    parent = Path(cfg.state_dir) / "snapshots"
    parent.mkdir(parents=True, exist_ok=True)
    folder = parent / secrets.token_hex(16)
    private_directory(folder)
    for name, raw in (("app.ini", settings), ("targets.json", targets)):
        if not raw:
            continue
        path = folder / name
        with path.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(0o400)
    folder.chmod(0o500)
    if asdict(config.load(folder / "app.ini")) != asdict(cfg):
        raise ValueError("Settings paths must be absolute; save settings again before running")
    return folder / "app.ini", cfg, digests


def child_command(kind):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--" + kind]
    path = ROOT / ("kit/live/run.py" if kind == "run-cli" else "kit/app/" + kind + ".py")
    return [sys.executable, "-I", "-B", "-u", str(path)]


LIMITS_RE = re.compile(r"max_gross_usdt >= (\d+), max_order_usdt >= (\d+), max_orders_per_run >= (\d+)")


def suggested_limits(output):
    """The minimum rail values the Basis run printed for this hedge (kit/live/basis.py limits_text), or None."""
    found = LIMITS_RE.findall(output or "")
    return dict(zip(("max_gross_usdt", "max_order_usdt", "max_orders_per_run"), found[-1])) if found else None


def run_command(ini, mode, strategy="targets", close=False, switch_off=False, resume=False, clear=""):
    command = child_command("run-cli") + ["--config", str(ini)]
    if clear:
        command += ["--clear-pending", clear, "--confirm-venue-checked"]
    elif strategy == "basis":
        command += ["--close-hedge"] + (["--switch-multi-assets-off"] if switch_off else []) if close else ["--basis"]
    else:
        command += ["--targets", str(ini.with_name("targets.json"))]
    command.append("--once")
    if resume:
        command.append("--resume")
    if mode in ("live", "demo"):
        command.append("--live")
    elif mode == "dry":
        command.append("--dry-run")
    return command


def spawn_run(ini, mode, env, **basis):
    return subprocess.Popen(run_command(ini, mode, **basis), cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))


def ini_text(values):
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    defaults = config.Settings()
    if not isinstance(values, dict) or set(values) != set(asdict(defaults)):
        raise ValueError("Supply every displayed setting; unknown settings are refused")
    raw = {}
    for key, value in values.items():
        if key == "symbol_map":
            if not isinstance(value, dict) or any(not symbol_ok(k) or not symbol_ok(v) for k, v in value.items()):
                raise ValueError("Symbol mappings must map valid symbol names to symbol names")
            continue
        if isinstance(value, (list, tuple)) and key == "exclude_symbols":
            value = ",".join(value)
        elif isinstance(value, bool):
            value = "on" if value else "off"
        elif value is None:
            value = ""
        elif not isinstance(value, (str, int, float)):
            raise ValueError("Invalid setting value")
        value = str(value)
        if "\n" in value or "\r" in value or "\x00" in value:
            raise ValueError("Settings must be single-line values")
        raw[key] = value
    parser["live"] = raw
    parser["symbol_map"] = values["symbol_map"]
    out = io.StringIO()
    parser.write(out)
    return out.getvalue()


class App:
    def __init__(self):
        self.token = secrets.token_hex(32)
        self.code = os.urandom(16).hex()  # one-time code in the launch URL; it is swapped for the token once
        self.store = KeyStore()
        self.venue = "binance_um"
        self.cfg = self.defaults(self.venue)
        self.ini = None
        self.lock = threading.RLock()
        self.last_heartbeat = time.monotonic()
        self.active = False
        self.running_mode = None
        self.closing = False
        self.run_thread = None
        self.output = ""
        self.result = None
        self.server = None
        self.account_status = {}
        self.run_cfg = None
        self.run_started = 0.0
        self.license_cache = None

    def defaults(self, venue):
        # Basis is the default strategy where it exists (Binance USD-M); other exchanges run your own targets.
        # The example amounts let a first Paper run show something; the command line keeps 0.
        return config.Settings(venue=venue, state_dir=str(Path.home() / ".noahedge" / "state" / venue),
                               **(dict(strategy="basis", paper_btc="0.01", paper_eth="0.1") if venue == "binance_um" else {}))

    @staticmethod
    def left_open(cfg, mode, rows):
        """What the last run of this mode left open: an order without a final result, or a run that did not finish."""
        state = read_json(Path(cfg.state_dir) / ("state_%s_%s.json" % (cfg.venue, mode)), {})
        pending, stop = state.get("pending"), cfg.stop_file(mode)
        unknown = stop.is_file() and stop.read_text(encoding="utf-8").strip() == UNKNOWN_ORDER
        targets = read_json(cfg._config_path.with_name("targets.json"), {}) if cfg.strategy == "targets" else {}
        cut_off = (state.get("finished") is False and  # the engine then asks for --resume
                   state.get("cut") == str(targets.get("cut")).replace("Z", "+00:00"))
        if not (pending or unknown or cut_off):
            return None
        last = next((r for r in rows if r["mode"] == mode), {})
        return dict(order={k: str(pending[k]) for k in ("symbol", "side", "quantity", "client_id")} if pending else None,
                    close=cfg.strategy == "basis" and last.get("type") == "Close hedge")

    @staticmethod
    def memory_path():
        return Path.home() / ".noahedge" / "app.json"

    def remembered_state(self, venue):
        """The state folder last saved for this exchange, if its settings file is still there."""
        try:
            folder = Path(read_json(self.memory_path(), {}).get("state_dirs", {}).get(venue, ""))
            return folder if folder.is_absolute() and (folder / "app.ini").is_file() else None
        except (OSError, ValueError, AttributeError, TypeError):
            return None

    def remember_state(self, venue, folder):
        try:
            data = read_json(self.memory_path(), {})
            data = data if isinstance(data, dict) else {}
            data.setdefault("state_dirs", {})[venue] = str(folder)
            atomic(self.memory_path(), data)
        except (OSError, ValueError, AttributeError, TypeError):
            pass  # The app still works; it just starts on the default folder next time.

    def idle(self, now=None):
        return not self.active and (time.monotonic() if now is None else now) - self.last_heartbeat >= 900

    def begin_close(self, idle=False):
        with self.lock:
            if self.active or (idle and not self.idle()):
                return False
            self.closing = True
            return True

    def environment(self, slots):
        env, values = clean_environment(), []
        for slot in slots:
            try:
                credentials = self.store.load(self.venue, slot)
            except FileNotFoundError:
                raise ValueError("Save the " + slot + " key slot first") from None
            except OSError:
                raise ValueError("Saved keys could not be opened; save them again for this user") from None
            prefix = "KIT_" + self.venue.upper() + {"verify": "_VERIFY", "demo": "_DEMO", "trading": ""}[slot] + "_API"
            for suffix, value in zip(("_KEY", "_SECRET", "_PASSPHRASE"),
                                     (credentials.identity, credentials.signing, credentials.phrase)):
                env[prefix + suffix] = value
                if value:
                    values.append(value)
        return env, values

    def worker(self, action, slot="", env=None):
        command = child_command("worker") + [action, self.venue, slot, str(self.ini or "")]
        process = subprocess.run(command, cwd=str(ROOT), env=env if env is not None else clean_environment(),
                                 capture_output=True, text=True, encoding="utf-8", timeout=120,
                                 **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        if process.returncode:
            raise ValueError("The local check could not finish; check Python and file permissions")
        return json.loads(process.stdout)

    def license_status(self):
        path = self.license_path()
        if not path.exists():
            return dict(status="missing", expiry="", uid_count=0)
        # The check starts a helper process (seconds). Repeat it only when the file changes or after an hour.
        stat = path.stat()
        stamp = (str(path), stat.st_mtime_ns, stat.st_size)
        cached = self.license_cache
        if cached and cached[0] == stamp and time.monotonic() - cached[1] < cached[3]:
            result = dict(cached[2])
        else:
            result = self.worker("license")
            ttl = 3600  # never show 'valid' past the license expiry: cap the cache at the time left
            try:
                left = (datetime.strptime(result["expiry"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                        - datetime.now(timezone.utc)).total_seconds()
                ttl = max(0, min(ttl, left))
            except (KeyError, TypeError, ValueError):
                pass
            self.license_cache = (stamp, time.monotonic(), dict(result), ttl)
        if "error" in result:
            status = "expired" if result.get("status") == "expired" else "invalid or not covered"
            return dict(status=status, expiry=result.get("expiry", ""), uid_count=result.get("uid_count", 0))
        if "wrong account" in self.account_status.values():
            result["status"] = "wrong account"
            result["account"] = "The last production key check found an account not allowed by this license"
        elif "verified" in self.account_status.values():
            result["account"] = "The last key check found this account covered by your license"
        return result

    @staticmethod
    def license_path():
        if os.environ.get("KIT_LICENSE_FILE"):
            path = Path(os.environ["KIT_LICENSE_FILE"])
            return path if path.is_absolute() else ROOT / path
        return Path.home() / ".noahedge" / "license.json"

    def import_license(self, value):
        # Use the gate's signature/schema/date check in a separate process, with its own environment.
        if isinstance(value, str):
            raw = value
            try:
                value = json.loads(raw, object_pairs_hook=gate.unique_object)
            except ValueError:
                raise ValueError("License refused: invalid JSON or duplicate fields") from None
        else:
            raw = json.dumps(value, allow_nan=False)
        with tempfile.TemporaryDirectory() as temp:
            candidate = Path(temp) / "license.json"
            candidate.write_text(raw, encoding="utf-8")
            env = clean_environment()
            env["KIT_LICENSE_FILE"] = str(candidate)
            result = self.worker("license", env=env)
        if "error" in result:
            raise ValueError("License refused: signature, format or dates are invalid, or this exchange is not covered")
        destination = self.license_path().resolve()
        if destination == self.store.root.resolve() or self.store.root.resolve() in destination.parents:
            raise ValueError("The license location must be outside the keys folder")
        atomic(destination, value)
        self.account_status.clear()
        self.license_cache = None
        return result

    def save_settings(self, values):
        if not isinstance(values, dict) or not isinstance(values.get("state_dir"), str) or not values["state_dir"].strip():
            raise ValueError("Enter a state folder")
        if any(ord(c) < 32 for c in values["state_dir"]):
            raise ValueError("Settings refused: the State folder contains a line break or control character; type the folder path again")
        values = dict(values)
        try:
            state_path = Path(values["state_dir"]).expanduser()
            values["state_dir"] = str((state_path if state_path.is_absolute() else ROOT / state_path).resolve())
        except (OSError, RuntimeError, ValueError):
            raise ValueError("Settings refused: the State folder is not a valid folder path; check the name") from None
        if values.get("kill_switch_file"):
            stop = Path(values["kill_switch_file"]).expanduser()
            values["kill_switch_file"] = str(stop if stop.is_absolute() else Path(values["state_dir"]) / stop)
        text = ini_text(values)
        # Load with the CLI parser before writing the requested destination.
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app.ini"
            path.write_text(text, encoding="utf-8")
            cfg = config.load(path)
        if cfg.venue not in VENUES or cfg.venue != self.venue:
            raise ValueError("Choose Binance or Bybit in Exchange & keys first")
        if cfg.environment == "production" and not cfg.refuse_withdraw_permission:
            raise ValueError("Settings refused: the withdrawal rail cannot be turned off for production in the app. "
                             "Demo keys cannot withdraw, so Demo does not need it off either")
        state, keyroot = Path(cfg.state_dir).resolve(), self.store.root.resolve()
        if state == keyroot or keyroot in state.parents or state in keyroot.parents:
            raise ValueError("State and saved keys must use separate folders")
        # Reject unsupported hosts now, using the same transport allowlist as the CLI.
        from kit.live.http import Transport
        Transport(cfg.venue, cfg.environment, cfg.host)
        path = state / "app.ini"
        cfg.validate_stop_paths(path, path.with_name("targets.json"), self.ini, key_root=keyroot)
        try:
            write_text(path, text)
        except OSError:
            raise ValueError("Settings refused: the State folder could not be written; choose a folder you can write to") from None
        self.cfg, self.ini = config.load(path), path
        self.remember_state(cfg.venue, state)
        return dict(ini=text, path=str(path), confirmation=self.cfg.confirmation())

    def targets(self, value):
        if not self.ini:
            raise ValueError("Save settings first")
        if not isinstance(value, dict) or set(value) != {"cut", "source", "weights"}:
            raise ValueError("Targets need exactly cut, source and weights")
        cut = parse_cut(value["cut"])
        source, weights = value["source"], value["weights"]
        if not isinstance(source, str) or not source.strip() or len(source) > 200 or any(ord(c) < 32 for c in source):
            raise ValueError("Enter a short target source name")
        if not isinstance(weights, dict) or not all(symbol_ok(s) for s in weights):
            raise ValueError("Use a symbol-to-weight object with valid symbol names")
        gross = sum(abs(config.number(w)) for w in weights.values())
        if gross > self.cfg.max_gross_leverage:
            raise ValueError("max_gross_leverage exceeded; weights are fractions, not percentages")
        current = current_cut(time.time() * 1000, self.cfg)
        atomic(self.ini.with_name("targets.json"), value)
        return dict(gross=str(gross), count=len(weights), current_cut=current.isoformat(),
                    cut_matches=cut == current, unknown="Not checked against exchange; use Check exchange symbols",
                    symbol_cap=self.cfg.max_symbols, path=str(self.ini.with_name("targets.json")))

    def start_run(self, data):
        if self.closing:
            raise ValueError("Wait for the current run to finish; the app is closing")
        if self.active:
            raise ValueError("A run is already active")
        mode = data.get("mode")
        if mode not in ("paper", "demo", "dry", "live"):
            raise ValueError("Choose a run mode")
        close = data.get("action") == "close"
        switch_off = close and data.get("switch_off") is True
        if not self.ini or (self.cfg.strategy != "basis" and not self.ini.with_name("targets.json").is_file()):
            raise ValueError("Save settings and targets first")
        ini, cfg, digests = run_snapshot(self.ini, data)
        if cfg.venue != self.venue:
            raise ValueError("Choose the exchange matching the reviewed settings")
        if cfg.strategy == "basis" and cfg.venue != "binance_um":
            raise ValueError("Basis: not available yet on this exchange. Choose My own targets in Settings.")
        if close and (cfg.strategy != "basis" or mode == "paper"):
            raise ValueError("Basis: Close hedge needs the Basis strategy and Demo, Dry run or Live.")
        if cfg.environment != ("demo" if mode == "demo" else "production"):
            raise ValueError("Save demo environment for Demo; use production for Paper, Dry run and Live. Use separate state folders for different accounts/environments.")
        if mode in ("live", "demo"):
            if data.get("confirmation") != app_confirmation(cfg, digests["settings_sha256"], switch_off) or data.get("understand") is not True:
                raise ValueError("Type the exact confirmation line and tick the acknowledgement")
        env, private = self.environment(SLOTS_FOR[mode])
        resume, clear = data.get("resume") is True, data.get("clear_order")
        left = self.left_open(cfg, mode, self.history(cfg)) if resume or clear is not None else None
        if (resume or clear is not None) and not left:
            raise ValueError("Choose the normal run button; no order or run is left open in this mode")
        if clear is not None and (resume or not left["order"] or clear != left["order"]["client_id"]):
            raise ValueError("Type the order's own number exactly as it is shown")
        stop = cfg.stop_file(mode)
        if resume and stop.exists():
            reason = stop.read_text(encoding="utf-8").strip()
            if reason != UNKNOWN_ORDER:
                raise ValueError("The STOP file of this mode says \"%s\". This button does not remove it; see docs/LIVE.md" % reason)
            stop.unlink()
        if mode in ("live", "demo"):
            write_text(Path(cfg.state_dir) / "LIVE_CONFIRM.txt", confirm_file_text(cfg, digests["settings_sha256"]))
        extra = dict(resume=True) if resume else dict(clear=clear) if clear else {}
        process = (spawn_run(ini, mode, env, strategy="basis", close=close, switch_off=data.get("switch_off") is True, **extra)
                   if cfg.strategy == "basis" else spawn_run(ini, mode, env, **extra))
        self.active, self.output, self.result = True, CLEARING if clear else "", None
        self.running_mode, self.run_cfg, self.run_started = mode, cfg, time.time()
        self.run_thread = threading.Thread(target=self.collect, args=(process, private), daemon=True)
        self.run_thread.start()
        return dict(started=True, active=True, running_mode=mode)

    def orders_possible(self):
        """False only when this run provably sent nothing: Paper and Dry run place no orders, and a Live or Demo
        run that logged no order, no request failure and left no pending order."""
        mode, cfg = self.running_mode, self.run_cfg
        if mode in ("paper", "dry"):
            return False
        if mode not in ("live", "demo") or cfg is None:
            return True
        try:
            if any(r["started"] >= self.run_started - 5 and (r["orders"] or r["errors"]) for r in self.history(cfg)):
                return True
            return bool(read_json(Path(cfg.state_dir) / ("state_%s_%s.json" % (cfg.venue, mode)), {}).get("pending"))
        except Exception:
            return True

    def collect(self, process, private):
        seen = set()
        try:
            # Redact complete lines, so a secret split across pipe reads cannot leak.
            for line in process.stdout:
                safe = gate.redact(line, private)
                if safe.startswith("License expires:") and safe in seen:
                    continue  # The run checks access more than once; say it once.
                seen.add(safe)
                with self.lock:
                    self.output = (self.output + safe)[-250000:]
            code = process.wait()
        except Exception:
            process.wait()
            code = 1
        finally:
            process.stdout.close()
        with self.lock:
            lines = [x.strip() for x in self.output.splitlines() if x.strip()]
            warn = bool(code) and self.orders_possible()
            self.result = dict(code=code, text=EXIT_TEXT.get(code, "Stopped unexpectedly"),
                               warning=POSITION_WARNING if warn else "",
                               note=("This run stopped before it sent any order, so it left no new position or order. "
                                     "The reason is in the headline and the output below.") if code and not warn else "",
                               headline=lines[-1][:500] if lines else "")
            self.active = False
            self.running_mode = None

    def history(self, cfg=None):
        rows = []
        logs = Path((cfg or self.cfg).state_dir) / "logs"
        for path in logs.glob("*.jsonl"):
            row = None
            file_rows = []
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("event") == "start":
                        stamp = event.get("started_utc", "")
                        try:
                            instant = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                            if instant.tzinfo is None:
                                raise ValueError()
                            started = instant.timestamp()
                        except (AttributeError, TypeError, ValueError):
                            started = path.stat().st_mtime
                        row = dict(time=datetime.fromtimestamp(started, timezone.utc).isoformat(),
                                   started=started, mode=event.get("mode", "unknown"),
                                   type=("Close hedge" if event.get("close_hedge") else "Open hedge")
                                   if event.get("strategy") == "basis" else "Targets run",
                                   ended=False, orders=0, skips=0, stops=0, errors=0)
                        file_rows.append(row)
                    if row:
                        kind = event.get("event")
                        if kind == "plan" and event.get("close_hedge"):
                            row["type"] = "Close hedge"
                        if kind == "end":
                            row["ended"] = True
                        if kind in ("order", "skip", "stop", "request_failure"):
                            row[{"order": "orders", "skip": "skips", "stop": "stops", "request_failure": "errors"}[kind]] += 1
                        if kind == "end":
                            row["orders"] = event.get("orders_sent", row["orders"])
            for r in file_rows:
                r["result"] = ("Finished" if r.pop("ended") else
                               "Stopped after orders; check the account" if r["orders"] or r["errors"] else
                               "Refused or stopped before any order")
            rows.extend(file_rows)
        return sorted(rows, key=lambda r: r["started"], reverse=True)[:100]

    def schedule(self):
        result = {}
        for mode in ("paper", "demo", "dry", "live"):
            args = child_command("schedule") + [
                "--config", str(self.ini or "SAVE_SETTINGS_FIRST"), "--mode", mode]
            result[mode] = dict(windows=subprocess.list2cmdline(args), cron="cd " + shlex.quote(str(ROOT)) + " && " + shlex.join(args))
        return result

    def status(self):
        ini, targets, digests = review_files(self.ini)
        if self.ini:
            self.cfg = config.load(self.ini, text=ini.decode("utf-8"))
        rows = self.history()
        settings = asdict(self.cfg)
        if self.cfg.kill_switch_file == str(Path(self.cfg.state_dir) / "STOP"):
            settings["kill_switch_file"] = ""
        return dict(version=__version__, venue=self.venue, keys={s: self.store.status(self.venue, s) for s in SLOTS},
                    license=self.license_status(), settings=settings, ini=str(self.ini or ""),
                    ini_text=ini.decode("utf-8"), targets_text=targets.decode("utf-8"),
                    targets=json.loads(targets) if targets else None, **digests,
                    kit_root=str(ROOT), default_state_dir=self.defaults(self.venue).state_dir,
                    last_run=(rows[0]["mode"] + ": " + plural(rows[0]["orders"], "request") + "; " + plural(rows[0]["stops"], "stop")) if rows else "",
                    confirmation=app_confirmation(self.cfg, digests["settings_sha256"]),
                    active=self.active, running_mode=self.running_mode, result=self.result,
                    left_open={m: self.left_open(self.cfg, m, rows) for m in SLOTS_FOR} if self.ini else {},
                    key_protection=("Encrypted for your Windows user with DPAPI" if os.name == "nt" else
                                    "Protected by file permissions, not encrypted (folder 700, files 600)"),
                    signup_links=json.loads(resource_path("kit/live/referral_ids.json").read_text(encoding="utf-8"))["signup_links"],
                    commission=gate.COMMISSION, one_account=gate.ONE_ACCOUNT, residency=gate.RESIDENCY,
                    position_risk=gate.POSITION_RISK, schedule=self.schedule())

    def stop_requests(self):
        """Write the kit's own STOP file for the active run: no further order requests. It closes nothing."""
        cfg = self.run_cfg
        if not self.active or cfg is None:
            raise ValueError("A run is not active; there is nothing to stop")
        cfg.validate_stop_paths()
        path = cfg.stop_file(self.running_mode)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write("manual stop\n")
        except FileExistsError:
            pass  # A STOP file is already there.
        return dict(stopped=True)

    def action(self, path, data):
        if path == "/api/heartbeat":
            self.last_heartbeat = time.monotonic()
            return dict(alive=True)
        if path == "/api/session":
            code = data.get("code")
            if self.code is None or not isinstance(code, str) or not hmac.compare_digest(code.encode(), self.code.encode()):
                raise ValueError("Request must carry the one-time code from the launcher; reopen the app from its launcher")
            self.code = None
            return dict(token=self.token)
        if self.closing:
            raise ValueError("Wait for the current run to finish; the app is closing")
        if path == "/api/quit":
            if not self.begin_close():
                raise ValueError("Wait for the run to finish before quitting. See docs/LIVE.md for STOP and recovery.")
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return dict(quit=True)
        if self.active and path not in ("/api/open-state", "/api/stop"):
            raise ValueError("Wait for the current run to finish before changing files or keys")
        if path == "/api/stop":
            return self.stop_requests()
        if path == "/api/exchange":
            venue = data.get("venue")
            if venue not in VENUES:
                raise ValueError("Only Binance and Bybit are available")
            self.venue, self.ini = venue, None
            self.account_status.clear()
            self.cfg = self.defaults(venue)
            existing = (self.remembered_state(venue) or Path(self.cfg.state_dir)) / "app.ini"
            if existing.exists():
                loaded = config.load(existing)
                if loaded.venue == venue:
                    self.cfg, self.ini = loaded, existing
            return dict(venue=venue)
        if path in ("/api/keys/save", "/api/keys/delete"):
            self.account_status.clear()
            slot = data.get("slot")
            if path.endswith("delete"):
                if slot == "all":
                    for venue in VENUES:
                        for key_slot in SLOTS:
                            self.store.delete(venue, key_slot)
                    return dict(deleted=True)
                return self.store.delete(self.venue, slot)
            return self.store.save(self.venue, slot, data.get("key"), data.get("secret"), data.get("passphrase", ""))
        if path == "/api/connection":
            slot = data.get("slot")
            if slot not in SLOTS:
                raise ValueError("Choose a key slot")
            if not self.ini:
                self.save_settings(json.loads(json.dumps(asdict(self.cfg), default=str)))
            env, private = self.environment((slot,))
            result = self.worker("connection", slot, env)
            if result.get("account"):
                self.account_status[slot] = result["account"]
            return json.loads(gate.redact(json.dumps(result), private))
        if path == "/api/license/import":
            return self.import_license(data.get("license"))
        if path == "/api/settings":
            return self.save_settings(data)
        if path == "/api/targets":
            if set(data) == {"file"} and isinstance(data["file"], str):
                try:
                    data = json.loads(data["file"], object_pairs_hook=gate.unique_object)
                except ValueError:
                    raise ValueError("Targets contain invalid JSON or duplicate fields") from None
            return self.targets(data)
        if path == "/api/targets/check":
            if not self.ini:
                raise ValueError("Save settings and targets first")
            return self.worker("targets")  # public exchange data only: no key
        if path == "/api/run":
            return self.start_run(data)
        if path == "/api/open-state":
            folder = Path(self.cfg.state_dir)
            folder.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(folder))
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)], env=clean_environment(),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return dict(opened=True)
        raise ValueError("Unknown action")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # SO_REUSEADDR would let other local software share this port

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, *args, **kwargs):
        self.handlers = threading.BoundedSemaphore(HANDLER_LIMIT)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        # Admission happens on the accept thread, before ThreadingMixIn starts a worker.
        if not self.handlers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.handlers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.handlers.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "KitLocal/1"

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def handle_one_request(self):
        def expire():
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        deadline = threading.Timer(REQUEST_DEADLINE, expire)
        deadline.daemon = True
        deadline.start()
        try:
            super().handle_one_request()
        finally:
            deadline.cancel()

    def log_message(self, *args):
        pass  # Request paths, headers and bodies are never logged.

    def parse_request(self):
        return super().parse_request() and self.guard()

    def end_headers(self):
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        super().end_headers()

    def respond(self, code, value, kind="application/json; charset=utf-8"):
        body = value if isinstance(value, bytes) else json.dumps(value, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        self.respond(code, dict(error="Request refused"))

    def guard(self, post=False):
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        if len(self.headers.get_all("Host", [])) != 1 or host not in ("127.0.0.1:%d" % port, "localhost:%d" % port):
            self.respond(403, dict(error="Host refused"))
            return False
        if self.path.startswith("/api/") and self.path != "/api/session":
            tokens = self.headers.get_all("X-Kit-Token", [])
            if len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode(), self.server.app.token.encode()):
                self.respond(401, dict(error="Session token required; reopen the app from its launcher"))
                return False
        if post:
            if self.headers.get_all("Origin", []) != ["http://" + host]:
                self.respond(403, dict(error="Origin refused"))
                return False
            if (len(self.headers.get_all("Content-Type", [])) != 1 or
                    self.headers.get_content_type() != "application/json"):
                self.respond(415, dict(error="Content-Type must be application/json"))
                return False
        return True

    def do_GET(self):
        if not self.guard():
            return
        app = self.server.app
        try:
            with app.lock:
                if self.path == "/api/status":
                    self.respond(200, app.status())
                elif self.path == "/api/output":
                    self.respond(200, dict(active=app.active, running_mode=app.running_mode,
                                           output=app.output, result=app.result,
                                           limits=suggested_limits(app.output)))
                elif self.path == "/api/history":
                    self.respond(200, dict(rows=app.history(), schedule=app.schedule()))
                elif self.path in ("/", "/index.html", "/app.css", "/app.js", "/favicon.svg", "/favicon.ico"):
                    name = "index.html" if self.path == "/" else self.path[1:]
                    name = "favicon.svg" if name == "favicon.ico" else name
                    kind = {"index.html": "text/html", "app.css": "text/css", "app.js": "text/javascript",
                            "favicon.svg": "image/svg+xml"}[name]
                    self.respond(200, (STATIC / name).read_bytes(), kind + "; charset=utf-8")
                else:
                    self.respond(404, dict(error="Not found"))
        except Exception:
            self.respond(500, dict(error="Local files could not be read; check file permissions and saved settings"))

    def do_POST(self):
        if not self.guard(post=True):
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            self.respond(400, dict(error="A single Content-Length is required"))
            return
        length = int(lengths[0])
        if length > BODY_LIMIT:
            self.respond(413, dict(error="File or request is larger than 1 MB"))
            return
        try:
            data = json.loads(self.rfile.read(length), object_pairs_hook=gate.unique_object,
                              parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Finite JSON values required")))
            if not isinstance(data, dict):
                raise ValueError("Request must be a JSON object")
            with self.server.app.lock:
                result = self.server.app.action(self.path, data)
            self.respond(200, result)
        except (ValueError, TypeError, KeyError) as error:
            # Only deliberate UI errors may be returned, never arbitrary input/exception text.
            safe = str(error) if type(error) is ValueError and str(error).startswith((
                "Choose ", "Enter ", "Supply ", "Invalid setting", "Settings ", "Symbol mappings", "State and ",
                "Save ", "Targets ", "Use ", "Basis: ", "max_gross_leverage", "License refused:", "The license ",
                "Type the ", "A run ", "Wait for ", "Only ", "Unknown action", "Request must ",
                "Complete ", "Saved keys ", "cut must ", "invalid ", "boolean ", "unsupported ", "A run is not ",
                "order_type ", "finite ", "capital_usdt ", "symbol or ", "max_late_min ", "delay ",
                "cut_utc ", "host is ", "The local ", "The STOP ")) else "Check the entered values and saved keys; the request was refused"
            self.respond(400, dict(error=safe))
        except Exception:
            self.respond(500, dict(error="The local action could not finish; check file permissions and Python"))

    def do_OPTIONS(self):
        if self.guard():
            self.respond(405, dict(error="Method not allowed"))


def create_server():
    app = App()
    server = LocalServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    app.server, server.app = server, app
    url = "http://127.0.0.1:%d/#c=%s" % (server.server_address[1], app.code)
    return app, server, url


def serve(app, server):
    def watch():
        while not stopped.wait(5):
            if app.begin_close(idle=True):
                server.shutdown()
                return

    stopped = threading.Event()
    threading.Thread(target=watch, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        if app.active:
            print("App window closed during a run; the child may still run. Check the exchange and docs/LIVE.md before recovery.")
    finally:
        stopped.set()
        server.server_close()


def main():
    app, server, url = create_server()
    print("Local app started. Keep this window open. Use Quit in the app to exit.")
    if not webbrowser.open(url):
        print("Browser did not open. Open this private session URL locally: " + url)
    serve(app, server)


if __name__ == "__main__":
    main()
