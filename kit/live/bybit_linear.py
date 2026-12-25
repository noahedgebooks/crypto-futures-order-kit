"""Bybit USDT linear, V5 header signing and cursor-complete account reads."""
from urllib.parse import urlencode
from .common import Adapter, Account, Instrument, Fill, VenueError, ZERO, checked, digest, dumps, fill_state
from .config import number as D


class BybitLinear(Adapter):
    def sign(self, method, path, params, private):
        query = urlencode(params) if method == "GET" else ""
        body = dumps(params) if method == "POST" else ""
        h = {"Content-Type": "application/json"}
        if private:
            stamp, window = str(self.http.timestamp_ms()), "5000"
            message = stamp + self.credentials.identity + window + (query if method == "GET" else body)
            h.update({"X-BAPI-API-KEY": self.credentials.identity, "X-BAPI-TIMESTAMP": stamp,
                      "X-BAPI-RECV-WINDOW": window, "X-BAPI-SIGN": digest(self.credentials.signing, message)})
            if method == "POST" and self.tag:
                h["Referer"] = self.tag
        return body, h, query

    def get(self, path, params=None, private=False):
        return checked(self.request("GET", "/v5/" + path, params, private), "retCode")["result"]

    def server_time_ms(self):
        return int(self.get("market/time")["timeNano"]) // 1000000

    def paged(self, path, params, private=False):
        out, cursor = [], ""
        for _ in range(100):
            p = dict(params, limit=200)
            if cursor:
                p["cursor"] = cursor
            r = self.get(path, p, private)
            out.extend(r["list"])
            nxt = r.get("nextPageCursor", "")
            if not nxt:
                return out
            if nxt == cursor:
                break
            cursor = nxt
        raise ValueError("venue pagination incomplete")

    def instruments(self):
        out = {}
        for r in self.paged("market/instruments-info", dict(category="linear")):
            lot = r["lotSizeFilter"]
            managed = (r.get("contractType") == "LinearPerpetual" and r.get("settleCoin") == "USDT" and
                       r.get("quoteCoin") == "USDT" and r.get("isPreListing") is False and
                       r.get("symbolType") in ("", "innovation"))
            out[r["symbol"]] = Instrument(r["symbol"], r["baseCoin"], D(lot["qtyStep"]), D(lot["minOrderQty"]),
                D(lot["maxMktOrderQty"]), D(r["priceFilter"]["tickSize"]), D(lot["minNotionalValue"]),
                managed=managed, opening=r.get("status") == "Trading" and str(r.get("deliveryTime")) == "0")
        return out

    def marks(self):
        return {r["symbol"]: D(r["markPrice"]) for r in self.get("market/tickers", dict(category="linear"))["list"]}

    def account(self):
        b = self.get("account/wallet-balance", dict(accountType="UNIFIED"), True)["list"][0]
        positions = self.paged("position/list", dict(category="linear", settleCoin="USDT"), True)
        orders = self.paged("order/realtime", dict(category="linear", settleCoin="USDT", openOnly=0), True)
        config = self.get("account/info", private=True)
        permissions = self.get("user/query-api", private=True).get("permissions")
        withdraw = None
        if isinstance(permissions, dict) and "Wallet" in permissions:
            withdraw = any("withdraw" in str(x).lower() or "submembertransfer" in str(x).lower()
                           for v in permissions.values() for x in v)
        pos = {}
        for r in positions:
            q = D(r["size"]) * (-1 if r.get("side") == "Sell" else 1)
            pos[r["symbol"]] = pos.get(r["symbol"], ZERO) + q
        conditional = {r["symbol"] for r in orders if r.get("stopOrderType")}
        return Account(D(b["totalEquity"]), pos, {r["symbol"] for r in orders}, conditional,
                       all(r.get("positionIdx") == 0 for r in positions), withdraw,
                       config.get("marginMode") in ("REGULAR_MARGIN", "ISOLATED_MARGIN"))

    def parameters(self, o):
        p = dict(category="linear", symbol=o.symbol, side=o.side.title(), qty=format(o.quantity, "f"),
                 orderType="Limit" if o.price is not None else "Market", positionIdx=0,
                 reduceOnly=o.reduce_only, orderLinkId=o.client_id)
        if o.price is not None:
            p.update(price=format(o.price, "f"), timeInForce="IOC")
        return p

    def parse_fill(self, r):
        q, state = D(r.get("cumExecQty", 0)), fill_state(r["orderStatus"])
        return Fill("partial" if q and state in ("canceled", "expired") else state, q, D(r.get("avgPrice") or 0))

    def place(self, o):
        checked(self.request("POST", "/v5/order/create", self.parameters(o), True), "retCode")
        return self.resolve(o, Fill("unknown"))

    def lookup(self, symbol, client_id):
        p = dict(category="linear", symbol=symbol, orderLinkId=client_id)
        rows = self.get("order/realtime", p, True)["list"]
        if not rows:
            rows = self.get("order/history", p, True)["list"]
        if not rows:
            # Since 2026-12-03 Bybit leaves these three out unless they are named, and naming them hides partial fills: ask second.
            rows = self.get("order/history", dict(p, orderStatus="Cancelled,Rejected,Deactivated"), True)["list"]
        return self.parse_fill(rows[0]) if rows else None

    def funding(self, symbols, since_ms, end_ms):
        out = []
        for s in symbols:
            end = end_ms
            for _ in range(100):
                rows = self.get("market/funding/history", dict(category="linear", symbol=s, startTime=since_ms + 1,
                                endTime=end, limit=200))["list"]
                for r in rows:
                    t = int(r["fundingRateTimestamp"])
                    if since_ms < t <= end_ms:
                        bars = self.get("market/mark-price-kline", dict(category="linear", symbol=s, interval="1",
                                        start=t, end=t + 59999, limit=1))["list"]
                        if not bars or int(bars[0][0]) != t:
                            raise ValueError("settlement mark unavailable")
                        out.append((s, t, D(r["fundingRate"]), D(bars[0][1])))
                if len(rows) < 200 or min(int(r["fundingRateTimestamp"]) for r in rows) <= since_ms:
                    break
                nxt = min(int(r["fundingRateTimestamp"]) for r in rows) - 1
                if nxt >= end:
                    raise ValueError("funding pagination stalled")
                end = nxt
            else:
                raise ValueError("funding history incomplete")
        return out
