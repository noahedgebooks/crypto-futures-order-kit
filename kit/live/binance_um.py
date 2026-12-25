"""Binance USD-M: base quantities, explicit STP and separate Algo-order reads."""
from urllib.parse import urlencode
from .common import Adapter, Account, Instrument, Fill, VenueError, ZERO, bool_flag, checked, digest, fill_state, symbol_ok
from .config import number as D


class BinanceUM(Adapter):
    def wire_id(self, client_id):
        return "x-" + self.tag + client_id if self.tag else client_id

    def sign(self, method, path, params, private):
        p, headers = dict(params), {}
        if private:
            p.update(timestamp=self.http.timestamp_ms(), recvWindow=5000)
            headers["X-MBX-APIKEY"] = self.credentials.identity
        query = urlencode({k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in p.items()})
        if private:
            query += "&signature=" + digest(self.credentials.signing, query)
        return "", headers, query

    def server_time_ms(self):
        return int(self.request("GET", "/fapi/v1/time")["serverTime"])

    def instruments(self):
        raw = self.request("GET", "/fapi/v1/exchangeInfo")
        marks = self.marks()
        out = {}
        for p in raw["symbols"]:
            if not symbol_ok(p["symbol"]):
                continue  # Unmanaged account names still count through Account.counted().
            fs = {f["filterType"]: f for f in p["filters"]}
            lot = fs.get("MARKET_LOT_SIZE", fs.get("LOT_SIZE"))
            if lot is None or D(lot["stepSize"]) <= 0:
                lot = fs["LOT_SIZE"]
            managed = (p.get("contractType") == "PERPETUAL" and p.get("underlyingType") == "COIN" and
                       p.get("marginAsset") == "USDT" and p.get("quoteAsset") == "USDT" and
                       p.get("underlyingSubType", []) not in (["INDEX"], ["STOCK"]))
            control = fs.get("POSITION_RISK_CONTROL", {}).get("positionControlSide", "NONE")
            # Perpetuals carry a far-future deliveryDate (production 4133404800000; the demo host showed 4133404802000 on
            # 2026-11-09); dated contracts expire within months, so "after 2100-01-01 UTC" is the perpetual test.
            opening = (p.get("status") == "TRADING" and type(p.get("deliveryDate")) is int and p["deliveryDate"] >= 4102444800000
                       and control == "NONE")
            band, mark = fs.get("PERCENT_PRICE", {}), marks.get(p["symbol"])
            try:
                out[p["symbol"]] = Instrument(p["symbol"], p["baseAsset"], D(lot["stepSize"]), D(lot["minQty"]),
                    D(lot["maxQty"]), D(fs["PRICE_FILTER"]["tickSize"]), D(fs.get("MIN_NOTIONAL", {}).get("notional", 0)),
                    managed=managed, opening=opening, reduce_exempt=True,
                    buy_limit=mark * D(band["multiplierUp"]) if mark and band else None,
                    sell_limit=mark * D(band["multiplierDown"]) if mark and band else None)
            except ValueError:
                # One malformed exchange row (seen 2026-11-09 on the demo host: ELSAUSDT, PENDING_TRADING, tickSize "0") must not stop
                # every run; the symbol stays unmanaged like other unsupported names, and its positions still count through
                # Account.counted().
                continue
        return out

    def marks(self):
        return {r["symbol"]: D(r["markPrice"]) for r in self.request("GET", "/fapi/v1/premiumIndex")}

    def account(self):
        mode = self.request("GET", "/fapi/v1/positionSide/dual", private=True)
        balance = self.request("GET", "/fapi/v3/account", private=True)
        pos = self.request("GET", "/fapi/v3/positionRisk", private=True)
        orders = self.request("GET", "/fapi/v1/openOrders", private=True)
        algo = self.request("GET", "/fapi/v1/openAlgoOrders", private=True)
        if not isinstance(algo, list):
            algo = algo["orders"]
        # The production permission endpoint belongs to the same venue, never used in demo.
        perms = self.request("GET", "/sapi/v1/account/apiRestrictions", private=True,
                             host="api.binance.com") if not self.demo else {}
        withdraw = None
        if "enableWithdrawals" in perms:
            # Withdrawals and both transfer permissions can move money out of the trading account.
            withdraw = any(bool_flag(perms[k]) for k in
                           ("enableWithdrawals", "enableInternalTransfer", "permitsUniversalTransfer") if k in perms)
        elif self.demo:
            withdraw = False  # The demo host holds fake money and has no withdrawal path.
        futures = bool_flag(perms["enableFutures"]) if "enableFutures" in perms else None
        positions = {}
        one_way = not bool_flag(mode["dualSidePosition"])
        for r in pos:
            if r.get("positionSide") != "BOTH":
                one_way = False
            positions[r["symbol"]] = positions.get(r["symbol"], ZERO) + D(r["positionAmt"])
        return Account(D(balance["totalMarginBalance"]), positions, {r["symbol"] for r in orders},
                       {r["symbol"] for r in algo}, one_way, withdraw,
                       supported=not bool(balance.get("portfolioMargin", False)), futures=futures)

    # Basis strategy reads (docs/BASIS.md): all private, read-only except set_multi_assets.
    def multi_assets(self):
        return bool_flag(self.request("GET", "/fapi/v1/multiAssetsMargin", private=True)["multiAssetsMargin"])

    def set_multi_assets(self, on):
        r = self.request("POST", "/fapi/v1/multiAssetsMargin", dict(multiAssetsMargin=bool(on)), True)
        code = str(r.get("code", "response")) if isinstance(r, dict) else "response"
        if code not in ("200", "0"):
            raise VenueError(400, code if code.lstrip("-").isdigit() else "response")

    def wallet(self):
        b = self.request("GET", "/fapi/v3/account", private=True)
        return dict(assets={a["asset"]: D(a["walletBalance"]) for a in b["assets"]},
                    margin_balance=D(b["totalMarginBalance"]), maint_margin=D(b["totalMaintMargin"]))

    def funding_received(self, since_ms, end_ms):
        """Sum of FUNDING_FEE income rows (positive = received), in the account's USD terms."""
        total, cursor = ZERO, since_ms
        while True:
            rows = self.request("GET", "/fapi/v1/income", dict(incomeType="FUNDING_FEE", startTime=cursor,
                                                              endTime=end_ms, limit=1000), True)
            total += sum((D(r["income"]) for r in rows), ZERO)
            if len(rows) < 1000:
                return total
            nxt = max(int(r["time"]) for r in rows) + 1
            if nxt <= cursor:
                raise ValueError("income pagination stalled")
            cursor = nxt

    def funding_rate(self, symbol):
        return D(self.request("GET", "/fapi/v1/premiumIndex", dict(symbol=symbol))["lastFundingRate"])

    def parameters(self, o):
        p = dict(symbol=o.symbol, side=o.side, quantity=format(o.quantity, "f"), reduceOnly=o.reduce_only,
                 type="LIMIT" if o.price is not None else "MARKET", newClientOrderId=self.wire_id(o.client_id),
                 newOrderRespType="RESULT", selfTradePreventionMode="EXPIRE_TAKER")
        if o.price is not None:
            p.update(price=format(o.price, "f"), timeInForce="IOC")
        return p

    def parse_fill(self, r):
        q = D(r.get("executedQty", 0))
        state = fill_state(r["status"])
        if state in ("canceled", "expired") and q:
            state = "partial"
        return Fill(state, q, D(r.get("avgPrice", 0)))

    def place(self, o):
        return self.resolve(o, self.parse_fill(checked(self.request("POST", "/fapi/v1/order", self.parameters(o), True))))

    def validate(self, o):
        checked(self.request("POST", "/fapi/v1/order/test", self.parameters(o), True))
        return Fill("filled")  # Test endpoint matches nothing and reports no fills.

    def lookup(self, symbol, client_id):
        try:
            return self.parse_fill(self.request("GET", "/fapi/v1/order",
                                   dict(symbol=symbol, origClientOrderId=self.wire_id(client_id)), True))
        except VenueError as e:
            if e.code == "-2013":
                return None
            raise

    def funding(self, symbols, since_ms, end_ms):
        out = []
        for s in symbols:
            cursor = since_ms + 1
            while cursor <= end_ms:
                rows = self.request("GET", "/fapi/v1/fundingRate", dict(symbol=s, startTime=cursor, endTime=end_ms, limit=1000))
                for r in rows:
                    out.append((s, int(r["fundingTime"]), D(r["fundingRate"]), D(r["markPrice"])))
                if len(rows) < 1000:
                    break
                nxt = max(int(r["fundingTime"]) for r in rows) + 1
                if nxt <= cursor:
                    raise ValueError("funding pagination stalled")
                cursor = nxt
        return out
