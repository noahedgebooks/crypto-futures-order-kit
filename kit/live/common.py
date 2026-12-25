"""Small shared wire contract, decimal records and safe persistence."""
import base64
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from kit.resources import resource_path
from .config import number

ZERO = Decimal(0)
APPROVED = {}
PAPER_APPROVED = {}
WITHDRAW_REFUSAL = ("withdrawal permission is enabled or cannot be verified (a fund-transfer permission also counts). "
                    "Setting: refuse_withdraw_permission; keep it on for Dry run and Live.")


def credential_fingerprint(credentials):
    return hashlib.sha256(json.dumps((credentials.identity, credentials.signing, credentials.phrase),
                                    separators=(",", ":")).encode()).hexdigest()


def require_access(venue, credentials=None, paper=False):
    deadline = (PAPER_APPROVED.get(venue, 0) if paper else
                APPROVED.get((venue, credential_fingerprint(credentials)), 0) if credentials else 0)
    if time.monotonic() >= deadline:
        raise VenueError(403, "access check required")


def symbol_ok(symbol):
    return isinstance(symbol, str) and re.fullmatch(r"[A-Z0-9][A-Z0-9-]{1,49}", symbol) is not None


@dataclass
class Instrument:
    symbol: str
    base: str
    step: Decimal
    minimum: Decimal
    maximum: Decimal
    tick: Decimal
    min_notional: Decimal = ZERO
    contract: Decimal = Decimal(1)
    managed: bool = True
    opening: bool = True
    reduce_exempt: bool = False
    buy_limit: object = None
    sell_limit: object = None

    def __post_init__(self):
        if not symbol_ok(self.symbol):
            raise ValueError("invalid instrument symbol")
        for k in ("step", "minimum", "maximum", "tick", "min_notional", "contract"):
            setattr(self, k, number(getattr(self, k)))
        if min(self.step, self.maximum, self.tick, self.contract) <= 0 or self.minimum < 0:
            raise ValueError("invalid instrument sizing")


@dataclass
class Account:
    equity: Decimal
    positions: dict = field(default_factory=dict)
    open_orders: set = field(default_factory=set)
    conditional: set = field(default_factory=set)
    one_way: bool = False
    withdraw: object = None
    supported: bool = True
    futures: object = None  # key may trade futures: True/False, None when the venue does not say

    def __post_init__(self):
        # Venue account names may contain Unicode or delivery separators; never trade them implicitly.
        if not all(isinstance(s, str) and 1 < len(s) <= 100 and
                   all((c.isalnum() and (not c.isascii() or not c.islower())) or c in "-_" for c in s)
                   for s in set(self.positions) | set(self.open_orders) | set(self.conditional)):
            raise ValueError("invalid account symbol")
        self.equity = number(self.equity)
        self.positions = {s: number(q) for s, q in self.positions.items()}

    def counted(self):
        return {s for s, q in self.positions.items() if q} | self.open_orders | self.conditional


@dataclass
class Order:
    symbol: str
    side: str
    quantity: Decimal
    reduce_only: bool
    phase: int
    purpose: str
    notional: Decimal
    price: object = None
    client_id: str = ""
    chunk: int = 0


@dataclass
class Fill:
    state: str
    quantity: Decimal = ZERO
    average: Decimal = ZERO
    code: str = "0"
    message: str = ""

    @property
    def final(self):
        return self.state in ("filled", "partial", "rejected", "canceled", "expired")


class VenueError(Exception):
    def __init__(self, status=0, code="transport", retry_after=0):
        self.status, self.code = int(status), str(code)
        self.retry_after = min(60, max(0, float(retry_after)))
        super().__init__("venue request failed (status=%s code=%s)" % (self.status, self.code))


def digest(signing, text, encoded=False):
    out = hmac.new(signing.encode(), text.encode(), hashlib.sha256).digest()
    return base64.b64encode(out).decode() if encoded else out.hex()


def dumps(value):
    return json.dumps(value, default=lambda x: sorted(x) if isinstance(x, set) else str(x),
                      sort_keys=True, separators=(",", ":"), allow_nan=False)


def atomic(path, value):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".write_", suffix=".json", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(dumps(value) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path, default=None):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def broker_id(venue, enabled=True, ids=None):
    value = (ids if ids is not None else read_json(resource_path("kit/live/broker_ids.json")))[venue]
    if not enabled or value == "BROKER_ID_PENDING":
        return ""
    pattern = {"binance_um": r"[A-Za-z0-9]{1,13}", "okx_swap": r"[A-Za-z0-9]{1,16}",
               "bybit_linear": r"[!-~]{1,64}", "bitget_usdtm": r"[!-~]{1,64}",
               "bitget_uta": r"[!-~]{1,64}"}[venue]
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else ""


def tag_summary(venue, enabled, tag):
    return ("broker tag: off" if not enabled else "broker tag: on (%s tag=%s)" % (venue, tag) if tag
            else "broker tag: on, but no ID in this copy: nothing is tagged")


class Adapter:
    """Shared execution only. Each adapter owns its signing and venue fields."""
    def __init__(self, transport, credentials=None, tag="", demo=False):
        self.http, self.credentials, self.tag, self.demo = transport, credentials, tag, demo

    @property
    def production(self):
        return self.is_production(self.http.host)

    def is_production(self, host):
        from .http import HOSTS
        hosts = HOSTS[self.http.venue]
        return host in hosts["production"] and not (self.demo and host in hosts["demo"])

    def request(self, method, path, params=None, private=False, host=None):
        if private:
            if self.credentials is None:
                raise VenueError(403, "access check required")
            require_access(self.http.venue, self.credentials, paper=not self.is_production(host or self.http.host))
        body, headers, query = self.sign(method, path, params or {}, private)
        return self.http.request(method, host or self.http.host, path, query, body, headers)

    def resolve(self, order, fill):
        deadline = self.http.monotonic() + 2
        while not fill.final and self.http.monotonic() < deadline:
            self.http.sleep(0.2)
            try:
                found = self.lookup(order.symbol, order.client_id)
            except VenueError:
                continue
            if found is not None:
                fill = found
        return fill if fill.final else Fill("unknown")

    def validate(self, order):
        raise ValueError("validation endpoint is Binance only")


def checked(data, field="code", success="0"):
    code = str(data.get(field, success))
    if code != success:
        safe = code if re.fullmatch(r"-?[0-9]{1,10}", code) else "response"
        raise VenueError(400, safe)
    return data


def bool_flag(value):
    if value in (True, "true", "1", 1):
        return True
    if value in (False, "false", "0", 0):
        return False
    raise ValueError("missing boolean account field")


def fill_state(state):
    return {"FILLED": "filled", "filled": "filled", "Filled": "filled", "full-fill": "filled",
            "CANCELED": "canceled", "canceled": "canceled", "Cancelled": "canceled", "cancelled": "canceled",
            "EXPIRED": "expired", "Deactivated": "expired", "REJECTED": "rejected", "Rejected": "rejected",
            "EXPIRED_IN_MATCH": "partial", "PartiallyFilledCanceled": "partial"}.get(state, "unknown")
