"""Shared helpers for the Phase 1 scanner (Dhan fetch, indicators, score).
The Dhan token comes from the DHAN_TOKEN secret. It is never printed or saved."""
import os, sys, csv, io, json, time, datetime as dt
import requests

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
HIST = "https://api.dhan.co/v2/charts/historical"
INTRA = "https://api.dhan.co/v2/charts/intraday"
OUTDIR = "docs/s1"
INDEX_WANT = {  # card name -> possible names in Dhan's scrip master
    "Nifty 50": ["NIFTY", "NIFTY 50"],
    "Bank Nifty": ["BANKNIFTY", "NIFTY BANK", "BANK NIFTY"],
    "Nifty 500": ["NIFTY 500", "NIFTY500"],
    "Smallcap 250": ["NIFTY SMALLCAP 250", "NIFTY SMLCAP 250"],
    "Microcap 250": ["NIFTY MICROCAP250", "NIFTY MICROCAP 250"],
    "India VIX": ["INDIA VIX"],
}

def now_ist(): return dt.datetime.now(IST)
def ist_date(ts): return (dt.datetime.fromtimestamp(ts, dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()

def save(name, obj):
    os.makedirs(OUTDIR, exist_ok=True)
    json.dump(obj, open(os.path.join(OUTDIR, name), "w"), separators=(",", ":"))

def load(name, default=None):
    p = os.path.join(OUTDIR, name)
    return json.load(open(p)) if os.path.exists(p) else default

def status(ok, msg, job):
    st = load("status.json", {}) or {}
    st[job] = dict(ok=ok, msg=msg, time=now_ist().strftime("%Y-%m-%d %H:%M IST"))
    save("status.json", st)

class Dhan:
    def __init__(self):
        tok = os.environ.get("DHAN_TOKEN", "").strip()
        if not tok:
            raise SystemExit("DHAN_TOKEN is not set")
        self.head = {"access-token": tok, "Content-Type": "application/json", "Accept": "application/json"}
        cid = os.environ.get("DHAN_CLIENT_ID", "").strip()
        if cid: self.head["client-id"] = cid
        self.errors = 0; self.auth_fail = False

    def master(self):
        rows = list(csv.DictReader(io.StringIO(requests.get(MASTER, timeout=120).text)))
        cols = list(rows[0].keys())
        def col(*names):
            for nm in names:
                for c in cols:
                    if nm in c.upper(): return c
        c_ex = col("EXM_EXCH_ID", "EXCH_ID"); c_id = col("SECURITY_ID"); c_sym = col("TRADING_SYMBOL")
        c_inst = col("INSTRUMENT_NAME"); c_ser = col("SERIES"); c_lot = col("LOT_UNITS", "LOT")
        c_und = col("UNDERLYING_SYMBOL"); c_exp = col("EXPIRY_DATE")
        eq, idx, lot, opt = {}, {}, {}, {}
        c_strike = col("STRIKE_PRICE", "STRIKE"); c_otype = col("OPTION_TYPE")
        for r in rows:
            if r.get(c_ex) != "NSE": continue
            inst = (r.get(c_inst) or "").upper()
            if inst == "INDEX": idx[r[c_sym].upper()] = r[c_id]; continue
            if inst == "OPTSTK":
                u = (r.get(c_und) or r[c_sym].split("-")[0]).upper(); e = (r.get(c_exp) or "")[:10]
                try: k = float(r.get(c_strike) or 0)
                except ValueError: k = 0
                if k and e:
                    cur = opt.get(u)
                    if cur is None or e < cur[0]: opt[u] = [e, {k}]
                    elif e == cur[0]: cur[1].add(k)
                continue
            if inst == "FUTSTK":
                u = (r.get(c_und) or r[c_sym].split("-")[0]).upper(); e = r.get(c_exp) or ""
                try: n = int(float(r.get(c_lot) or 0))
                except ValueError: n = 0
                if n and (u not in lot or e < lot[u][0]): lot[u] = (e, n)
                continue
            if inst not in ("EQUITY", "EQ"): continue
            if c_ser and r.get(c_ser) not in ("EQ", "BE", ""): continue
            eq.setdefault(r[c_sym].upper(), r[c_id])
        self.opt = {u: (e, sorted(ks)) for u, (e, ks) in opt.items()}
        return eq, idx, {k: v[1] for k, v in lot.items()}

    def post(self, url, body):
        for a in range(4):
            try:
                r = requests.post(url, headers=self.head, json=body, timeout=40)
                if r.status_code == 200:
                    j = r.json()
                    return {k: j.get(k, []) for k in ("timestamp", "open", "high", "low", "close", "volume")}
                if r.status_code in (429, 500, 502, 503, 504): time.sleep(2 * (a + 1)); continue
                self.errors += 1
                if self.errors <= 5: print("HTTP", r.status_code, r.text[:120])
                if r.status_code in (401, 403): self.auth_fail = True
                return None
            except Exception:
                time.sleep(1.5)
        self.errors += 1
        return None

    def daily(self, sid, seg="NSE_EQ", inst="EQUITY", days=430):
        t = now_ist().date(); f = t - dt.timedelta(days=days)
        return self.post(HIST, {"securityId": sid, "exchangeSegment": seg, "instrument": inst, "expiryCode": 0, "oi": False,
                                "fromDate": f.isoformat(), "toDate": (t + dt.timedelta(days=1)).isoformat()})

    def m5_today(self, sid):
        t = now_ist().date().isoformat()
        return self.post(INTRA, {"securityId": sid, "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "5", "oi": False,
                                 "fromDate": t + " 09:15:00", "toDate": t + " 15:30:00"})

# ---------------- indicators (plain lists, no pandas needed)
def sma(a, n, i=None):
    i = len(a) - 1 if i is None else i
    return sum(a[i - n + 1:i + 1]) / n if i >= n - 1 else None

def ema_series(a, n):
    k = 2 / (n + 1); out = []; e = None
    for v in a:
        e = v if e is None else v * k + e * (1 - k); out.append(e)
    return out

def ret(a, n): return (a[-1] / a[-n - 1] - 1) * 100 if len(a) > n and a[-n - 1] else None

# ---------------- the score (weights from the Sniper/Dhiv study, see design PDF)
WEIGHTS = dict(avwap=25, pdh=15, stage2=10, rs=10, base=10, sector=10, near_high=10, liquid=5, news=5)

def base_score(f):
    """Everything except 'above previous day high' (needs live price) and news (phase 3)."""
    s = 0; parts = {}
    def add(k, ok):
        nonlocal s
        parts[k] = bool(ok)
        if ok: s += WEIGHTS[k]
    add("avwap", f["avwap_pct"] is not None and 3 <= f["avwap_pct"] <= 10)
    add("stage2", f["stage2"])
    add("rs", f["rs60"] is not None and f["rs60"] > 0)
    add("base", f["base_len"] >= 30)
    add("sector", f["peers"] >= 2)
    add("near_high", f["from_high"] >= -15)
    add("liquid", f["turnover_cr"] >= 20)
    return s, parts

GATES = [  # every one must pass to appear in the watchlist (all from the study data)
    ("liquid", "Traded value under Rs 20 cr", lambda f: f["turnover_cr"] >= 20),
    ("avwap", "Not 3-10% above buyers' price", lambda f: f["avwap_pct"] is not None and 3 <= f["avwap_pct"] <= 10),
    ("stage2", "Not in a stage-2 uptrend", lambda f: f["stage2"]),
    ("near_high", "More than 15% below 52-week high", lambda f: f["from_high"] >= -15),
    ("rs", "Weaker than Nifty (60 days)", lambda f: f["rs60"] is not None and f["rs60"] > 0),
]

def gates_failed(f):
    return [txt for k, txt, g in GATES if not g(f)]

SHORT_GATES = [  # mirror of the long filters - NOT tested in our study (all 398 calls were longs)
    ("liquid", "Traded value under Rs 20 cr", lambda f: f["turnover_cr"] >= 20),
    ("avwap", "Not 3-10% below buyers' price", lambda f: f["avwap_pct"] is not None and -10 <= f["avwap_pct"] <= -3),
    ("stage4", "Not in a stage-4 downtrend", lambda f: f["stage4"]),
    ("near_low", "More than 15% above 52-week low", lambda f: f["from_low"] <= 15),
    ("rs", "Stronger than Nifty (60 days)", lambda f: f["rs60"] is not None and f["rs60"] < 0),
]
def gates_failed_short(f):
    return [txt for k, txt, g in SHORT_GATES if not g(f)]

def base_score_short(f):
    s = 0; parts = {}
    def add(k, w, ok):
        nonlocal s
        parts[k] = bool(ok)
        if ok: s += w
    add("avwap", 25, f["avwap_pct"] is not None and -10 <= f["avwap_pct"] <= -3)
    add("stage4", 10, f["stage4"])
    add("rs", 10, f["rs60"] is not None and f["rs60"] < 0)
    add("base", 10, f["base_len_low"] >= 30)
    add("sector", 10, f["peers_down"] >= 2)
    add("near_low", 10, f["from_low"] <= 15)
    add("liquid", 5, f["turnover_cr"] >= 20)
    return s, parts

def option_name(sym, opt, price, side):
    """Nearest-expiry ATM option in TradingCharts' search format, e.g. 'SBIN 29 DEC 1000 CALL'."""
    if not opt or not price: return None
    e, ks = opt
    k = min(ks, key=lambda x: abs(x - price))
    d = dt.date.fromisoformat(e)
    kk = int(k) if float(k).is_integer() else k
    return f"{sym} {d.day} {d.strftime('%b').upper()} {kk} {'CALL' if side == 'long' else 'PUT'}"

def warnings(f, live=None):
    w = []
    if f["avwap_pct"] is not None and f["avwap_pct"] > 10: w.append("Stretched: over 10% above buyers' price")
    if -30 <= f["from_high"] < -15: w.append("Overhead supply: 15-30% below 52-week high")
    if f["base_len"] < 10: w.append("Base under 10 days: new high made recently, little pause")
    if f["peers"] == 1: w.append("Only 1 sector peer moving")
    if live:
        if live.get("vwap_pct") is not None and live["vwap_pct"] > 1: w.append("Chasing: more than 1% above VWAP")
        if not live.get("above_pdh"): w.append("Below previous day high")
    return w
