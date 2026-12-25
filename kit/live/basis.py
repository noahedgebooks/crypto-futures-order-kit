"""Built-in Basis strategy, Binance USD-M only (docs/BASIS.md).

The user holds BTC and/or ETH in the USD-M futures wallet (Multi-Assets Mode); the kit shorts the same
quantity of BTCUSDT / ETHUSDT. Everything here reuses the engine's order path (client ids, write-ahead
pending state, crash recovery, STOP, rails). Pure functions first, the engine-bound runs at the end."""
import hashlib
import os
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from kit import __version__
from . import plan
from .common import Order, VenueError, WITHDRAW_REFUSAL, ZERO, atomic, read_json, tag_summary
from .config import number
from .engine import Stop, code_text, live_gate, module_hash, no_answer, no_answer_text

SYMBOLS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT"}
MARGIN_WARN = Decimal("0.30")
EXPOSURE_WARN = Decimal("2.5")
SETTLEMENTS_PER_DAY = 3  # BTCUSDT and ETHUSDT settle funding every 8 hours
DAY_MS = 86400000
NOT_AVAILABLE = "Basis: not available yet on this exchange (Binance USD-M only)."


def targets(balances, instruments, marks):
    """R2: short quantity per symbol = wallet balance rounded down to the step; too small -> 0."""
    out, notes = {}, []
    for coin, symbol in SYMBOLS.items():
        i, balance = instruments[symbol], number(balances.get(coin, ZERO))
        q = plan.floor_step(balance, i.step)
        if q < i.minimum or q * marks[symbol] * i.contract < i.min_notional:
            if balance:
                notes.append(dict(symbol=symbol, reason="too small to hedge", balance=str(balance)))
            q = ZERO
        out[symbol] = q
    return out, notes


def check_account(account, multi, cfg, mode):
    """R1 account checks. Returns True when Multi-Assets Mode must be switched on (live/demo only, if allowed)."""
    if not account.supported:
        raise Stop("Basis refused: portfolio margin accounts are not supported.")
    if not account.one_way:
        raise Stop("Basis refused: the account is in hedge (two-way) position mode. In the Binance futures "
                   "settings, switch Position Mode to One-way Mode yourself; the kit never changes it.")
    if cfg.refuse_withdraw_permission and account.withdraw is not False:
        raise Stop(WITHDRAW_REFUSAL)
    if account.futures is False:
        raise Stop("Basis refused: the trading key does not allow futures. Enable Futures on the key in Binance API Management.")
    mine = set(SYMBOLS.values())
    other = sorted(s for s, q in account.positions.items() if q and s not in mine)
    if other:
        raise Stop("Basis refused: open positions in other symbols (%s). Keep this wallet for Basis only; "
                   "close them yourself first." % ", ".join(other))
    orders = sorted(account.open_orders | account.conditional)
    if orders:
        raise Stop("Basis refused: open orders exist (%s). Cancel them yourself first." % ", ".join(orders))
    held = {s: q for s, q in account.positions.items() if q and s in mine}
    if any(q > 0 for q in held.values()):
        raise Stop("Basis refused: a long BTCUSDT or ETHUSDT position is open. The kit only holds shorts "
                   "against your coins; close the long yourself first.")
    if multi:
        return False
    if held:  # one strategy per account (R9): shorts without Multi-Assets Mode belong to something else
        raise Stop("Basis refused: BTCUSDT or ETHUSDT shorts are open but Multi-Assets Mode is off. They do not "
                   "look like a Basis hedge (one strategy per account). Close them yourself first.")
    if mode == "dry":  # a dry run previews as if the mode were on; it never switches it and does not refuse
        return False
    if mode in ("live", "demo") and cfg.allow_multi_assets_switch:
        return True
    how = ("Turn Multi-Assets Mode on yourself in the Binance futures settings (Preferences), or set "
           "allow_multi_assets_switch = on in the settings so a Live or Demo run may switch it on once. "
           "A dry run previews the plan without switching it.")
    raise Stop("Basis refused: Multi-Assets Mode is off. " + how)


MODE_OFF_LINE = ("Multi-Assets Mode is off. A Live or Demo run will switch it on first only if 'allow Multi-Assets "
                 "switch' is on; otherwise it will refuse.")


def round_up(x):
    """Round up to two significant digits (a round number)."""
    if x <= 0:
        return Decimal(1)
    unit = Decimal(1).scaleb(x.adjusted() - 1)
    return max((x / unit).to_integral_value(rounding=ROUND_CEILING) * unit, Decimal(1)).quantize(Decimal(1), rounding=ROUND_CEILING)


def limits_text(shorts, marks):
    """Suggested rail values for this hedge: gross = hedge x 1.5 (the rail itself only needs the hedge value),
    orders of about a fifth of the biggest leg (never below 200 USDT), and that many orders plus one resend per coin.
    The app parses the first sentence (kit/app/server.py)."""
    value = {s: q * marks[s] for s, q in shorts.items() if q}
    if not value:
        return ""
    biggest = max(value.values())
    order = min(round_up(biggest), max(Decimal(200), round_up(biggest / 5)))
    count = sum(int((v / order).to_integral_value(rounding=ROUND_CEILING)) + 1 for v in value.values())
    return ("Suggested limits that would let this hedge run: max_gross_usdt >= %s, max_order_usdt >= %s, max_orders_per_run >= %d. "
            "The gross limit only has to be at least the hedge value; the extra 50%% leaves room for price rises. "
            "Several smaller orders are safer than one large order. "
            "Raise them in the settings yourself; the kit never changes your settings." %
            (round_up(sum(value.values()) * Decimal("1.5")), order, count))


def check_symbols(instruments):
    for symbol in SYMBOLS.values():
        i = instruments.get(symbol)
        if i is None or not i.opening:
            raise Stop("Basis refused: %s is not open for new orders on the exchange right now." % symbol)


def pieces(qty, i, mark, reduce, cfg):
    """Split a quantity into order sizes: reductions by max quantity, openings also by max_order_usdt."""
    cap = i.maximum if reduce else min(i.maximum, plan.floor_step(cfg.max_order_usdt / (mark * i.contract), i.step))
    if cap < i.minimum or (not reduce and cap * mark * i.contract < i.min_notional):
        raise Stop("Basis refused: max_order_usdt is too small for the %s minimum order; raise it in the settings."
                   % i.symbol)
    n = int((qty / cap).to_integral_value(rounding=ROUND_CEILING))
    parts = [cap] * (n - 1) + [qty - cap * (n - 1)]
    small = lambda p: p < i.minimum or (not reduce and p * mark * i.contract < i.min_notional)
    if small(parts[-1]) and n > 1:  # never leave an order too small to place: share the last two evenly
        share = plan.floor_step((cap + parts[-1]) / 2, i.step)
        parts[-2:] = [share, cap + parts[-1] - share]
    return [] if any(small(p) or p > cap for p in parts) else parts


def plan_orders(positions, shorts, instruments, marks, cfg):
    """R3: bring each position to minus the target. Returns (orders, notes)."""
    orders, notes = [], []
    for symbol in SYMBOLS.values():
        i, mark, pos = instruments[symbol], marks[symbol], positions.get(symbol, ZERO)
        diff = -shorts[symbol] - pos
        if abs(diff) < i.step:
            continue
        reduce = diff > 0
        parts = pieces(plan.floor_step(abs(diff), i.step), i, mark, reduce, cfg)
        if not parts:
            notes.append(dict(symbol=symbol, reason="difference below the exchange minimum order", quantity=str(abs(diff))))
        for n, part in enumerate(parts):
            leg = "R" if reduce else "I" if pos else "N"
            orders.append(Order(symbol, "BUY" if reduce else "SELL", part, reduce, 1 if reduce else 3, leg,
                                part * mark * i.contract, chunk=n))
    return orders, notes


def check_rails(shorts, orders, marks, cfg):
    hint = " " + limits_text(shorts, marks)
    notional = sum((q * marks[s] for s, q in shorts.items()), ZERO)
    # The gross cap limits opening orders only: price rises grow the hedge, and reduce-only orders always go through.
    if any(not o.reduce_only for o in orders) and notional > cfg.max_gross_usdt:
        raise Stop("Basis refused: the hedge is about %s USDT, above max_gross_usdt (%s). Raise it in the "
                   "settings if you want this hedge." % (notional.quantize(Decimal("1")), cfg.max_gross_usdt) + hint)
    if len(orders) > cfg.max_orders_per_run:
        raise Stop("Basis refused: %d orders needed, above max_orders_per_run (%d). Raise max_order_usdt or "
                   "max_orders_per_run in the settings." % (len(orders), cfg.max_orders_per_run) + hint)


def mismatches(positions, shorts, instruments):
    """R4: for each symbol, position + target must be below one step."""
    gaps = {s: positions.get(s, ZERO) + shorts[s] for s in SYMBOLS.values()}
    return {s: g for s, g in gaps.items() if abs(g) >= instruments[s].step}


def targets_conflict(venue, account):
    """R9: targets mode never runs on a Multi-Assets account that holds Basis shorts."""
    multi_assets = getattr(venue, "multi_assets", None)
    if multi_assets and any(account.positions.get(s, ZERO) < 0 for s in SYMBOLS.values()) and multi_assets():
        raise Stop("This account is in Multi-Assets Mode with BTCUSDT or ETHUSDT shorts open (the Basis strategy). "
                   "One strategy per account: use another account for your own targets, or close the hedge first.")


def report(wallet, positions, marks, shorts, instruments, funding):
    """R5: the numbers and warnings. funding = {7: Decimal or None, 30: ...}."""
    equity, maint = wallet["margin_balance"], wallet["maint_margin"]
    short_notional = sum((-positions.get(s, ZERO) * marks[s] for s in SYMBOLS.values() if positions.get(s, ZERO) < 0), ZERO)
    ratio = maint / equity if equity > 0 else None
    exposure = short_notional / equity if equity > 0 else None
    warnings, info = [], []
    if ratio is None or ratio >= MARGIN_WARN:
        warnings.append("WARN: margin ratio is at or above 30%. Nothing was traded to change it; review the account "
                        "yourself.")
    if exposure is None or exposure >= EXPOSURE_WARN:
        warnings.append("WARN: exposure is at or above 2.5 times equity (rising prices grow the hedged amount). Manual "
                        "re-strike: close part of the shorts, move part of the coins from the Futures wallet back to "
                        "Spot and sell them. The kit never does this for you.")
    if funding.get(7) is not None and funding[7] < 0:
        info.append("INFO: funding was negative over the last 7 days (the hedge paid it).")
    return dict(coins={c: str(wallet["assets"].get(c, ZERO)) for c in SYMBOLS},
                shorts={s: str(abs(min(positions.get(s, ZERO), ZERO))) for s in SYMBOLS.values()},
                mismatch={s: str(positions.get(s, ZERO) + shorts[s]) for s in SYMBOLS.values()},
                margin_balance=str(equity), maintenance_margin=str(maint),
                margin_ratio=None if ratio is None else str(ratio.quantize(Decimal("0.0001"))),
                exposure=None if exposure is None else str(exposure.quantize(Decimal("0.01"))),
                funding_7d=None if funding.get(7) is None else str(funding[7]),
                funding_30d=None if funding.get(30) is None else str(funding[30]),
                warnings=warnings, info=info)


def plain(text):
    """Show an exact zero as 0, not 0E-8."""
    try:
        return "0" if Decimal(text) == 0 else text
    except (ArithmeticError, TypeError, ValueError):
        return text


def show(rep):
    lines = ["Basis report"]
    for coin, symbol in SYMBOLS.items():
        lines.append("  %s: wallet %s | short %s | gap %s" % (coin, plain(rep["coins"][coin]), plain(rep["shorts"][symbol]),
                                                               plain(rep["mismatch"][symbol])))
    pct = "n/a" if rep["margin_ratio"] is None else "%s%%" % (Decimal(rep["margin_ratio"]) * 100).quantize(Decimal("0.01"))
    lines.append("  margin balance %s | maintenance margin %s | margin ratio %s | exposure %s x equity" %
                 (plain(rep["margin_balance"]), plain(rep["maintenance_margin"]), pct, rep["exposure"] or "n/a"))
    lines.append("  funding received: 7 days %s | 30 days %s (USDT, negative = paid)" %
                 (rep["funding_7d"] or "unavailable", rep["funding_30d"] or "unavailable"))
    return "\n".join(lines + rep["warnings"] + rep["info"])


def funding_totals(venue):
    now = venue.http.timestamp_ms()
    out = {}
    for days in (7, 30):
        try:
            out[days] = venue.funding_received(now - days * DAY_MS, now)
        except VenueError:
            out[days] = None
    return out


def paper(venue, cfg):
    """R7 Paper: virtual amounts from the settings; shows the hedge and today's funding estimate. No account data."""
    instruments, marks = venue.instruments(), venue.marks()
    check_symbols(instruments)
    shorts, notes = targets({"BTC": cfg.paper_btc, "ETH": cfg.paper_eth}, instruments, marks)
    if not any(shorts.values()):
        raise Stop("Basis paper: enter virtual BTC and ETH amounts in the settings (paper_btc, paper_eth), at least "
                   "the exchange minimum order for one of them.")
    print("Basis paper estimate. Not a simulation of results: it shows the hedge the kit would place and today's funding rate only.")
    total = ZERO
    for coin, symbol in SYMBOLS.items():
        notional = shorts[symbol] * marks[symbol]
        rate = venue.funding_rate(symbol)
        daily = notional * rate * SETTLEMENTS_PER_DAY
        total += daily
        print("  %s: virtual %s -> SELL MARKET %s %s (about %s USDT) | funding rate %s per settlement | estimated %s USDT per day"
              % (coin, getattr(cfg, "paper_" + coin.lower()), shorts[symbol], symbol, notional.quantize(Decimal("0.01")),
                 rate, daily.quantize(Decimal("0.0001"))))
    for note in notes:
        print("  %s: %s (balance %s)" % (note["symbol"], note["reason"], note["balance"]))
    print("  estimated funding per day, both coins: %s USDT (positive = the shorts receive). It changes every settlement and can be negative."
          % total.quantize(Decimal("0.0001")))


@contextmanager
def session(eng, resume, close_hedge=False):
    """The engine's per-run envelope: kill switch, account lock, run lock, event log, clock, pending recovery."""
    eng.check_stop()
    text = live_gate(eng.cfg, eng.venue.tag) if eng.mode in ("live", "demo") else ""
    with eng.account_lock():
        eng.root.mkdir(parents=True, exist_ok=True)
        lock = eng.root / ("LOCK_" + eng.key)
        try:
            os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            raise Stop("account run lock present") from None
        try:
            eng.state = read_json(eng.state_path, {})
            eng.root.joinpath("logs").mkdir(exist_ok=True)
            day = datetime.fromtimestamp(eng.venue.http.now(), timezone.utc).strftime("%Y-%m-%d")
            eng.log_path = eng.root / "logs" / (day + "_" + eng.key + ".jsonl")
            tag_text = tag_summary(eng.cfg.venue, eng.cfg.broker_tag, eng.venue.tag)
            print(tag_text)
            eng.log("start", started_utc=datetime.now(timezone.utc).isoformat(), version=__version__,
                    module_hash=module_hash(), config=asdict(eng.cfg), mode=eng.mode, venue=eng.cfg.venue,
                    host=eng.venue.http.host, broker_tag=tag_text, strategy="basis", close_hedge=close_hedge)
            disclosure_hash = hashlib.sha256((__version__ + module_hash() + text).encode()).hexdigest()
            if text and eng.state.get("disclosure_hash") != disclosure_hash:
                print(text)
                eng.log("disclosure", text=text, disclosure_hash=disclosure_hash)
            eng.clock()
            if eng.state.get("pending"):
                if not resume:
                    raise Stop("pending order requires --resume")
                eng.recover()
            cut = datetime.fromtimestamp(eng.venue.http.timestamp_ms() / 1000, timezone.utc).replace(second=0, microsecond=0)
            last = eng.state.get("basis_cut")
            number_ = eng.state.get("basis_run_number", 0) + 1 if last == cut.isoformat() else 1
            if last and last > cut.isoformat():
                raise Stop("clock is earlier than the last Basis run")
            if number_ > 35:
                raise Stop("at most 35 attempts per minute")
            eng.state.update(basis_cut=cut.isoformat(), basis_run_number=number_, disclosure_hash=disclosure_hash)
            eng.save()
            eng.sent = 0
            yield cut, number_
        except Exception:
            eng.log("stop", reason="run stopped; inspect preceding events and account before resume")
            raise
        finally:
            lock.unlink()


def send_all(eng, orders, cut, run_number, instruments):
    for order in orders:
        eng.check_stop()
        order.client_id = plan.client_id(cut, run_number, order.symbol, order.purpose, order.chunk)
        if eng.mode == "dry":
            eng.log("planned_order", **asdict(order))
            print("  dry run, would send: %s %s %s %s" % (order.side, "reduce-only" if order.reduce_only else "market",
                                                          order.quantity, order.symbol))
        else:
            eng.send(order, False, instruments[order.symbol].contract)


def loss_check(eng, equity, reset):
    """The engine's daily-loss check, with Basis's own reference ("basis_equity"); targets mode keeps "equity"."""
    other = eng.state.pop("equity", None)
    if "basis_equity" in eng.state:
        eng.state["equity"] = eng.state["basis_equity"]
    try:
        eng.loss(equity, reset)
    finally:
        if "equity" in eng.state:
            eng.state["basis_equity"] = eng.state.pop("equity")
        if other is not None:
            eng.state["equity"] = other


SWITCHED_LINE = ("Multi-Assets Mode was switched on by this run and is still on. If you do not want it, switch it off in "
                 "the Binance futures settings, or use Close hedge with the switch-off tick box.")
NO_COINS = ("Basis refused: the futures wallet holds no BTC or ETH of at least the minimum order size. In "
            "the Binance app or website, transfer the coins from the Spot wallet to the USD-M Futures wallet first.")


def switch_failed(eng, error, on):
    """The Multi-Assets switch did not succeed: a refusal and a missing answer are two different things."""
    if no_answer(error, eng.cfg.venue):
        eng.log("multi_assets_switch_no_answer", on=on, status=error.status, code=error.code)
        return (no_answer_text("the switch of Multi-Assets Mode " + ("on" if on else "off")) +
                (" No order was sent." if on else " The hedge is closed."))
    eng.log("multi_assets_switch_refused", on=on, status=error.status, code=error.code)
    if on:
        return ("Basis refused: the exchange refused to switch Multi-Assets Mode on (code %s). No order was sent. Switch it on "
                "yourself in the Binance futures settings, then run again." % code_text(error))
    return ("Multi-Assets Mode is still on: the exchange refused the switch (code %s). The hedge is closed; run "
            "Close hedge again or switch it off in the Binance futures settings." % code_text(error))


def run(eng, resume=False, reset_loss_reference=False):
    """R1-R5 for Preflight, Target, Orders, Verify and Report. Dry: preflight and plan only."""
    switched = []
    try:
        return _run(eng, resume, reset_loss_reference, switched)
    except Stop as stop:
        if switched:
            print(SWITCHED_LINE)
            # The last line is the headline: say the reason and that the mode is still on, together.
            raise Stop("%s Multi-Assets Mode was switched on by this run and is still on." % stop) from None
        raise


def _run(eng, resume, reset_loss_reference, switched):
    with session(eng, resume) as (cut, run_number):
        venue = eng.venue
        account, multi = venue.account(), venue.multi_assets()
        instruments, marks = venue.instruments(), venue.marks()
        eng.log("account", **asdict(account), multi_assets=multi)
        need_switch = check_account(account, multi, eng.cfg, eng.mode)
        check_symbols(instruments)
        if need_switch:
            # Check coins and limits first, so a refused run does not leave the account's margin mode changed.
            early = venue.wallet()
            early_shorts, _ = targets(early["assets"], instruments, marks)
            if not any(early_shorts.values()):
                raise Stop(NO_COINS)
            try:
                early_orders, _ = plan_orders(account.positions, early_shorts, instruments, marks, eng.cfg)
            except Stop as stop:
                raise Stop(str(stop) + " " + limits_text(early_shorts, marks)) from None
            check_rails(early_shorts, early_orders, marks, eng.cfg)
            try:
                venue.set_multi_assets(True)
            except VenueError as error:
                raise Stop(switch_failed(eng, error, True)) from None
            switched.append(True)
            eng.log("multi_assets_switched", on=True)
            account, multi = venue.account(), venue.multi_assets()
            if not multi:
                raise Stop("Basis refused: Multi-Assets Mode did not switch on; check the account in the exchange app.")
            check_account(account, multi, eng.cfg, eng.mode)
        wallet = venue.wallet()
        shorts, notes = targets(wallet["assets"], instruments, marks)
        if not any(shorts.values()):
            raise Stop(NO_COINS)
        try:
            orders, more = plan_orders(account.positions, shorts, instruments, marks, eng.cfg)
        except Stop as stop:
            raise Stop(str(stop) + " " + limits_text(shorts, marks)) from None
        if any(not o.reduce_only for o in orders):  # reduce-only runs never trip the loss limit (a transfer out lowers equity)
            loss_check(eng, wallet["margin_balance"], reset_loss_reference)
        try:
            check_rails(shorts, orders, marks, eng.cfg)
        except Stop:
            print(show(report(wallet, account.positions, marks, shorts, instruments, funding_totals(venue))))
            raise
        for note in notes + more:
            eng.log("skip", **note)
            print("  %s: %s" % (note["symbol"], note["reason"]))
        eng.log("plan", targets=shorts, orders=[asdict(o) for o in orders])
        eng.state.update(basis_finished=False)
        eng.save()
        if eng.mode == "dry":
            if not multi:
                print(MODE_OFF_LINE)
            print(limits_text(shorts, marks))
        send_all(eng, orders, cut, run_number, instruments)
        final = account if eng.mode == "dry" else venue.account()
        after = wallet if eng.mode == "dry" else venue.wallet()  # margin figures after the orders; the loss reference stays pre-order
        rep = report(after, final.positions, marks, shorts, instruments, funding_totals(venue))
        # An increase below the exchange minimum order could not be placed: it is reported, not a mismatch.
        unplaced = {n["symbol"] for n in more}
        expected = {s: -account.positions.get(s, ZERO) if s in unplaced else q for s, q in shorts.items()}
        for s, g in sorted(mismatches(final.positions, shorts, instruments).items()):
            if s in unplaced:
                rep["info"].append("INFO: %s gap %s left: below the exchange minimum order, nothing was placed." % (s, g))
        eng.log("basis_report", **rep)
        print(show(rep))
        bad = {} if eng.mode == "dry" else mismatches(final.positions, expected, instruments)
        summary = dict(cut=cut.isoformat(), run_number=run_number, orders_sent=eng.sent, targets=shorts,
                       mismatch={s: str(g) for s, g in bad.items()}, finished=not bad)
        atomic(eng.root / "runs" / (cut.strftime("%Y%m%d%H%M") + "_" + eng.key + ".json"), summary)
        eng.state.update(basis_equity=str(wallet["margin_balance"]), basis_finished=not bad)
        eng.save()
        eng.log("end", **summary)
        if bad:
            raise Stop("Basis hedge mismatch: " + ", ".join("%s gap %s" % (s, g) for s, g in sorted(bad.items())) +
                       ". Check the account in the exchange app; the kit does not retry.")
        print("binance_um %s: %d order request%s; hedge verified" % (eng.mode, eng.sent, "" if eng.sent == 1 else "s") if eng.mode != "dry"
              else "binance_um dry: preflight passed; %d order(s) planned, none sent" % len(orders))
        return summary


def close(eng, switch_off=False, resume=False):
    """R6: BUY reduce-only every BTCUSDT / ETHUSDT short, leave the coins, optionally switch Multi-Assets Mode off."""
    if eng.mode == "paper":
        raise Stop("Paper has no hedge to close.")
    with session(eng, resume, True) as (cut, run_number):
        venue = eng.venue
        account, multi = venue.account(), venue.multi_assets()
        instruments, marks = venue.instruments(), venue.marks()
        if not account.supported or not account.one_way:
            raise Stop("Close hedge refused: the account must be in one-way position mode without portfolio margin.")
        if eng.cfg.refuse_withdraw_permission and account.withdraw is not False:
            raise Stop(WITHDRAW_REFUSAL)
        orders = []
        for symbol in SYMBOLS.values():
            pos = account.positions.get(symbol, ZERO)
            if pos < 0:
                parts = pieces(plan.floor_step(-pos, instruments[symbol].step), instruments[symbol], marks[symbol], True, eng.cfg)
                if not parts:
                    raise Stop("Close hedge refused: the %s short is below the exchange minimum order; close it in the exchange app." % symbol)
                orders += [Order(symbol, "BUY", p, True, 1, "R", p * marks[symbol], chunk=n) for n, p in enumerate(parts)]
        if len(orders) > eng.cfg.max_orders_per_run:
            raise Stop("Close hedge refused: %d orders needed, above max_orders_per_run." % len(orders))
        eng.log("plan", close_hedge=True, orders=[asdict(o) for o in orders])
        send_all(eng, orders, cut, run_number, instruments)
        if eng.mode == "dry":
            print("binance_um dry: %d reduce-only order(s) planned, none sent; Multi-Assets Mode untouched" % len(orders))
            return dict(orders=len(orders))
        final = venue.account()
        left = sorted(s for s in SYMBOLS.values() if final.positions.get(s, ZERO) < 0)
        if left:
            raise Stop("Close hedge incomplete: still short " + ", ".join(left) + ". Check the account in the exchange app.")
        print("Hedge closed: no BTCUSDT or ETHUSDT short left. The coins stay in the futures wallet.")
        if switch_off:
            if not multi:
                print("Multi-Assets Mode is already off.")
            elif final.counted():
                print("Multi-Assets Mode left on: positions or orders remain in the account (%s)." % ", ".join(sorted(final.counted())))
            else:
                try:
                    venue.set_multi_assets(False)
                except VenueError as error:  # the hedge is closed: report what the exchange said, do not retry
                    print(switch_failed(eng, error, False))
                else:
                    eng.log("multi_assets_switched", on=False)
                    print("Multi-Assets Mode switched off." if not venue.multi_assets() else
                          "Multi-Assets Mode is still on; switch it off in the exchange app.")
        eng.state.update(basis_finished=True)
        eng.save()
        eng.log("end", close_hedge=True, orders_sent=eng.sent)
        return dict(orders=eng.sent)
