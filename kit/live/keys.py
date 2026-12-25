"""Read credentials, never persist them; printed forms are always redacted."""
import os
import stat
from pathlib import Path
from .config import ROOT, VENUES


class Credentials:
    def __init__(self, identity, signing, phrase=""):
        self.identity, self.signing, self.phrase = identity, signing, phrase

    def __repr__(self):
        return "Credentials(<redacted>)"

    __str__ = __repr__


def inside(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def load(venue, state_dir, path=None, environment="production"):
    if venue not in VENUES:
        raise ValueError("unsupported venue")
    values = os.environ
    if path:
        p = Path(path).resolve()
        if inside(p, ROOT) or inside(p, Path(state_dir).resolve()):
            raise ValueError("credential file must be outside kit and state folders")
        if os.name != "nt" and stat.S_IMODE(p.stat().st_mode) & 0o077:
            raise ValueError("credential file must be owner-readable only")
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
            values = {}
            for line in lines:
                if line.strip() and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    if k.strip() in values:
                        raise ValueError()
                    values[k.strip()] = v.strip()
        except (OSError, ValueError):
            raise ValueError("cannot read credential file") from None
    if environment not in ("production", "demo", "verify"):
        raise ValueError("unsupported environment")
    prefix = "KIT_" + venue.upper() + ({"production": "", "demo": "_DEMO", "verify": "_VERIFY"}[environment]) + "_API"
    a, b, c = (values.get(prefix + suffix, "") for suffix in ("_KEY", "_SECRET", "_PASSPHRASE"))
    if not a or not b or (venue in ("okx_swap", "bitget_usdtm", "bitget_uta") and not c):
        raise ValueError("missing venue credentials")
    if any(ord(ch) < 32 or ord(ch) > 126 for v in (a, b, c) for ch in v):
        raise ValueError("invalid credential characters")
    return Credentials(a, b, c)
