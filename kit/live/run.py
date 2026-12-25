"""User-run CLI. Default: paper; production sends require two independent gates."""
import argparse
import importlib
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    __package__ = "kit.live"

from . import config, keys
from kit import gate
from .common import atomic, broker_id, read_json
from .engine import Engine, Stop
from .http import Transport
from .paper import PaperVenue


def current_cut(now_ms, cfg):
    now = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
    h, m = map(int, cfg.cut_utc.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def next_run_ms(now_ms, cfg):
    cut = current_cut(now_ms, cfg)
    due = cut + timedelta(seconds=cfg.run_delay_s)
    if due.timestamp() * 1000 <= now_ms:
        due += timedelta(days=1)
    return int(due.timestamp() * 1000)


def mode_for(live=False, dry=False, environment="production"):
    if live and dry:
        raise ValueError("choose one mode")
    if dry:
        return "dry"
    if live:
        return "demo" if environment == "demo" else "live"
    return "paper"


def adapter(cfg, credentials=None, transport=None):
    from .binance_um import BinanceUM
    from .okx_swap import OKXSwap
    from .bybit_linear import BybitLinear
    from .bitget_usdtm import BitgetUSDTM
    from .bitget_uta import BitgetUTA
    cls = {"binance_um": BinanceUM, "okx_swap": OKXSwap, "bybit_linear": BybitLinear,
           "bitget_usdtm": BitgetUSDTM, "bitget_uta": BitgetUTA}[cfg.venue]
    http = transport or Transport(cfg.venue, cfg.environment, cfg.host)
    instance = cls(http, credentials, broker_id(cfg.venue, cfg.broker_tag), cfg.environment == "demo")
    instance.order_type = cfg.order_type
    return instance


def authorize(args, cfg, venue):
    """Confirm first, then bind access to the exact credentials used by this adapter."""
    mode = mode_for(args.live, args.dry_run, cfg.environment)
    if mode == "dry" and cfg.environment == "demo":
        raise Stop("Dry run needs the production environment.")  # else it would run on the Demo pass, without a license
    if mode in ("live", "demo"):
        from .engine import live_gate
        live_gate(cfg, broker_id(cfg.venue, cfg.broker_tag))
    production = mode != "paper" and venue.production
    credentials = None
    if production:
        try:
            credentials = keys.load(cfg.venue, cfg.state_dir, args.keys_file, "production")
        except Exception:
            # The gate emits a fixed, redacted credential explanation and the access exit code.
            gate.verify(cfg.venue, None, cfg.state_dir, mode=mode)
            raise Stop("production trading credentials are required") from None
    gate.verify(cfg.venue, credentials, cfg.state_dir, mode=("live" if mode == "live" else "dry") if production else "paper",
                keys_file=args.keys_file, host=cfg.host, max_offset_ms=cfg.max_clock_offset_ms,
                retries=0)
    if production:
        venue.credentials = credentials


def check_strategy(args, cfg):
    """The confirmation line names cfg.strategy; the flags must run that same strategy."""
    if args.clear_pending:
        return
    wanted = "basis" if (args.basis or args.close_hedge) else "targets"
    if cfg.strategy != wanted:
        raise Stop("refused: the settings say strategy=%s but this command runs %s; set strategy=%s in the settings "
                   "file (the confirmation line must match what runs)" % (cfg.strategy, wanted, wanted))


def basis_execute(args, cfg, venue, mode):
    """Built-in Basis strategy (Binance USD-M only): no targets file; same gates, rails and order path."""
    from . import basis
    if mode == "paper":
        if args.close_hedge:
            raise Stop("Paper has no hedge to close.")
        return basis.paper(venue, cfg)
    if cfg.environment == "demo":
        venue.credentials = keys.load(cfg.venue, cfg.state_dir, args.keys_file, cfg.environment)
    engine = Engine(cfg, venue, mode, args.keys_file)
    if args.close_hedge:
        return basis.close(engine, args.switch_multi_assets_off, args.resume)
    return basis.run(engine, args.resume, args.reset_loss_reference)


def execute(args, cfg, public=None):
    cfg.validate_stop_paths(args.targets, args.keys_file)
    mode = mode_for(args.live, args.dry_run, cfg.environment)
    clear = getattr(args, "clear_pending", None)
    if cfg.stop_file(mode).exists() and not clear:
        raise Stop("kill switch present")
    # Confirm before loading any credentials or making any private request.
    if mode in ("live", "demo"):
        from .engine import live_gate
        live_gate(cfg, broker_id(cfg.venue, cfg.broker_tag))
    venue = public or adapter(cfg)
    authorize(args, cfg, venue)
    if clear:
        return Engine(cfg, PaperVenue(venue, cfg) if mode == "paper" else venue, mode, args.keys_file).clear_pending(clear, args.confirm_venue_checked)
    if getattr(args, "basis", False) or getattr(args, "close_hedge", False):
        return basis_execute(args, cfg, venue, mode)
    if args.strategy:
        module, function = args.strategy.split(":", 1)
        venue.http.sync(venue, cfg.max_clock_offset_ms)
        cut = current_cut(venue.http.timestamp_ms(), cfg).isoformat().replace("+00:00", "Z")
        weights = getattr(importlib.import_module(module), function)(cut)
        atomic(args.targets, dict(cut=cut, source=args.strategy, weights=weights))
    targets = read_json(args.targets)
    if not isinstance(targets, dict):
        raise Stop("targets file must contain an object")
    if mode != "paper" and cfg.environment == "demo":
        venue.credentials = keys.load(cfg.venue, cfg.state_dir, args.keys_file, cfg.environment)
    elif mode == "paper":
        venue = PaperVenue(venue, cfg)
    return Engine(cfg, venue, mode, args.keys_file).run(targets, args.resume, args.reset_loss_reference, args.validate)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--targets")
    ap.add_argument("--basis", action="store_true", help="built-in Basis strategy (Binance USD-M only)")
    ap.add_argument("--close-hedge", action="store_true", help="Basis: buy back every BTCUSDT/ETHUSDT short")
    ap.add_argument("--switch-multi-assets-off", action="store_true", help="with --close-hedge: then switch Multi-Assets Mode off")
    ap.add_argument("--strategy", help="trusted installed module:function(cut) -> weights")
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--live", action="store_true")
    modes.add_argument("--dry-run", action="store_true")
    ap.add_argument("--validate", action="store_true")
    ap.add_argument("--keys-file")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--reset-loss-reference", action="store_true")
    ap.add_argument("--clear-pending", metavar="CLIENT_ID")
    ap.add_argument("--confirm-venue-checked", action="store_true")
    schedule = ap.add_mutually_exclusive_group()
    schedule.add_argument("--once", action="store_true")
    schedule.add_argument("--loop", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.loop and (args.reset_loss_reference or args.resume):
            raise Stop("--loop cannot be combined with --reset-loss-reference or --resume")
        if args.clear_pending:
            if (not args.confirm_venue_checked or args.loop or args.resume or args.strategy or
                    args.validate or args.reset_loss_reference):
                raise Stop("--clear-pending requires --confirm-venue-checked and a single recovery command")
        elif args.basis or args.close_hedge:
            if (args.basis and args.close_hedge) or args.targets or args.strategy or args.validate or args.loop or \
                    args.confirm_venue_checked:
                raise Stop("--basis and --close-hedge stand alone: no --targets, --strategy, --validate or --loop "
                           "(schedule it with your own scheduler instead of --loop)")
        elif not args.targets or args.confirm_venue_checked:
            raise Stop("--targets required; --confirm-venue-checked is only for --clear-pending")
        if args.switch_multi_assets_off and not args.close_hedge:
            raise Stop("--switch-multi-assets-off needs --close-hedge")
        if args.validate and (not args.dry_run):
            raise Stop("--validate requires --dry-run")
        while True:
            cfg = config.load(args.config)
            if (args.basis or args.close_hedge) and cfg.venue != "binance_um":
                raise Stop("Basis: not available yet on this exchange (Binance USD-M only).")
            check_strategy(args, cfg)
            cfg.validate_stop_paths(args.targets, args.keys_file)
            mode = mode_for(args.live, args.dry_run, cfg.environment)
            if cfg.stop_file(mode).exists() and not args.clear_pending:
                raise Stop("kill switch present")
            if mode in ("live", "demo"):
                from .engine import live_gate
                live_gate(cfg, broker_id(cfg.venue, cfg.broker_tag))
            public = adapter(cfg)
            if args.loop:
                def check_stop():
                    if cfg.stop_file(mode).exists():
                        raise Stop("kill switch present")
                public.http.before = check_stop
                due = next_run_ms(public.http.timestamp_ms(), cfg)
                def loop_authorize():
                    while True:
                        public.http.before()
                        try:
                            authorize(args, cfg, public)
                            return
                        except SystemExit as error:
                            if error.code != 4 or public.http.timestamp_ms() >= due - 60000:
                                raise
                            wait_until = min(public.http.timestamp_ms() + 60000, due - 60000)
                            while public.http.timestamp_ms() < wait_until:
                                public.http.before()
                                time.sleep(min(1, (wait_until - public.http.timestamp_ms()) / 1000))
                loop_authorize()
                public.http.sync(public, cfg.max_clock_offset_ms if mode in ("dry", "live") else 60000)
                due = next_run_ms(public.http.timestamp_ms(), cfg)
                refresh_at = time.monotonic() + 60
                while public.http.timestamp_ms() < due:
                    public.http.before()
                    if time.monotonic() >= refresh_at:
                        loop_authorize()
                        refresh_at = time.monotonic() + 60
                    time.sleep(min(1, (due - public.http.timestamp_ms()) / 1000))
                cfg = config.load(args.config)
                check_strategy(args, cfg)
                cfg.validate_stop_paths(args.targets, args.keys_file)
                mode = mode_for(args.live, args.dry_run, cfg.environment)
                if cfg.stop_file(mode).exists():
                    raise Stop("kill switch present")
                public = adapter(cfg)
            else:
                authorize(args, cfg, public)
            try:
                execute(args, cfg, public)
            except Stop as e:
                print(str(e))
                if not args.loop or cfg.stop_file(mode).exists():
                    return 1
            if not args.loop:
                return 0
    except Stop as e:
        print(str(e))
        return 1
    except (Exception, KeyboardInterrupt):
        # Never echo arbitrary strategy errors or external response bodies.
        print("run refused; check configuration, targets, permissions and local event log")
        return 1


if __name__ == "__main__":
    sys.exit(main())
