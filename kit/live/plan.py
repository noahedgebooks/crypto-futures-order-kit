"""Pure target-to-order planner. Decimal quantities; reductions before increases."""
import base64
import hashlib
import re
from decimal import Decimal, ROUND_DOWN, ROUND_CEILING, ROUND_FLOOR
from .config import number
from .common import Order, ZERO, symbol_ok


def floor_step(value, step):
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def client_id(cut, run_number, symbol, leg, chunk):
    if not 1 <= run_number <= 35:
        raise ValueError("at most 35 attempts per cut")
    run = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[run_number]
    stamp = cut.strftime("%y%m%d%H%M")
    token = base64.b32encode(hashlib.sha256((symbol + "|" + leg + "|" + str(chunk)).encode()).digest()).decode()[:8]
    return "K" + stamp + run + token + leg


def limit_price(mark, side, instrument, slippage):
    buy = side == "BUY"
    band = instrument.buy_limit if buy else instrument.sell_limit
    if band is None:
        raise ValueError("IOC price band is unverified for this instrument")
    raw = mark * (1 + slippage / 10000 if buy else 1 - slippage / 10000)
    raw = min(raw, band) if buy else max(raw, band)
    price = (raw / instrument.tick).to_integral_value(rounding=ROUND_FLOOR if buy else ROUND_CEILING) * instrument.tick
    if price <= 0 or (buy and price < mark) or (not buy and price > mark):
        raise ValueError("IOC band does not intersect slippage range")
    return price


def build(weights, account, instruments, marks, cfg):
    if not isinstance(weights, dict):
        raise ValueError("weights must be a mapping")
    weights = {s: number(w) for s, w in weights.items()}
    excluded = set(cfg.exclude_symbols)
    for s in cfg.exclude_symbols:
        excluded.update(k for k, i in instruments.items() if i.base + "USDT" == s)
        if s in cfg.symbol_map:
            excluded.add(cfg.symbol_map[s])
    gross = sum(map(abs, weights.values()), ZERO)
    if gross > cfg.max_gross_leverage:
        raise ValueError("max_gross_leverage exceeded")
    skips, mapped = [], {}
    for s, w in weights.items():
        if not symbol_ok(s):
            raise ValueError("invalid target symbol")
        dest = cfg.symbol_map.get(s)
        if dest is None and s in instruments and instruments[s].managed:
            dest = s
        if dest is None and not re.match(r"\d", s):
            matches = [k for k, i in instruments.items() if i.managed and s == i.base + "USDT"]
            dest = matches[0] if len(matches) == 1 else None
        if dest not in instruments or not instruments[dest].managed:
            if w and not cfg.allow_partial_book:
                raise ValueError("non-zero target cannot be mapped to a managed instrument: " + s)
            skips.append(dict(symbol=s, reason="unmapped symbol"))
            continue
        if dest in mapped:
            raise ValueError("two targets map to one symbol")
        if s in excluded or dest in excluded or not instruments[dest].managed:
            skips.append(dict(symbol=s, reason="excluded instrument"))
            continue
        mapped[dest] = w if instruments[dest].opening else ZERO
        if not instruments[dest].opening:
            skips.append(dict(symbol=dest, reason="new exposure blocked"))
    fixed = account.open_orders | account.conditional | {
        s for s, q in account.positions.items() if q and
        (s in excluded or s not in instruments or not instruments[s].managed)}
    # Orders already in the account may fill independently; never add competing orders.
    blocked = account.open_orders | account.conditional
    original = sum((abs(w) for s, w in mapped.items() if s not in blocked), ZERO)
    kept, counted = {}, set(fixed)
    for s in sorted(mapped, key=lambda x: (-abs(mapped[x]), x)):
        if s in blocked:
            skips.append(dict(symbol=s, reason="existing open or conditional order"))
        elif not mapped[s] or len(counted | {s}) <= cfg.max_symbols:
            kept[s] = mapped[s]
            if mapped[s]:
                counted.add(s)
        else:
            skips.append(dict(symbol=s, reason="symbol cap"))
    after = sum(map(abs, kept.values()), ZERO)
    if cfg.cap_rescale and after:
        kept = {s: w * original / after for s, w in kept.items()}
    equity = number(account.equity)
    if equity <= 0:
        raise ValueError("account equity must be positive")
    capital = min(equity, cfg.capital_usdt) if cfg.capital_usdt is not None else equity
    notionals = {s: w * capital for s, w in kept.items()}
    before = sum(map(abs, notionals.values()), ZERO)
    scale = min(Decimal(1), cfg.max_gross_usdt / before) if before else Decimal(1)
    targets = {}
    for s in set(notionals) | set(account.positions):
        if s in excluded or s in blocked or s not in instruments or not instruments[s].managed:
            continue
        i = instruments[s]
        mark = number(marks[s])
        if mark <= 0:
            raise ValueError("positive mark required")
        targets[s] = floor_step(notionals.get(s, ZERO) * scale / (mark * i.contract), i.step)
    orders = []
    for s, target in targets.items():
        i, pos, mark = instruments[s], number(account.positions.get(s, ZERO)), number(marks[s])
        legs = []
        if pos and pos * target < 0:
            legs = [(-pos, True, 1, "F"), (target, False, 3, "O")]
        elif abs(target) < abs(pos):
            legs = [(target - pos, True, 1, "R")]
        elif target != pos:
            legs = [(target - pos, False, 2 if pos else 3, "I" if pos else "N")]
        for delta, reduce, phase, leg in legs:
            side = "BUY" if delta > 0 else "SELL"
            qty = abs(delta)
            if not reduce:
                qty = min(qty, cfg.max_order_usdt / (mark * i.contract))
            qty = floor_step(qty, i.step)
            chunk = 0
            while qty > 0:
                part = floor_step(min(qty, i.maximum), i.step)
                notional = part * mark * i.contract
                if part < i.minimum or part <= 0 or (notional < i.min_notional and not (reduce and i.reduce_exempt)):
                    skips.append(dict(symbol=s, reason="dust" if reduce else "venue minimum", quantity=str(qty)))
                    break
                price = limit_price(mark, side, i, cfg.max_slippage_bp) if cfg.order_type == "ioc" else None
                orders.append(Order(s, side, part, reduce, phase, leg, notional, price, chunk=chunk))
                qty -= part
                chunk += 1
    orders.sort(key=lambda o: (o.phase, -o.notional if o.phase == 1 else -abs(notionals.get(o.symbol, ZERO)), o.symbol, o.chunk))
    return dict(orders=orders, targets=targets, skips=skips, gross_weights=gross,
                gross_before=before, gross_after=before * scale, scale=scale)
