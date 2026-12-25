"""OKX USDT swaps: sizes are contracts, never base units."""
from datetime import datetime, timezone
from urllib.parse import urlencode
from .common import Adapter, Account, Instrument, Fill, VenueError, ZERO, checked, digest, dumps, fill_state
from .config import number as D


class OKXSwap(Adapter):
    def sign(self, method, path, params, private):
        query = urlencode(params) if method == "GET" else ""
        body = dumps(params) if method == "POST" else ""
        headers = {"Content-Type": "application/json"}
        if self.demo:
            headers["x-simulated-trading"] = "1"
        if private:
            stamp = datetime.fromtimestamp(self.http.timestamp_ms() / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            message = stamp + method + path + ("?" + query if query else "") + body
            headers.update({"OK-ACCESS-KEY": self.credentials.identity, "OK-ACCESS-TIMESTAMP": stamp,
                            "OK-ACCESS-SIGN": digest(self.credentials.signing, message, True),
                            "OK-ACCESS-PASSPHRASE": self.credentials.phrase})
        return body, headers, query

    def get(self, path, params=None, private=False):
        return checked(self.request("GET", "/api/v5/" + path, params, private))["data"]

    def server_time_ms(self):
        return int(self.get("public/time")[0]["ts"])

    def instruments(self, bands=None):
        bands = getattr(self, "order_type", "market") == "ioc" if bands is None else bands
        out = {}
        for r in self.get("public/instruments", dict(instType="SWAP")):
            managed = (r.get("instType") == "SWAP" and r.get("ctType") == "linear" and r.get("settleCcy") == "USDT"
                       and str(r.get("instCategory")) == "1" and r.get("ruleType") == "normal")
            opening = r.get("state") == "live" and not r.get("expTime") and not r.get("upcChg")
            # Bands are read only when available for a managed instrument.
            band = self.get("public/price-limit", dict(instId=r["instId"]))[0] if bands and managed else {}
            out[r["instId"]] = Instrument(r["instId"], r["ctValCcy"], D(r["lotSz"]), D(r["minSz"]),
                D(r["maxMktSz"]), D(r["tickSz"]), contract=D(r["ctVal"]) * D(r["ctMult"]),
                managed=managed, opening=opening, buy_limit=D(band["buyLmt"]) if band.get("buyLmt") else None,
                sell_limit=D(band["sellLmt"]) if band.get("sellLmt") else None)
        return out

    def marks(self):
        return {r["instId"]: D(r["markPx"]) for r in self.get("public/mark-price", dict(instType="SWAP"))}

    def paged(self, path, params, id_field):
        out, cursor = [], None
        for _ in range(100):
            p = dict(params, limit="100")
            if cursor:
                p["after"] = cursor
            rows = self.get(path, p, True)
            out.extend(rows)
            if len(rows) < 100:
                return out
            nxt = rows[-1][id_field]
            if nxt == cursor:
                break
            cursor = nxt
        raise ValueError("account pagination incomplete")

    def account(self):
        cfg = self.get("account/config", private=True)[0]
        b = self.get("account/balance", private=True)[0]
        positions = self.get("account/positions", dict(instType="SWAP"), True)
        orders = self.paged("trade/orders-pending", dict(instType="SWAP"), "ordId")
        algo = []
        for kind in ("conditional", "oco", "trigger", "move_order_stop", "iceberg", "twap"):
            algo.extend(self.paged("trade/orders-algo-pending", dict(ordType=kind, instType="SWAP"), "algoId"))
        one_way = cfg.get("posMode") == "net_mode" and all(r.get("posSide") == "net" for r in positions)
        withdraw = "withdraw" in cfg["perm"].split(",") if "perm" in cfg else None
        pos = {}
        for r in positions:
            pos[r["instId"]] = pos.get(r["instId"], ZERO) + D(r["pos"])
        return Account(D(b["totalEq"]), pos, {r["instId"] for r in orders}, {r["instId"] for r in algo},
                       one_way, withdraw, str(cfg.get("acctLv")) in ("2", "3"))

    def parameters(self, o):
        p = dict(instId=o.symbol, tdMode="cross", side=o.side.lower(), sz=format(o.quantity, "f"),
                 ordType="ioc" if o.price is not None else "market", reduceOnly=o.reduce_only, clOrdId=o.client_id)
        if o.price is not None:
            p["px"] = format(o.price, "f")
        if self.tag:
            p["tag"] = self.tag
        return p

    def parse_fill(self, r):
        q = D(r.get("accFillSz", 0))
        state = fill_state(r["state"])
        return Fill("partial" if q and state == "canceled" else state, q, D(r.get("avgPx") or 0))

    def place(self, o):
        data = checked(self.request("POST", "/api/v5/trade/order", self.parameters(o), True))["data"][0]
        checked(data, "sCode")
        return self.resolve(o, Fill("unknown"))

    def lookup(self, symbol, client_id):
        try:
            rows = self.get("trade/order", dict(instId=symbol, clOrdId=client_id), True)
            return self.parse_fill(rows[0]) if rows else None
        except VenueError as e:
            if e.code == "51603":
                return None
            raise

    def funding(self, symbols, since_ms, end_ms):
        out = []
        for s in symbols:
            before = end_ms + 1
            for _ in range(100):
                rows = self.get("public/funding-rate-history", dict(instId=s, after=before, limit=100))
                for r in rows:
                    t = int(r["fundingTime"])
                    if since_ms < t <= end_ms:
                        candles = self.get("market/history-mark-price-candles", dict(instId=s, bar="1m", after=t + 1, limit=1))
                        if not candles or int(candles[0][0]) != t:
                            raise ValueError("settlement mark unavailable")
                        out.append((s, t, D(r["realizedRate"]), D(candles[0][1])))
                if not rows or min(int(r["fundingTime"]) for r in rows) <= since_ms:
                    break
                nxt = min(int(r["fundingTime"]) for r in rows)
                if nxt >= before:
                    raise ValueError("funding pagination stalled")
                before = nxt
            else:
                raise ValueError("funding history incomplete")
        return out
