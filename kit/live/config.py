"""Validated INI settings; no credentials belong here."""
import configparser
import fnmatch
import os
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

VENUES = ("binance_um", "okx_swap", "bybit_linear", "bitget_usdtm", "bitget_uta")
ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
STOP_CONTENTS = tuple((reason + newline).encode("ascii")
                      for reason in ("daily loss limit reached", "order state unknown", "manual stop")
                      for newline in ("\n", "\r\n"))


def number(value):
    try:
        if isinstance(value, bool):
            raise ValueError("boolean is not a number")
        n = Decimal(str(value))
        if n.is_finite():
            return n
    except (InvalidOperation, TypeError):
        pass
    raise ValueError("finite number required")


@dataclass
class Settings:
    venue: str = "binance_um"
    environment: str = "production"
    host: str = ""
    state_dir: str = "live_state"
    broker_tag: bool = True
    max_gross_usdt: Decimal = Decimal("1000")
    max_gross_leverage: Decimal = Decimal("1.0")
    capital_usdt: object = None
    max_order_usdt: Decimal = Decimal("100")
    max_orders_per_run: int = 150
    max_symbols: int = 49
    cap_rescale: bool = False
    allow_partial_book: bool = False
    max_slippage_bp: Decimal = Decimal("50")
    order_type: str = "market"
    max_clock_offset_ms: int = 500
    kill_switch_file: str = ""
    daily_loss_limit_pct: Decimal = Decimal("5")
    max_late_min: int = 30
    exclude_symbols: tuple = ()
    refuse_withdraw_permission: bool = True
    cut_utc: str = "00:00"
    run_delay_s: int = 30
    taker_fee_bp: Decimal = Decimal("4.5")
    half_spread_bp: Decimal = Decimal("1.4")
    paper_equity_usdt: Decimal = Decimal("1000")
    symbol_map: dict = field(default_factory=dict)
    # Basis strategy (Binance USD-M only): the app and scheduler read `strategy`; the CLI uses --basis.
    # A settings file without the key keeps meaning "targets"; only a new app session starts on "basis" (App.defaults).
    strategy: str = "targets"
    allow_multi_assets_switch: bool = False
    paper_btc: Decimal = Decimal("0")
    paper_eth: Decimal = Decimal("0")

    def __post_init__(self):
        for name in ("broker_tag", "cap_rescale", "allow_partial_book", "refuse_withdraw_permission",
                     "allow_multi_assets_switch"):
            if type(getattr(self, name)) is not bool:
                raise ValueError("boolean setting required")
        if self.venue not in VENUES or self.environment not in ("production", "demo"):
            raise ValueError("unsupported venue or environment")
        if self.order_type not in ("market", "ioc"):
            raise ValueError("order_type must be market or ioc")
        if self.strategy not in ("basis", "targets"):
            raise ValueError("strategy must be basis or targets")
        for name in ("paper_btc", "paper_eth"):
            n = number(getattr(self, name))
            if n < 0:
                raise ValueError("invalid " + name)
            setattr(self, name, n)
        for name in ("max_gross_usdt", "max_gross_leverage", "max_order_usdt", "max_slippage_bp",
                     "daily_loss_limit_pct", "taker_fee_bp", "half_spread_bp", "paper_equity_usdt"):
            n = number(getattr(self, name))
            if n < 0 or (n == 0 and name not in ("taker_fee_bp", "half_spread_bp")):
                raise ValueError("invalid " + name)
            setattr(self, name, n)
        if self.daily_loss_limit_pct > 100 or self.max_slippage_bp >= 10000:
            raise ValueError("invalid loss or slippage cap")
        if self.capital_usdt is not None:
            self.capital_usdt = number(self.capital_usdt)
            if self.capital_usdt <= 0:
                raise ValueError("capital_usdt must be positive")
        for name in ("max_orders_per_run", "max_symbols", "max_clock_offset_ms", "max_late_min", "run_delay_s"):
            n = getattr(self, name)
            if type(n) is not int or n < (0 if name == "run_delay_s" else 1):
                raise ValueError("invalid " + name)
        if self.max_symbols > 49 or self.max_clock_offset_ms > 500:
            raise ValueError("symbol or clock cap cannot be raised")
        if self.max_late_min > 120:
            raise ValueError("max_late_min cannot exceed 120")
        if self.run_delay_s > self.max_late_min * 60:
            raise ValueError("delay exceeds run window")
        import re
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.cut_utc):
            raise ValueError("cut_utc must be HH:MM UTC")
        self.state_dir = str(Path(self.state_dir).resolve())
        self.kill_switch_file = str(Path(self.kill_switch_file).resolve() if self.kill_switch_file
                                    else Path(self.state_dir) / "STOP")
        self.validate_stop_paths()

    def validate_stop_paths(self, *reserved_files, key_root=None):
        """Check every mode before reads/writes, including destinations reached through links."""
        home = Path.home() / ".noahedge"
        ini = getattr(self, "_config_path", Path(self.state_dir) / "app.ini")
        files = [ini, ini.with_name("targets.json"), home / "license.json"]
        files.extend(Path(p) for p in reserved_files if p)
        if os.environ.get("KIT_LICENSE_FILE"):
            license_path = Path(os.environ["KIT_LICENSE_FILE"])
            files.append(license_path if license_path.is_absolute() else ROOT / license_path)
        files = {p.resolve() for p in files}
        folders = [key_root or home / "keys", home / "locks"]
        states = [Path(self.state_dir), ini.parent] + [home / "state" / v for v in VENUES]
        folders.extend(state / name for state in states for name in ("snapshots", "logs", "runs"))
        folders = [p.resolve() for p in folders]
        reserved_names = ("app.ini", "targets.json", "live_confirm.txt", "referral_ok.json",
                          "lock_*", "state_*.json", "paper_*.json", "daily_*.csv*", ".app-*", ".write_*")
        for mode in ("live", "paper", "dry", "demo"):
            path = self.stop_file(mode).resolve()
            if (path in files or path == Path(self.state_dir) or
                    any(path == folder or folder in path.parents for folder in folders) or
                    any(fnmatch.fnmatchcase(p.name.lower(), pattern)
                        for p in (self.stop_file(mode), path) for pattern in reserved_names)):
                raise ValueError("Settings STOP path overlaps reserved keys, locks, license, settings or state")
            if path.exists():
                if not path.is_file() or path.stat().st_nlink != 1:
                    raise ValueError("Settings STOP destination must be a kit STOP file or a new file")
                with path.open("rb") as stream:
                    if stream.read(max(map(len, STOP_CONTENTS)) + 1) not in STOP_CONTENTS:
                        raise ValueError("Settings STOP destination must be a kit STOP file or a new file")

    def stop_file(self, mode):
        return Path(self.kill_switch_file + ("" if mode == "live" else "_" + mode))

    def confirmation(self, tag=None):
        from .common import broker_id
        if tag is None:
            tag = broker_id(self.venue, self.broker_tag)
        return ("%s venue=%s max_gross_usdt=%s max_order_usdt=%s daily_loss_limit_pct=%s "
                "broker_tag=%s refuse_withdraw_permission=%s strategy=%s allow_partial_book=%s"
                % ("DEMO" if self.environment == "demo" else "LIVE", self.venue, self.max_gross_usdt,
                   self.max_order_usdt, self.daily_loss_limit_pct,
                   "on:" + (tag or "none") if self.broker_tag else "off",
                   "on" if self.refuse_withdraw_permission else "off", self.strategy,
                   "on" if self.allow_partial_book else "off")
                + (" allow_multi_assets_switch=on" if self.allow_multi_assets_switch else ""))


def load(path, *, text=None):
    p = configparser.ConfigParser(interpolation=None)
    p.optionxform = str
    if text is None:
        with open(path, encoding="utf-8") as f:
            p.read_file(f)
    else:
        p.read_string(text)
    if set(p.sections()) - {"live", "symbol_map"} or p.defaults():
        raise ValueError("only [live] and [symbol_map] sections allowed")
    raw = dict(p["live"]) if p.has_section("live") else {}
    defaults = Settings()
    if set(raw) - set(defaults.__dataclass_fields__) or "symbol_map" in raw:
        raise ValueError("unknown config key")
    for k, v in list(raw.items()):
        d = getattr(defaults, k)
        if isinstance(d, bool):
            if v.lower() not in ("on", "off"):
                raise ValueError(k + " must be on or off")
            raw[k] = v.lower() == "on"
        elif isinstance(d, int):
            raw[k] = int(v)
        elif isinstance(d, Decimal):
            raw[k] = number(v)
        elif k == "capital_usdt":
            raw[k] = number(v) if v.strip() else None
        elif k == "exclude_symbols":
            raw[k] = tuple(x.strip() for x in v.split(",") if x.strip())
    raw["symbol_map"] = dict(p["symbol_map"]) if p.has_section("symbol_map") else {}
    folder = Path(path).resolve().parent
    for k in ("state_dir", "kill_switch_file"):
        value = raw.get(k, "live_state" if k == "state_dir" else "")
        if value and not Path(value).is_absolute():
            raw[k] = str(folder / value)
    cfg = Settings(**raw)
    cfg._config_path = Path(path).resolve()
    cfg.validate_stop_paths()
    return cfg
