"""
Downloads 5m/15m/60m candles from Dhan for the stocks in symbols.txt, finds VCP setups, writes docs/vcp_now.json.
The Dhan token is read from the DHAN_TOKEN environment variable (GitHub 'secret'). It is never printed or saved.

Test without Dhan:  python scan.py --from-file candles.json
"""
import os, sys, json, csv, io, time, datetime as dt
import requests
from vcp_detect import detect

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
INTERVALS = [5, 15, 60]
DAYS_BACK = 20
KEEP = {'5': 110, '15': 90, '60': 60}        # candles kept per chart
MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
API = "https://api.dhan.co/v2/charts/intraday"
OUT = "docs/vcp_now.json"

def market_open_now():
    n = dt.datetime.now(IST)
    if n.weekday() >= 5: return False
    m = n.hour*60 + n.minute
    return 9*60+10 <= m <= 15*60+50

def fetch_all(symbols):
    token = os.environ.get("DHAN_TOKEN", "").strip()
    client = os.environ.get("DHAN_CLIENT_ID", "").strip()
    if not token:
        sys.exit("DHAN_TOKEN is not set. Add it as a GitHub secret (see README).")
    head = {"access-token": token, "Content-Type": "application/json", "Accept": "application/json"}
    if client: head["client-id"] = client
    raw = requests.get(MASTER, timeout=90).text
    rows = list(csv.DictReader(io.StringIO(raw)))
    cols = rows[0].keys()
    def pick(*names):
        for nm in names:
            for c in cols:
                if nm in c.upper(): return c
    c_exch = pick("EXM_EXCH_ID", "EXCH_ID"); c_id = pick("SECURITY_ID")
    c_sym = pick("TRADING_SYMBOL", "UNDERLYING_SYMBOL", "SYMBOL_NAME")
    c_inst = pick("INSTRUMENT_NAME", "INSTRUMENT"); c_series = pick("SERIES")
    ids = {}
    for r in rows:
        if r[c_exch] != "NSE": continue
        if c_inst and r[c_inst] not in ("EQUITY", "EQ"): continue
        if c_series and r[c_series] not in ("EQ", ""): continue
        ids.setdefault(r[c_sym].upper(), r[c_id])
    end = dt.datetime.now(IST).replace(tzinfo=None)      # Dhan expects India time
    start = end - dt.timedelta(days=DAYS_BACK)
    stocks, errors = {}, 0
    for i, s in enumerate(symbols, 1):
        sid = ids.get(s)
        if not sid: continue
        stocks[s] = {}
        for iv in INTERVALS:
            body = {"securityId": sid, "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
                    "interval": str(iv), "oi": False,
                    "fromDate": start.strftime("%Y-%m-%d %H:%M:%S"),
                    "toDate": end.strftime("%Y-%m-%d %H:%M:%S")}
            for attempt in range(3):
                try:
                    r = requests.post(API, headers=head, json=body, timeout=30)
                    if r.status_code == 200:
                        j = r.json()
                        stocks[s][str(iv)] = {k: j.get(k, []) for k in ("timestamp", "open", "high", "low", "close", "volume")}
                        break
                    if r.status_code in (429, 500, 502, 503, 504):
                        time.sleep(1.5*(attempt+1)); continue
                    errors += 1
                    if errors <= 5: print(f"{s} {iv}m: HTTP {r.status_code} {r.text[:100]}")
                    break
                except Exception as e:
                    time.sleep(1)
            time.sleep(0.12)
    print("fetched", len(stocks), "stocks, errors:", errors)
    if errors > 20 or len(stocks) < 100:
        sys.exit("Too many errors from Dhan - not updating the page.")
    return stocks

def build(stocks):
    res = []
    last_bar = 0
    for s, tfs in stocks.items():
        for tf in ('5', '15', '60'):
            x = tfs.get(tf)
            if not x or len(x.get('close', [])) < 70: continue
            last_bar = max(last_bar, x['timestamp'][-1])
            for side in ('L', 'S'):
                r = detect(x, tf, side)
                if not r: continue
                k = KEEP[tf]
                n = len(x['close'])
                # day change = last close vs previous trading day's last close
                ts = x['timestamp']
                day = lambda t: (dt.datetime.fromtimestamp(t, dt.timezone.utc)+dt.timedelta(hours=5, minutes=30)).date()
                today = day(ts[-1]); prev = None
                for j in range(n-1, -1, -1):
                    if day(ts[j]) != today: prev = x['close'][j]; break
                chg = round((x['close'][-1]/prev-1)*100, 2) if prev else None
                res.append(dict(sym=s, tf=tf, side='long' if side == 'L' else 'short',
                                last=round(x['close'][-1], 2), chg=chg, **r,
                                c=[[round(x[q][j], 2) for q in ('open', 'high', 'low', 'close')] for j in range(n-k, n)],
                                t=[int(ts[j]) for j in range(n-k, n)]))
    res.sort(key=lambda r: (r['side'], r['tf'], r['range']))
    return dict(updated=dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
                last_candle=(dt.datetime.fromtimestamp(last_bar, dt.timezone.utc)+dt.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M IST") if last_bar else None,
                stocks=len(stocks), setups=res)

if __name__ == "__main__":
    if "--from-file" in sys.argv:
        stocks = json.load(open(sys.argv[sys.argv.index("--from-file")+1]))["stocks"]
    else:
        if market_open_now() is False and os.environ.get("FORCE") != "1":
            print("Market is closed - nothing to do."); sys.exit(0)
        symbols = [s.strip().upper() for s in open("symbols.txt") if s.strip()]
        stocks = fetch_all(symbols)
    out = build(stocks)
    os.makedirs("docs", exist_ok=True)
    json.dump(out, open(OUT, "w"), separators=(",", ":"))
    n = len(out['setups'])
    print("setups:", n, "| long:", sum(r['side'] == 'long' for r in out['setups']), "| short:", sum(r['side'] == 'short' for r in out['setups']))
