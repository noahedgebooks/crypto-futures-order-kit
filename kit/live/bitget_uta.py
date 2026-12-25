"""Bitget UTA v3 wire contract; synthetic coverage, NOT YET VERIFIED on an account."""
from urllib.parse import urlencode
from .common import Adapter, Account, Instrument, Fill, VenueError, ZERO, checked, digest, dumps, fill_state
from .config import number as D

# Single contract table. High = owner's read-only observation; medium = endpoint family/signing
# supplied by owner; low = offline schema assumption. No fallback to classic private endpoints.
# All paths are relative to /api/v3/. Validate these assumptions before using an account.
API = {
    "uid": dict(path="account/info", fields=("userId",), parent="parentId", confidence="high (parent: low)"),
    "time": dict(path="public/time", fields=("serverTime",), confidence="medium path; low field"),
    "instruments": dict(path="market/instruments", params={"category": "USDT-FUTURES"},
        fields=("symbol", "baseCoin", "quoteCoin", "type", "isRwa", "symbolStatus", "limitOpenTime", "offTime",
                "quantityMultiplier", "minOrderQty", "maxMarketOrderQty", "priceMultiplier", "minOrderAmount"),
        perpetual="perpetual", crypto="NO", normal="normal", no_schedule="-1", quote="USDT",
        confidence="medium path/category; low fields/enums"),
    "marks": dict(path="market/tickers", params={"category": "USDT-FUTURES"},
        fields=("symbol", "markPrice"), confidence="medium path/category; low fields"),
    "settings": dict(path="account/settings", fields=("holdMode", "marginMode"),
        one_way="one_way_mode", hedge="hedge_mode", cross="crossed", confidence="medium path; low fields/enums"),
    "assets": dict(path="account/assets", fields=("accountEquity", "assetList"),
        asset_fields=("coin", "equity"), coin="USDT", confidence="medium path; low fields"),
    "positions": dict(path="position/current-position", params={"category": "USDT-FUTURES"},
        fields=("symbol", "total", "holdSide", "holdMode", "marginMode"),
        long="long", short="short", rows="list", cursor="endId", limit="limit", after="idLessThan",
        confidence="medium path/category; low fields/pagination"),
    "orders": dict(path="trade/unfilled-orders", params={"category": "USDT-FUTURES"},
        fields=("symbol",), rows="list", cursor="endId", limit="limit", after="idLessThan",
        confidence="low path/fields/pagination"),
    "conditional": dict(path="trade/unfilled-strategy-orders", params={"category": "USDT-FUTURES"},
        fields=("symbol",), rows="list", cursor="endId", limit="limit", after="idLessThan",
        confidence="low path/coverage of all TP/SL/trailing orders/fields/pagination"),
    "place": dict(path="trade/place-order", params={"category": "USDT-FUTURES"},
        fields=("orderId", "clientOid"), symbol="symbol", quantity="qty", side="side", kind="orderType",
        reduce="reduceOnly", client="clientOid", price="price", force="timeInForce",
        market="market", limit="limit", ioc="ioc", yes="yes", no="no",
        confidence="medium path/category; low fields/enums"),
    "lookup": dict(path="trade/order-info", params={"category": "USDT-FUTURES"},
        fields=("symbol", "clientOid", "orderStatus", "cumExecQty", "avgPrice"),
        symbol="symbol", client="clientOid", absent="43025", confidence="medium path; low fields/absent code"),
    "funding": dict(path=None, fields=(), confidence="unverified: refuse held-position paper settlement"),
}


def required(record, fields):
    if not isinstance(record, dict) or any(k not in record or record[k] is None or record[k] == "" for k in fields):
        raise ValueError("Bitget UTA response lacks required fields")
    return record


class BitgetUTA(Adapter):
    def sign(self, method, path, params, private):
        query = urlencode(params) if method == "GET" else ""
        body = dumps(params) if method == "POST" else ""
        headers = {"Content-Type": "application/json"}
        if self.demo:
            headers["paptrading"] = "1"
        if private:
            stamp = str(self.http.timestamp_ms())
            message = stamp + method + path + ("?" + query if query else "") + body
            headers.update({"ACCESS-KEY": self.credentials.identity, "ACCESS-TIMESTAMP": stamp,
                            "ACCESS-SIGN": digest(self.credentials.signing, message, True),
                            "ACCESS-PASSPHRASE": self.credentials.phrase})
            if method == "POST" and self.tag:
                headers["X-CHANNEL-API-CODE"] = self.tag
        return body, headers, query

    def call(self, name, params=None, private=False, method="GET"):
        contract = API[name]
        p = dict(contract.get("params", {}))
        p.update(params or {})
        reply = self.request(method, "/api/v3/" + contract["path"], p, private)
        required(reply, ("code",))
        checked(reply, success="00000")
        return required(reply, ("data",))["data"]

    def server_time_ms(self):
        value = D(required(self.call("time"), API["time"]["fields"])[API["time"]["fields"][0]])
        if value <= 0 or value != int(value):
            raise ValueError("invalid Bitget UTA server time")
        return int(value)

    def rows(self, name):
        rows = self.call(name)
        if not isinstance(rows, list):
            raise ValueError("Bitget UTA expected a list")
        return [required(r, API[name]["fields"]) for r in rows]

    def instruments(self):
        out, c = {}, API["instruments"]
        for r in self.rows("instruments"):
            symbol, base, quote, kind, rwa, status, start, end, step, minimum, maximum, tick, notional = (
                r[k] for k in c["fields"])
            if symbol in out or D(notional) < 0:
                raise ValueError("invalid Bitget UTA instrument")
            out[symbol] = Instrument(symbol, base, D(step), D(minimum), D(maximum), D(tick), D(notional),
                managed=quote == c["quote"] and kind == c["perpetual"] and rwa == c["crypto"],
                opening=status == c["normal"] and str(start) == c["no_schedule"] and str(end) == c["no_schedule"])
        if not out:
            raise ValueError("Bitget UTA instruments empty")
        return out

    def marks(self):
        out = {}
        symbol, price = API["marks"]["fields"]
        for r in self.rows("marks"):
            if r[symbol] in out or D(r[price]) <= 0:
                raise ValueError("invalid Bitget UTA mark")
            out[r[symbol]] = D(r[price])
        return out

    def paged(self, name):
        c, out, seen, cursor = API[name], [], set(), None
        for _ in range(100):
            params = {c["limit"]: 100}
            if cursor:
                params[c["after"]] = cursor
            reply = self.call(name, params, True)
            required(reply, (c["rows"],))
            if c["cursor"] not in reply or not isinstance(reply[c["rows"]], list):
                raise ValueError("Bitget UTA pagination unverifiable")
            rows, nxt = reply[c["rows"]], reply[c["cursor"]]
            out.extend(required(r, c["fields"]) for r in rows)
            if nxt in (None, "") and len(rows) < 100:
                return out
            if not rows or not isinstance(nxt, str) or not nxt or nxt in seen:
                break
            seen.add(nxt)
            cursor = nxt
        raise ValueError("Bitget UTA pagination incomplete")

    def account(self):
        settings = required(self.call("settings", private=True), API["settings"]["fields"])
        assets = required(self.call("assets", private=True), API["assets"]["fields"])
        mode, margin = (settings[k] for k in API["settings"]["fields"])
        equity, coins = (assets[k] for k in API["assets"]["fields"])
        if mode not in (API["settings"]["one_way"], API["settings"]["hedge"]) or not isinstance(coins, list) or not coins:
            raise ValueError("Bitget UTA account settings unverifiable")
        supported = margin == API["settings"]["cross"]
        for coin in coins:
            required(coin, API["assets"]["asset_fields"])
            currency, value = (coin[k] for k in API["assets"]["asset_fields"])
            supported &= D(value) == 0 or currency == API["assets"]["coin"]
        positions, orders, conditional = (self.paged(name) for name in ("positions", "orders", "conditional"))
        pos, one = {}, mode == API["settings"]["one_way"]
        for r in positions:
            symbol, quantity, side, hold_mode, margin_mode = (r[k] for k in API["positions"]["fields"])
            if side not in (API["positions"]["long"], API["positions"]["short"]) or D(quantity) < 0 or symbol in pos:
                raise ValueError("Bitget UTA position side/quantity unverifiable")
            pos[symbol] = D(quantity) * (-1 if side == API["positions"]["short"] else 1)
            one &= hold_mode == API["settings"]["one_way"]
            supported &= margin_mode == API["settings"]["cross"]
        return Account(D(equity), pos, {r[API["orders"]["fields"][0]] for r in orders},
                       {r[API["conditional"]["fields"][0]] for r in conditional}, one, None, supported=supported)

    def parameters(self, order):
        c = API["place"]
        p = dict(c["params"])
        p.update({c["symbol"]: order.symbol, c["quantity"]: format(order.quantity, "f"),
                  c["side"]: order.side.lower(), c["kind"]: c["market"] if order.price is None else c["limit"],
                  c["reduce"]: c["yes"] if order.reduce_only else c["no"], c["client"]: order.client_id})
        if order.price is not None:
            p.update({c["price"]: format(order.price, "f"), c["force"]: c["ioc"]})
        return p

    def place(self, order):
        try:
            reply = self.call("place", self.parameters(order), True, "POST")
            required(reply, API["place"]["fields"])
            if reply[API["place"]["client"]] != order.client_id:
                raise ValueError("Bitget UTA order acknowledgement mismatch")
            return self.resolve(order, Fill("unknown"))
        except (ValueError, TypeError, KeyError):
            # A malformed acknowledgement/fill cannot prove a submitted order was refused.
            raise VenueError(200, "transport") from None

    def parse_fill(self, reply, symbol, client_id):
        required(reply, API["lookup"]["fields"])
        s, cid, status, quantity, average = (reply[k] for k in API["lookup"]["fields"])
        q, avg, state = D(quantity), D(average), fill_state(status)
        if s != symbol or cid != client_id or q < 0 or avg < 0 or (q and avg <= 0) or (state == "filled" and not q):
            raise ValueError("invalid Bitget UTA order state")
        return Fill("partial" if q and state == "canceled" else state, q, avg)

    def lookup(self, symbol, client_id):
        c = API["lookup"]
        try:
            return self.parse_fill(self.call("lookup", {c["symbol"]: symbol, c["client"]: client_id}, True), symbol, client_id)
        except VenueError as error:
            if error.code == c["absent"]:
                return None
            raise

    def funding(self, symbols, since_ms, end_ms):
        # shortcut: no verified UTA settlement-mark contract, add only after independent verification.
        if symbols and end_ms > since_ms:
            raise ValueError("Bitget UTA paper funding settlement is unverified")
        return []
