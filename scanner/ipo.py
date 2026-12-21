"""Evening job, part 2: IPO bases + upcoming IPOs. Writes docs/s1/ipo.json and adds IPO charts to docs/s1/ipo_charts.json.
Upcoming/current issues: tries NSE's public JSON pages from GitHub (not verified to work - NSE often blocks servers);
if that fails it keeps the last good list (starting from scanner/ipo_seed.json, 16 Dec 2026).
Test without Dhan:  python scanner/ipo.py --test"""
import os, sys, json, time, datetime as dt
sys.path.insert(0, os.path.dirname(__file__))
from common import *
import requests

HERE = os.path.dirname(__file__)
U = json.load(open(os.path.join(HERE, "universe.json")))["stocks"]
SEED = json.load(open(os.path.join(HERE, "ipo_seed.json")))
NSE = "https://www.nseindia.com"

def nse_session():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                      "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9", "Referer": NSE + "/market-data/all-upcoming-issues-ipo"})
    s.get(NSE, timeout=20); s.get(NSE + "/market-data/all-upcoming-issues-ipo", timeout=20)
    return s

def pick(d, *keys):
    for k in keys:
        for kk in d:
            if kk.lower() == k.lower() and d[kk] not in (None, ""): return d[kk]
    return None

def ddate(v):
    if not v: return None
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d %b %Y"):
        try: return dt.datetime.strptime(str(v)[:11].strip(), fmt).date().isoformat()
        except ValueError: pass
    return None

def fetch_nse_issues():
    """Returns (cur, up, past) lists or raises."""
    s = nse_session(); out = {}
    for key, path in (("cur", "/api/ipo-current-issue"), ("up", "/api/all-upcoming-issues?category=ipo"), ("past", "/api/public-past-issues")):
        r = s.get(NSE + path, timeout=25); r.raise_for_status(); j = r.json()
        rows = j if isinstance(j, list) else (j.get("data") or j.get("activeIssues") or [])
        out[key] = rows; time.sleep(1)
    def norm(x, past=False):
        band = pick(x, "issuePrice", "priceBand", "price_band") or ""
        seg = "SME" if "SME" in str(pick(x, "series", "segment", "isBse") or "").upper() else "Mainboard"
        d = dict(s=str(pick(x, "symbol") or "").upper(), n=pick(x, "companyName", "company", "name") or "",
                 open=ddate(pick(x, "issueStartDate", "startDate")), close=ddate(pick(x, "issueEndDate", "endDate")), band=str(band), seg=seg)
        if past:
            lp = pick(x, "listingDate", "listing_date"); ip = pick(x, "issuePrice", "price")
            try: ip = float(str(ip).replace("Rs.", "").split("-")[-1].split("to")[-1].strip())
            except Exception: ip = None
            d.update(list=ddate(lp), issue=ip)
        return d
    return [norm(x) for x in out["cur"]], [norm(x) for x in out["up"]], [norm(x, True) for x in out["past"]]

def ipo_features(b, issue, nifty_c):
    """b: daily bars since listing. Simple IPO-base reading (my rules - our study had only 16 IPO calls)."""
    c = [x["c"] for x in b]; h = [x["h"] for x in b]; l = [x["l"] for x in b]; v = [x["v"] for x in b]
    last = c[-1]; ldh = h[0]; plh = max(h); plh_i = h.index(plh)
    base_days = len(b) - 1 - plh_i
    win = b[-min(len(b), 40):]
    base_low = min(x["l"] for x in win[-15:]) if len(win) >= 5 else min(l)
    rng = (max(x["h"] for x in win) / min(x["l"] for x in win) - 1) * 100 if win else None
    half = len(win) // 2
    tight = (half >= 5 and (max(x["h"] for x in win[half:]) / min(x["l"] for x in win[half:])) <
             (max(x["h"] for x in win[:half]) / min(x["l"] for x in win[:half])))
    v20 = sum(v[-21:-1]) / max(1, len(v[-21:-1]))
    breakout = len(b) > 2 and last > max(h[:-1]) and v[-1] >= 1.5 * v20
    n = min(len(c), len(nifty_c)) - 1
    rs = ((last / c[0] - 1) - (nifty_c[-1] / nifty_c[-1 - n] - 1)) * 100 if n > 0 else None
    turnover = sum(c[i] * v[i] for i in range(-min(20, len(c)), 0)) / min(20, len(c)) / 1e7
    f = dict(last=round(last, 2), chg=round((last / c[-2] - 1) * 100, 2) if len(c) > 1 else 0, days=len(b), ldh=ldh,
             plh=plh, from_plh=round((last / plh - 1) * 100, 1), base_days=base_days, base_low=round(base_low, 2),
             range40=round(rng, 1) if rng else None, tight=bool(tight), breakout=bool(breakout), rs=None if rs is None else round(rs, 1),
             turnover_cr=round(turnover, 1), vs_issue=round((last / issue - 1) * 100, 1) if issue else None)
    pts = dict(above_issue=15 if issue and last > issue else 0, above_ldh=20 if last > ldh else 0,
               near_high=20 if f["from_plh"] >= -10 else 0, base=15 if base_days >= 15 else 0,
               tight=15 if tight else 0, rs=10 if rs and rs > 0 else 0, liquid=5 if turnover >= 10 else 0)
    f["score"] = sum(pts.values()); f["parts"] = {k: bool(v) for k, v in pts.items()}
    if breakout and f["score"] >= 60: f["status"] = "BREAKOUT"
    elif f["from_plh"] >= -5 and base_days >= 10 and tight and f["score"] >= 70: f["status"] = "NEAR PIVOT"
    elif f["score"] >= 60 and base_days >= 10: f["status"] = "BUILDING"
    else: f["status"] = "WEAK"
    w = []
    if issue and last < issue: w.append("Below issue price")
    if last < ldh: w.append("Below listing-day high")
    if len(b) < 10: w.append("Too new: under 10 sessions")
    if turnover < 10: w.append("Thin: under Rs 10 cr a day")
    f["warn"] = w
    return f

def main():
    test = "--test" in sys.argv
    prev = load("ipo.json", None)
    lists = dict(cur=SEED["cur"], up=SEED["up"], past=SEED["past"], src=f"Saved list from {SEED['asof']} (automatic refresh not working yet)")
    if prev and prev.get("lists"): lists = prev["lists"]
    if not test:
        try:
            cur, up, past = fetch_nse_issues()
            known = {p["s"]: p for p in lists["past"]}
            for p in past:
                if p["s"] and p.get("list"): known[p["s"]] = p
            lists = dict(cur=cur, up=up, past=sorted(known.values(), key=lambda p: p["list"] or ""), src="NSE, refreshed " + now_ist().strftime("%d %b %H:%M"))
            print("NSE issues OK:", len(cur), len(up), len(past))
        except Exception as e:
            print("NSE issues not reachable from here:", str(e)[:120])
    cutoff = (now_ist().date() - dt.timedelta(days=730)).isoformat()
    main_board = [p for p in lists["past"] if p.get("seg") == "Mainboard" and (p.get("list") or "") >= cutoff and p["s"]
                  and not p["s"][0].isdigit() and "#" not in str(p.get("band", ""))]
    stocks, charts = {}, {}
    daily = load("daily.json", {}) or {}
    nifty_c = (load("nifty_close.json", None) or [])
    if test:
        import random
        random.seed(1)
        for p in main_board[:12]:
            px = p.get("issue") or 100; bars = []
            for i in range(60):
                px *= 1 + random.uniform(-0.03, 0.035)
                bars.append(dict(d=(dt.date(2026, 9, 1) + dt.timedelta(days=i)).isoformat(), o=px, h=px * 1.02, l=px * 0.98, c=px, v=1e6 * random.uniform(.5, 2)))
            stocks[p["s"]] = bars
        nifty_c = [100 + i * 0.05 for i in range(300)]
    else:
        dh = Dhan(); eq, idx, lots = dh.master()
        for p in main_board:
            sid = eq.get(p["s"])
            if not sid: continue
            x = dh.daily(sid, days=760); time.sleep(0.2)
            if dh.auth_fail: status(False, "Dhan rejected the token (IPO scan).", "ipo"); return
            if x and x["close"]:
                stocks[p["s"]] = [dict(d=ist_date(t).isoformat(), o=x["open"][i], h=x["high"][i], l=x["low"][i], c=x["close"][i], v=x["volume"][i])
                                  for i, t in enumerate(x["timestamp"])]
    rows = []
    for p in main_board:
        b = stocks.get(p["s"])
        if not b or len(b) < 3: continue
        f = ipo_features(b, p.get("issue"), nifty_c or [1, 1])
        info = U.get(p["s"], {})
        f.update(sym=p["s"], name=p["n"], listed=p["list"], issue=p.get("issue"), sec=info.get("sec"), ind=info.get("ind"))
        rows.append(f)
        charts[p["s"]] = dict(d=[x["d"] for x in b[-130:]], o=[x["o"] for x in b[-130:]], h=[x["h"] for x in b[-130:]],
                              l=[x["l"] for x in b[-130:]], c=[x["c"] for x in b[-130:]], v=[x["v"] for x in b[-130:]])
    rows.sort(key=lambda r: -r["score"])
    save("ipo.json", dict(made=now_ist().strftime("%Y-%m-%d %H:%M IST"), lists=lists, cur=lists["cur"], up=lists["up"], src=lists["src"],
                          stocks=rows, n_universe=len(main_board)))
    save("ipo_charts.json", charts)
    status(True, f"IPO scan OK: {len(rows)} IPO stocks; upcoming list: {lists['src']}", "ipo")
    print("ipo ok", len(rows), "of", len(main_board))

if __name__ == "__main__":
    main()
