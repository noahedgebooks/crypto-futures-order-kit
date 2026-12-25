# Offline fixtures

The four venue-named lists are hand-authored contract examples, not new public captures. Field shapes follow docs/dev/LIVE_DESIGN.md;
values and restrictions are deliberately synthetic. Each venue has 15 instruments, including excluded kinds,
halt and settlement signals, multiplier names and a large minimum. No account data or credentials were captured.
Private response examples are constructed in tests/live_mock.py. Network checks remain opt-in and were not run.

`binance_exchange_info.json` is a trimmed real public exchangeInfo snapshot: 30 symbols, including all
nine non-conforming names (five Unicode names and four dated contracts), plus normal instruments. Only
public exchangeInfo fields are retained; Unicode is JSON-escaped. Source snapshot SHA-256:
`546133c50d4580296a22e49a36750c79f34774cf56263ac153968574b12b7787`.
