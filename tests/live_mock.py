"""Deterministic HTTP-level exchange with an in-memory account and injected wire faults."""
import copy
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kit.live.common import APPROVED, PAPER_APPROVED, ZERO, VenueError, dumps, credential_fingerprint
from kit.live.config import Settings, number as D
from kit.live.http import Transport
from kit.live.keys import Credentials
from kit.live.run import adapter

CUT = "2026-11-02T00:00:00Z"
EPOCH = datetime(2026, 11, 2, 0, 0, 31, tzinfo=timezone.utc).timestamp()
MARKERS = ("fake-id-marker", "fake-signing-marker", "fake-phrase-marker")


class MockExchange:
    def __init__(self, venue):
        self.venue = venue
        self.t, self.offset = EPOCH, 0
        self.rows = json.loads((ROOT / "tests" / "fixtures" / "live" / (venue + ".json")).read_text())
        self.positions, self.orders, self.conditional = {}, set(), set()
        self.equity = D(1000)
        self.one_way, self.withdraw, self.supported = True, False, True
        self.requests, self.placed, self.fills, self.faults = [], [], {}, []
        self.lookup_fails = False
        self.headers = {}
        self.on_send = None
        self.funding_rows = []
        self.prices = {}

    def sleep(self, seconds):
        self.t += seconds

    def symbol(self, base):
        return base + ("-USDT-SWAP" if self.venue == "okx_swap" else "USDT")

    def instrument(self, symbol):
        return next(r for r in self.rows if r.get("symbol", r.get("instId")) == symbol)

    def add_symbols(self, count):
        for n in range(count):
            r = copy.deepcopy(self.rows[1])
            base, s = "S%02d" % n, self.symbol("S%02d" % n)
            for key in ("symbol", "instId"):
                if key in r:
                    r[key] = s
            for key in ("baseAsset", "baseCoin", "ctValCcy"):
                if key in r:
                    r[key] = base
            self.rows.append(r)

    def bind(self, state_dir, *, approved=True, **kwargs):
        cfg = Settings(venue=self.venue, state_dir=str(state_dir), **kwargs)
        http = Transport(self.venue, cfg.environment, cfg.host, send=self.send, now=lambda: self.t, monotonic=lambda: self.t,
                         sleep=self.sleep)
        v = adapter(cfg, Credentials(*MARKERS), http)
        if approved:
            # Execution unit tests isolate the gate; access integration tests opt out.
            APPROVED[self.venue, credential_fingerprint(v.credentials)] = float("inf")
            PAPER_APPROVED[self.venue] = float("inf")
        return cfg, v

    def ok(self, data):
        if self.venue == "binance_um":
            return data
        if self.venue == "bybit_linear":
            return dict(retCode=0, result=data)
        return dict(code="00000" if self.venue in ("bitget_usdtm", "bitget_uta") else "0", data=data)

    def fill_reply(self, f):
        state, q, price = f
        if self.venue == "binance_um":
            return dict(status=state, executedQty=str(q), avgPrice=str(price))
        if self.venue == "okx_swap":
            return dict(state=state, accFillSz=str(q), avgPx=str(price))
        if self.venue == "bybit_linear":
            return dict(orderStatus=state, cumExecQty=str(q), avgPrice=str(price))
        if self.venue == "bitget_uta":
            return dict(orderStatus=state, cumExecQty=str(q), avgPrice=str(price))
        return dict(state=state, baseVolume=str(q), priceAvg=str(price))

    def send(self, method, host, path, query, body, headers):
        p = dict(parse_qsl(query)) if query else {}
        if body:
            p.update(json.loads(body))
        self.requests.append(dict(method=method, host=host, path=path, headers=dict(headers), query=query, body=body))
        if self.on_send:
            self.on_send(path)
        r = self.route(method, path, p)
        return 200, self.headers, dumps(self.ok(r))

    def route(self, method, path, p):
        stamp = int(self.t * 1000 + self.offset)
        if self.venue == "bitget_uta":
            if path == "/api/v3/account/settings":
                return dict(holdMode="one_way_mode" if self.one_way else "hedge_mode",
                            marginMode="crossed" if self.supported else "portfolio")
            if path == "/api/v3/account/assets":
                return dict(accountEquity=str(self.equity), assetList=[dict(coin="USDT", equity=str(self.equity))])
            if path == "/api/v3/position/current-position":
                return dict(list=[dict(symbol=s, total=str(abs(q)), holdSide="long" if q >= 0 else "short",
                                      holdMode="one_way_mode" if self.one_way else "hedge_mode",
                                      marginMode="crossed" if self.supported else "portfolio")
                                  for s, q in self.positions.items()], endId="")
            if path in ("/api/v3/trade/unfilled-orders", "/api/v3/trade/unfilled-strategy-orders"):
                symbols = self.orders if path.endswith("/unfilled-orders") else self.conditional
                return dict(list=[dict(symbol=s) for s in sorted(symbols)], endId="")
            if path == "/api/v3/trade/order-info":
                if self.lookup_fails:
                    raise OSError("lookup failed with " + MARKERS[1])
                f = self.fills.get(p["clientOid"])
                if f is None:
                    raise VenueError(400, "43025")
                return dict(self.fill_reply(f), symbol=p["symbol"], clientOid=p["clientOid"])
        if path.endswith("/time"):
            if self.venue == "binance_um":
                return dict(serverTime=stamp)
            if self.venue == "bybit_linear":
                return dict(timeNano=str(stamp * 1000000))
            if self.venue == "okx_swap":
                return [dict(ts=str(stamp))]
            return dict(serverTime=stamp)
        if path.endswith(("/exchangeInfo", "/instruments", "/instruments-info", "/contracts")):
            return dict(symbols=self.rows) if self.venue == "binance_um" else dict(list=self.rows, nextPageCursor="") if self.venue == "bybit_linear" else self.rows
        if path.endswith("/price-limit"):
            return [dict(buyLmt="103", sellLmt="97")]
        if path.endswith(("/premiumIndex", "/mark-price", "/tickers")):
            rows = [dict(symbol=r.get("symbol"), instId=r.get("instId"),
                         markPrice=str(self.prices.get(r.get("symbol", r.get("instId")), 100)),
                         markPx=str(self.prices.get(r.get("symbol", r.get("instId")), 100))) for r in self.rows]
            return dict(list=rows) if self.venue == "bybit_linear" else rows
        if path.endswith("/positionSide/dual"):
            return dict(dualSidePosition=not self.one_way)
        if path.endswith("/apiRestrictions"):
            return dict(enableWithdrawals=self.withdraw, enableFutures=getattr(self, "futures", True),
                        enableInternalTransfer=getattr(self, "transfer", False), permitsUniversalTransfer=False, ipRestrict=True)
        if path.endswith("/account/config"):
            return [dict(posMode="net_mode" if self.one_way else "long_short_mode", acctLv="2" if self.supported else "4",
                         perm="read_only,trade" + (",withdraw" if self.withdraw else ""))]
        if path.endswith("/account/info"):
            return dict(marginMode="REGULAR_MARGIN" if self.supported else "PORTFOLIO_MARGIN")
        if path.endswith("/user/query-api"):
            return dict(permissions=dict(Wallet=["Withdraw"] if self.withdraw else
                                         ["SubMemberTransfer"] if getattr(self, "transfer", False) else []))
        if path.endswith("/account/account"):
            return dict(posMode="one_way_mode" if self.one_way else "hedge_mode", assetMode="single" if self.supported else "union")
        if path.endswith(("/account", "/balance", "/wallet-balance", "/accounts")):
            if self.venue == "binance_um":
                return dict(totalMarginBalance=str(self.equity), portfolioMargin=not self.supported)
            if self.venue == "okx_swap":
                return [dict(totalEq=str(self.equity))]
            if self.venue == "bybit_linear":
                return dict(list=[dict(totalEquity=str(self.equity))])
            return [dict(marginCoin="USDT", accountEquity=str(self.equity))]
        if path.endswith(("/positionRisk", "/positions", "/position/list", "/all-position")):
            rows = []
            for s, q in self.positions.items():
                rows.append(dict(symbol=s, positionAmt=str(q), positionSide="BOTH" if self.one_way else "LONG",
                    instId=s, pos=str(q), posSide="net" if self.one_way else "long", size=str(abs(q)),
                    side="Buy" if q >= 0 else "Sell", positionIdx=0 if self.one_way else 1,
                    total=str(abs(q)), holdSide="long" if q >= 0 else "short", posMode="one_way_mode" if self.one_way else "hedge_mode"))
            return dict(list=rows, nextPageCursor="") if self.venue == "bybit_linear" else rows
        if path.endswith(("/openOrders", "/orders-pending")):
            rows = [dict(symbol=s, instId=s) for s in sorted(self.orders)]
            return dict(entrustedList=rows, endId="") if self.venue == "bitget_usdtm" else rows
        if path.endswith(("/openAlgoOrders", "/orders-algo-pending", "/orders-plan-pending")):
            rows = [dict(symbol=s, instId=s) for s in sorted(self.conditional)]
            return dict(entrustedList=rows, endId="") if self.venue == "bitget_usdtm" else rows
        is_lookup = method == "GET" and path.endswith(("/order", "/realtime", "/history", "/detail"))
        if is_lookup:
            cid = p.get("origClientOrderId", p.get("clOrdId", p.get("orderLinkId", p.get("clientOid"))))
            if cid is None:  # pending Bybit account orders
                rows = [dict(symbol=s, stopOrderType="Stop" if s in self.conditional else "") for s in self.orders | self.conditional]
                return dict(list=rows, nextPageCursor="")
            if self.lookup_fails:
                raise OSError("lookup failed with " + MARKERS[1])
            f = self.fills.get(cid)
            if f is None:
                if self.venue == "binance_um":
                    raise VenueError(400, "-2013")
                return dict(list=[]) if self.venue == "bybit_linear" else [] if self.venue == "okx_swap" else None
            r = self.fill_reply(f)
            return dict(list=[r]) if self.venue == "bybit_linear" else [r] if self.venue == "okx_swap" else r
        if method == "POST":
            return self.place(path, p)
        if path.endswith("/fundingRate"):
            return self.funding_rows
        raise AssertionError("unhandled mock path " + path)

    def place(self, path, p):
        action = self.faults.pop(0) if self.faults else "fill"
        if action == "before_timeout":
            raise TimeoutError(MARKERS[0])
        if action in ("500", "429", "418"):
            raise VenueError(int(action), "http", 2 if action == "429" else 0)
        if action == "clock":
            raise VenueError(400, {"binance_um":"-1021", "okx_swap":"50102", "bybit_linear":"10002", "bitget_usdtm":"40005", "bitget_uta":"40005"}[self.venue])
        if action == "reject":
            raise VenueError(400, "10001")
        if self.venue == "bybit_linear" and not self.one_way:
            raise VenueError(400, "10001")
        cid = p.get("newClientOrderId", p.get("clOrdId", p.get("orderLinkId", p.get("clientOid"))))
        s = p.get("symbol", p.get("instId"))
        q = D(p.get("quantity", p.get("sz", p.get("qty", p.get("size")))))
        self.placed.append(copy.deepcopy(p))
        if path.endswith("/test"):
            return {}
        assert cid not in self.fills, "duplicate matched order"
        q *= D("0.5") if action in ("partial", "expired") else 1
        price = D(100)
        limit = p.get("price", p.get("px"))
        missed = limit is not None and ((p["side"].lower() == "buy" and D(limit) < price) or
                                       (p["side"].lower() == "sell" and D(limit) > price))
        if missed:
            q = ZERO
        signed = q if p["side"].lower() == "buy" else -q
        reduce = p.get("reduceOnly") in (True, "true", "YES", "yes")
        old = self.positions.get(s, ZERO)
        if reduce:
            signed = (min(abs(old), q) if signed > 0 else -min(abs(old), q)) if old * signed < 0 else ZERO
            q = abs(signed)
        self.positions[s] = old + signed
        states = {"binance_um":"FILLED", "okx_swap":"filled", "bybit_linear":"Filled", "bitget_usdtm":"filled", "bitget_uta":"filled"}
        state = states[self.venue]
        if missed:
            state = {"binance_um":"EXPIRED", "okx_swap":"canceled", "bybit_linear":"Cancelled", "bitget_usdtm":"canceled", "bitget_uta":"canceled"}[self.venue]
        if action in ("partial", "expired"):
            state = {"binance_um":"EXPIRED_IN_MATCH", "okx_swap":"canceled", "bybit_linear":"PartiallyFilledCanceled", "bitget_usdtm":"canceled", "bitget_uta":"canceled"}[self.venue]
        self.fills[cid] = (state, q, price)
        if action == "after_timeout":
            raise TimeoutError(MARKERS[2])
        if self.venue == "binance_um":
            return self.fill_reply(self.fills[cid])
        if self.venue == "bitget_uta":
            return dict(orderId="1", clientOid=cid)
        return [dict(sCode="0")] if self.venue == "okx_swap" else dict(orderId="1")


def target(weights, source="own-strategy"):
    return dict(cut=CUT, source=source, weights=weights)


def live_engine(exchange, folder, **kwargs):
    from kit.live.engine import Engine
    # Bitget's permission schema is unverified; tests explicitly exercise the user override.
    if exchange.venue in ("bitget_usdtm", "bitget_uta"):
        kwargs.setdefault("refuse_withdraw_permission", False)
    cfg, v = exchange.bind(folder, **kwargs)
    Path(folder).mkdir(parents=True, exist_ok=True)
    Path(folder, "LIVE_CONFIRM.txt").write_text(cfg.confirmation() + "\n")
    return Engine(cfg, v, "live")
