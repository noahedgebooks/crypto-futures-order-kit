"""Current-user DPAPI on Windows; owner-only files on POSIX. No key logging."""
import ctypes
import json
import os
import tempfile
from pathlib import Path

from kit.live.keys import Credentials
from kit.live.config import ROOT as KIT_ROOT

VENUES = ("binance_um", "bybit_linear")
SLOTS = ("verify", "trading", "demo")
ENTROPY = b"noahedge.crypto-futures-order-kit.app.keys.v1"


def dpapi(raw, decrypt=False):
    if os.name != "nt":
        raise OSError("DPAPI is available only on Windows")
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    def blob(data):
        buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        return Blob(len(data), buffer)

    source, entropy, result = blob(raw), blob(ENTROPY), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        fn = crypt.CryptUnprotectData
    else:
        fn = crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    # CRYPTPROTECT_UI_FORBIDDEN; no machine-scope flag.
    if not fn(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(result)):
        raise OSError("Saved keys could not be protected or opened for this Windows user")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


class KeyStore:
    def __init__(self):
        self.root = (Path.home() / ".noahedge" / "keys").resolve()
        if self.root == KIT_ROOT or KIT_ROOT in self.root.parents:
            raise ValueError("Saved keys must be outside the kit folder; move the kit and retry")

    def path(self, venue, slot):
        if venue not in VENUES or slot not in SLOTS:
            raise ValueError("Choose an available exchange and key slot")
        return self.root / (venue + "-" + slot + (".bin" if os.name == "nt" else ".json"))

    def save(self, venue, slot, identity, signing, phrase=""):
        path = self.path(venue, slot)
        if (not identity or not signing or any(not isinstance(v, str) or
                any(ord(c) < 32 or ord(c) > 126 for c in v) for v in (identity, signing, phrase))):
            raise ValueError("Enter a complete key and secret using printable ASCII characters")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            self.root.chmod(0o700)
        raw = json.dumps(dict(identity=identity, signing=signing, phrase=phrase)).encode()
        if os.name == "nt":
            raw = dpapi(raw)
        fd, temp = tempfile.mkstemp(dir=str(self.root), prefix=".key-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
            if os.name != "nt":
                path.chmod(0o600)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        self.write_note(venue, slot, identity[-4:])
        return self.status(venue, slot)

    def note_path(self, venue, slot):
        return self.path(venue, slot).with_suffix(".meta")

    def write_note(self, venue, slot, last4):
        """The last four characters of the key ID, kept apart so listing keys never decrypts one."""
        fd, temp = tempfile.mkstemp(dir=str(self.root), prefix=".note-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(dict(last4=last4), stream)
            os.replace(temp, self.note_path(venue, slot))
            if os.name != "nt":
                self.note_path(venue, slot).chmod(0o600)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def load(self, venue, slot):
        path = self.path(venue, slot)
        if path.is_symlink():
            raise ValueError("Saved key file must not be a symbolic link")
        if os.name != "nt":
            if self.root.stat().st_mode & 0o077 or path.stat().st_mode & 0o077:
                raise ValueError("Saved keys require folder mode 700 and file mode 600")
        raw = path.read_bytes()
        data = json.loads(dpapi(raw, True) if os.name == "nt" else raw)
        return Credentials(data["identity"], data["signing"], data["phrase"])

    def status(self, venue, slot):
        if not self.path(venue, slot).exists():
            return dict(saved=False, last4="")
        try:
            last4 = json.loads(self.note_path(venue, slot).read_text(encoding="utf-8"))["last4"]
            if isinstance(last4, str) and len(last4) <= 4:
                return dict(saved=True, last4=last4)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        last4 = self.load(venue, slot).identity[-4:]  # Keys saved before the note existed: decrypt once.
        self.write_note(venue, slot, last4)
        return dict(saved=True, last4=last4)

    def delete(self, venue, slot):
        self.path(venue, slot).unlink(missing_ok=True)
        self.note_path(venue, slot).unlink(missing_ok=True)
        return dict(saved=False, last4="")
