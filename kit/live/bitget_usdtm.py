"""Bitget USDT-M, explicit cross margin and one-way account checks."""
from urllib.parse import urlencode
from .common import Adapter, Account, Instrument, Fill, VenueError, ZERO, checked, digest, dumps, fill_state
from .config import number as D

PRODUCT = {"productType": "USDT-FUTURES"}


class BitgetUSDTM(Adapter):
    def sign(self, method, path, params, private):
        query = urlencode(params) if method == "GET" else ""
        body = dumps(params) if method == "POST" else ""
        h = {"Content-Type": "application/json"}
        if self.demo:
            h["paptrading"] = "1"
        if private:
            stamp = str(self.http.timestamp_ms())
            message = stamp + method + path + ("?" + query if query else "") + body
            h.update({"ACCESS-KEY": self.credentials.identity, "ACCESS-TIMESTAMP": stamp,
                      "ACCESS-SIGN": digest(self.credentials.signing, message, True),
                      "ACCESS-PASSPHRASE": self.credentials.phrase})
            if method == "POST" and self.tag:
                h["X-CHANNEL-API-CODE"] = self.tag
        return body, h, query

    def get(self, path, params=None, private=False):
        return checked(self.request("GET", "/api/v2/" + path, params, private), success="00000")["data"]

    def server_time_ms(self):
        return int(self.get("public/time")["serverTime"])

    def instruments(self):
        out = {}
        for r in self.get("mix/market/contracts", PRODUCT):
            managed = r.get("symbolType") == "perpetual" and r.get("isRwa") == "NO" and r.get("quoteCoin") == "USDT"
            opening = r.get("symbolStatus") == "normal" and str(r.get("limitOpenTime")) == "-1" and str(r.get("offTime")) == "-1"
            tick = D(r["priceEndStep"]) * D(10) ** -int(r["pricePlace"])
            out[r["symbol"]] = Instrument(r["symbol"], r["baseCoin"], D(r["sizeMultiplier"]), D(r["minTradeNum"]),
                D(r["maxMarketOrderQty"]), tick, D(r["minTradeUSDT"]), managed=managed, opening=opening)
        return out

    def marks(self):
        return {r["symbol"]: D(r["markPrice"]) for r in self.get("mix/market/tickers", PRODUCT)}

    def paged(self, path, field):
        out, cursor = [], None
        for _ in range(100):
            p = dict(PRODUCT, limit=100)
            if path.endswith("orders-plan-pending"):
                p["planType"] = "normal_plan"
                p["size"] = 100
            if cursor:
                p["idLessThan"] = cursor
            r = self.get(path, p, True)
            rows = r[field] or []
            out.extend(rows)
            nxt = r.get("endId")
            if len(rows) < 100:
                return out
            if not nxt or nxt == cursor:
                break
            cursor = nxt
        raise ValueError("account pagination incomplete")

    def account(self):
        balances = self.get("mix/account/accounts", PRODUCT, True)
        b = next(r for r in balances if r["marginCoin"] == "USDT")
        cfg = self.get("mix/account/account", dict(PRODUCT, symbol="BTCUSDT", marginCoin="USDT"), True)
        positions = self.get("mix/position/all-position", dict(PRODUCT, marginCoin="USDT"), True)
        orders = self.paged("mix/order/orders-pending", "entrustedList")
        algo = self.paged("mix/order/orders-plan-pending", "entrustedList")
        # A separate TPSL query counts conditional-only symbols too.
        extra = self.get("mix/order/orders-plan-pending", dict(PRODUCT, planType="profit_loss", size=100), True)
        if len(extra.get("entrustedList") or []) >= 100:
            raise ValueError("TPSL pagination cannot be verified")
        algo.extend(extra.get("entrustedList") or [])
        trailing = self.get("mix/order/orders-plan-pending", dict(PRODUCT, planType="track_plan", size=100), True)
        if len(trailing.get("entrustedList") or []) >= 100:
            raise ValueError("trailing-order pagination cannot be verified")
        algo.extend(trailing.get("entrustedList") or [])
        pos = {}
        for r in positions:
            q = D(r["total"]) * (-1 if r.get("holdSide") == "short" else 1)
            pos[r["symbol"]] = pos.get(r["symbol"], ZERO) + q
        one = cfg.get("posMode") == "one_way_mode" and all(r.get("posMode") == "one_way_mode" for r in positions)
        return Account(D(b["accountEquity"]), pos, {r["symbol"] for r in orders},
                       {r["symbol"] for r in algo}, one, None, supported=cfg.get("assetMode") in ("single", "single_asset"))

    def parameters(self, o):
        p = dict(PRODUCT, symbol=o.symbol, marginMode="crossed", marginCoin="USDT", size=format(o.quantity, "f"),
                 side=o.side.lower(), orderType="limit" if o.price is not None else "market",
                 reduceOnly="YES" if o.reduce_only else "NO", clientOid=o.client_id)
        if o.price is not None:
            p.update(price=format(o.price, "f"), force="ioc")
        return p

    def place(self, o):
        checked(self.request("POST", "/api/v2/mix/order/place-order", self.parameters(o), True), success="00000")
        return self.resolve(o, Fill("unknown"))

    def parse_fill(self, r):
        q, state = D(r.get("baseVolume", 0)), fill_state(r["state"])
        return Fill("partial" if q and state == "canceled" else state, q, D(r.get("priceAvg") or 0))

    def lookup(self, symbol, client_id):
        try:
            r = self.get("mix/order/detail", dict(PRODUCT, symbol=symbol, clientOid=client_id), True)
            return self.parse_fill(r) if r else None
        except VenueError as e:
            if e.code == "43025":
                return None
            raise

    def funding(self, symbols, since_ms, end_ms):
        out = []
        for s in symbols:
            for page in range(1, 101):
                rows = self.get("mix/market/history-fund-rate", dict(PRODUCT, symbol=s, pageSize=100, pageNo=page))
                for r in rows:
                    t = int(r["fundingTime"])
                    if since_ms < t <= end_ms:
                        bars = self.get("mix/market/history-mark-candles", dict(PRODUCT, symbol=s, granularity="1m",
                                        startTime=t, endTime=t + 60000, limit=1))
                        if not bars or int(bars[0][0]) != t:
                            raise ValueError("settlement mark unavailable")
                        out.append((s, t, D(r["fundingRate"]), D(bars[0][1])))
                if len(rows) < 100 or min(int(r["fundingTime"]) for r in rows) <= since_ms:
                    break
            else:
                raise ValueError("funding history incomplete")
        return out
