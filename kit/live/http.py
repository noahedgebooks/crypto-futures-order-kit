"""The only network boundary: verified HTTPS, fixed hosts, no redirects or proxies."""
import http.client
import json
import ssl
import time
import re
from .common import VenueError

HOSTS = {
    "binance_um": {"production": ("fapi.binance.com", "api.binance.com"),
                   "demo": ("demo-fapi.binance.com",)},
    "okx_swap": {"production": ("www.okx.com", "my.okx.com"), "demo": ("www.okx.com",)},
    "bybit_linear": {"production": ("api.bybit.com",), "demo": ("api-demo.bybit.com",)},
    "bitget_usdtm": {"production": ("api.bitget.com",), "demo": ("api.bitget.com",)},
    "bitget_uta": {"production": ("api.bitget.com",), "demo": ("api.bitget.com",)},
}


class Transport:
    def __init__(self, venue, environment="production", host="", send=None, now=time.time,
                 monotonic=time.monotonic, sleep=time.sleep, before=None):
        if venue in ("bitget_usdtm", "bitget_uta") and environment == "demo":
            raise ValueError("Bitget demo disabled: production credential refusal is unverified")
        self.allowed = HOSTS[venue][environment]
        self.host = host or self.allowed[0]
        if self.host not in self.allowed:
            raise ValueError("host is not allowlisted")
        self.venue, self.offset_ms = venue, 0
        self.now, self.monotonic, self.sleep = now, monotonic, sleep
        self.send = send or self._https
        self.before = before or (lambda: None)
        self.next_request = 0
        self.records = []
        self.weight_budget = 1920

    def _https(self, method, host, path, query, body, headers):
        conn = http.client.HTTPSConnection(host, 443, timeout=10, context=ssl.create_default_context())
        try:
            conn.request(method, path + ("?" + query if query else ""), body=body or None, headers=headers)
            r = conn.getresponse()
            raw = r.read((8 << 20) + 1)
            if len(raw) > 8 << 20:
                raise VenueError(0, "response_size")
            return r.status, dict(r.getheaders()), raw
        finally:
            conn.close()

    def timestamp_ms(self):
        return int(self.now() * 1000 + self.offset_ms)

    def request(self, method, host, path, query="", body="", headers=None, include_error_body=False):
        if host not in self.allowed or not path.startswith("/") or any(c in path for c in "?#\r\n"):
            raise ValueError("request destination refused")
        self.before()
        self.sleep(max(0, self.next_request - self.monotonic()))
        self.before()
        start = self.monotonic()
        self.next_request = start + 0.2
        status, response_headers = 0, {}
        recorded = False
        try:
            status, response_headers, raw = self.send(method, host, path, query, body, headers or {})
            h = {k.lower(): v for k, v in response_headers.items()}
            rate = {k: v for k, v in h.items() if k.startswith(("x-mbx-used-weight", "x-mbx-order-count", "x-bapi-limit"))
                    and re.fullmatch(r"[0-9]{1,16}", str(v))}
            if (int(h.get("x-mbx-used-weight-1m", 0)) >= self.weight_budget or
                    int(h.get("x-mbx-order-count-10s", 0)) >= 240 or
                    int(h.get("x-mbx-order-count-1m", 0)) >= 960):
                self.next_request = max(self.next_request, start + 60)
            if "x-bapi-limit-status" in h:
                limit = int(h.get("x-bapi-limit", 10))
                if int(h["x-bapi-limit-status"]) <= limit * 0.2:
                    delay = max(0.2, (int(h.get("x-bapi-limit-reset-timestamp", self.timestamp_ms())) -
                                      self.timestamp_ms()) / 1000)
                    self.next_request = max(self.next_request, start + min(60, delay))
            self.records.append(dict(method=method, host=host, path=path, status=status,
                                     latency_ms=(self.monotonic() - start) * 1000, rate_limits=rate))
            recorded = True
            data = json.loads(raw) if isinstance(raw, (bytes, str)) else raw
            if status >= 300:
                code = str(data.get("code", data.get("retCode", "http"))) if isinstance(data, dict) else "http"
                code = code if re.fullmatch(r"-?[0-9]{1,10}", code) else "http"
                error = VenueError(status, code, h.get("retry-after", 0))
                if include_error_body:
                    error.response = data  # Only the access gate opts in and redacts before display.
                raise error
            if not isinstance(data, (dict, list)):
                raise ValueError()
            return data
        except VenueError:
            raise
        except Exception:
            # Do not preserve an exception containing signed URLs or response echoes.
            raise VenueError(status, "transport") from None
        finally:
            if not recorded:
                self.records.append(dict(method=method, host=host, path=path, status=status,
                                         latency_ms=(self.monotonic() - start) * 1000, rate_limits={}))

    def sync(self, venue, max_offset_ms=500):
        for _ in range(3):
            self.sleep(max(0, self.next_request - self.monotonic()))
            a = self.now() * 1000
            server = venue.server_time_ms()
            b = self.now() * 1000
            if b - a <= 1000:
                offset = server - (a + b) / 2
                if abs(offset) > max_offset_ms:
                    raise ValueError("clock offset exceeds cap")
                self.offset_ms = offset
                return offset
        raise ValueError("clock round trip exceeds 1 second")
