"""Public-data-only simulated account, settlement ledger and atomic fills."""
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from .common import Account, Fill, ZERO, atomic, read_json, require_access
from .config import number


class PaperVenue:
    production = False

    def __init__(self, public, cfg):
        self.public, self.http, self.cfg = public, public.http, cfg
        self.tag = public.tag
        self.path = Path(cfg.state_dir) / ("paper_" + cfg.venue + ".json")
        self.state = read_json(self.path, dict(cash=str(cfg.paper_equity_usdt), positions={}, marks={},
                                              settled_ms=self.http.timestamp_ms(), fills={}))
        self.initial_cash = number(self.state["cash"])
        self.cost = self.spread = self.funding_cost = self.gross_pnl = ZERO
        self.prices, self.info = None, None
        self.prepared = False

    def begin(self, cut):
        metrics = self.state.get("metrics", {})
        if metrics.get("cut") != cut:
            metrics = dict(cut=cut, baseline=self.state["cash"], cost="0", spread="0", funding="0", gross="0")
        self.state["metrics"] = metrics
        self.cost, self.spread, self.funding_cost, self.gross_pnl = (
            number(metrics[k]) for k in ("cost", "spread", "funding", "gross"))
        self.save()

    def server_time_ms(self):
        return self.public.server_time_ms()

    def instruments(self):
        self.info = self.public.instruments()
        return self.info

    def marks(self):
        self.prices = self.public.marks()
        return self.prices

    def save(self):
        if "metrics" in self.state:
            self.state["metrics"].update(cost=str(self.cost), spread=str(self.spread),
                                         funding=str(self.funding_cost), gross=str(self.gross_pnl))
        atomic(self.path, self.state)

    def account(self):
        if self.prices is None or self.info is None:
            raise ValueError("read instruments and marks before paper account")
        positions = {s: number(q) for s, q in self.state["positions"].items() if number(q)}
        if not self.prepared:
            cash = number(self.state["cash"])
            end = self.http.timestamp_ms()
            for s, q in positions.items():
                if s not in self.prices or s not in self.info:
                    raise ValueError("paper position has no current public price")
                old_mark = number(self.state["marks"][s])
                pnl = q * self.info[s].contract * (self.prices[s] - old_mark)
                self.gross_pnl += pnl
                cash += pnl
            settlements = self.public.funding(list(positions), self.state["settled_ms"], end)
            seen = set()
            for s, t, rate, mark in settlements:
                if (s, t) in seen or not self.state["settled_ms"] < t <= end:
                    continue
                seen.add((s, t))
                amount = positions.get(s, ZERO) * self.info[s].contract * mark * rate
                self.funding_cost += amount
                cash -= amount
            self.state.update(cash=str(cash), marks={s: str(self.prices[s]) for s in positions}, settled_ms=end)
            self.save()
            self.prepared = True
        return Account(number(self.state["cash"]), positions, one_way=True, withdraw=False)

    def place(self, order):
        require_access(self.http.venue, paper=True)
        existing = self.lookup(order.symbol, order.client_id)
        if existing is not None:
            return existing
        self.http.before()
        sign = Decimal(1) if order.side == "BUY" else Decimal(-1)
        mark, i = self.prices[order.symbol], self.info[order.symbol]
        price = mark * (1 + sign * self.cfg.half_spread_bp / 10000)
        if order.price is not None and ((sign > 0 and order.price < price) or (sign < 0 and order.price > price)):
            fill = Fill("canceled")
        else:
            q = order.quantity
            old = number(self.state["positions"].get(order.symbol, "0"))
            if order.reduce_only:
                q = min(q, abs(old)) if old * sign < 0 else ZERO
            fee = q * i.contract * price * self.cfg.taker_fee_bp / 10000
            spread = q * i.contract * abs(price - mark)
            self.cost += fee
            self.spread += spread
            self.state["cash"] = str(number(self.state["cash"]) - fee - spread)
            self.state["positions"][order.symbol] = str(old + sign * q)
            self.state["marks"][order.symbol] = str(mark)
            fill = Fill("filled", q, price)
        self.state["fills"][order.client_id] = asdict(fill)
        self.save()
        return fill

    def lookup(self, symbol, client_id):
        data = self.state["fills"].get(client_id)
        return Fill(data["state"], number(data["quantity"]), number(data["average"])) if data else None

    def daily(self, previous, turnover):
        return dict(gross=self.gross_pnl / previous, cost=(self.cost + self.spread) / previous, impact=ZERO,
                    funding=-self.funding_cost / previous, funding_cov=Decimal(1))
