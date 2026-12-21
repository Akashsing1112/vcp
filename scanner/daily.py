"""Evening job: daily candles for all F&O stocks + indices -> features, score, market light, sector table,
paper-trade log update. Writes docs/s1/daily.json, charts.json, log.json, status.json.
Test without Dhan:  python scanner/daily.py --from-file raw.json.gz --asof 2024-09-20"""
import os, sys, json, gzip, datetime as dt
sys.path.insert(0, os.path.dirname(__file__))
from common import *

HERE = os.path.dirname(__file__)
U = json.load(open(os.path.join(HERE, "universe.json")))
FNO = U["fno"]; INFO = U["stocks"]
_rank = sorted([k for k, v in INFO.items() if v.get("mcap")], key=lambda k: -INFO[k]["mcap"])
CAP = {k: ("Large" if i < 100 else "Mid" if i < 250 else "Small" if i < 750 else "Micro") for i, k in enumerate(_rank)}

def to_bars(x, asof=None):
    """Dhan arrays -> list of dict bars (IST dates), optionally cut at asof (inclusive)."""
    out = []
    for i, t in enumerate(x["timestamp"]):
        d = ist_date(t)
        if asof and d > asof: break
        out.append(dict(d=d.isoformat(), o=x["open"][i], h=x["high"][i], l=x["low"][i], c=x["close"][i], v=x["volume"][i]))
    return out

def features(b, nifty_c, peers_bo):
    c = [x["c"] for x in b]; h = [x["h"] for x in b]; l = [x["l"] for x in b]; v = [x["v"] for x in b]
    last = c[-1]
    s50, s150, s200 = sma(c, 50), sma(c, 150), sma(c, 200)
    s200_old = sma(c, 200, len(c) - 21) if len(c) >= 221 else None
    stage2 = bool(s50 and s150 and s200 and s200_old and last > s50 and last > s150 and last > s200 and s200 > s200_old)
    h52 = max(h[-250:]); from_high = (last / h52 - 1) * 100
    rs20 = (ret(c, 20) - ret(nifty_c, 20)) if ret(c, 20) is not None and ret(nifty_c, 20) is not None else None
    rs60 = (ret(c, 60) - ret(nifty_c, 60)) if ret(c, 60) is not None and ret(nifty_c, 60) is not None else None
    p120 = h[-120:]; base_len = len(p120) - 1 - p120.index(max(p120))
    q120 = l[-120:]; base_len_low = len(q120) - 1 - q120.index(min(q120))
    l52 = min(l[-250:]); from_low = (last / l52 - 1) * 100
    stage4 = bool(s50 and s150 and s200 and s200_old and last < s50 and last < s150 and last < s200 and s200 < s200_old)
    w = b[-70:]; bi = max(range(len(w)), key=lambda i: w[i]["v"]); seg = w[bi:]
    pv = sum((x["h"] + x["l"] + x["c"]) / 3 * x["v"] for x in seg); vv = sum(x["v"] for x in seg)
    avwap = pv / vv if vv else None
    turnover = sum(c[i] * v[i] for i in range(-20, 0)) / 20 / 1e7
    e20 = ema_series(c, 20)
    return dict(close=round(last, 2), chg=round((last / c[-2] - 1) * 100, 2), pdh=h[-1], pdl=l[-1],
                stage2=stage2, stage4=stage4, from_low=round(from_low, 1), base_len_low=base_len_low, from_high=round(from_high, 1), h52=h52, rs20=None if rs20 is None else round(rs20, 1),
                rs60=None if rs60 is None else round(rs60, 1), base_len=base_len, avwap=None if avwap is None else round(avwap, 2),
                avwap_from=w[bi]["d"], avwap_pct=None if not avwap else round((last / avwap - 1) * 100, 1),
                turnover_cr=round(turnover, 1), ema20=round(e20[-1], 2),
                above50=bool(s50 and last > s50), above200=bool(s200 and last > s200), peers=peers_bo)

def breakout_dates(b):
    out = []
    for i in range(20, len(b)):
        if b[i]["c"] > max(x["h"] for x in b[i - 20:i]): out.append(b[i]["d"])
    return out

def breakdown_dates(b):
    out = []
    for i in range(20, len(b)):
        if b[i]["c"] < min(x["l"] for x in b[i - 20:i]): out.append(b[i]["d"])
    return out

def market_light(nc, nh):
    last = nc[-1]; s50 = sma(nc, 50); s200 = sma(nc, 200); dd = (last / max(nh[-250:]) - 1) * 100
    if last > s50: col, txt = "green", "Nifty above its 50-day average: trade normally"
    elif last > s200 and dd > -10: col, txt = "yellow", "Nifty below its 50-day but above its 200-day average: half size, max 2 open, only strong sectors"
    else: col, txt = "red", "Nifty below its 200-day average or more than 10% off its high: no new cash breakouts"
    return dict(color=col, text=txt, nifty=round(last, 2), dd=round(dd, 1), above50=last > s50, above200=last > s200)

def index_card(name, b):
    c = [x["c"] for x in b]; e50 = ema_series(c, 50)[-1]; e200 = ema_series(c, 200)[-1]
    return dict(name=name, last=round(c[-1], 2), chg=round((c[-1] / c[-2] - 1) * 100, 2),
                from_high=round((c[-1] / max(x["h"] for x in b[-250:]) - 1) * 100, 1),
                above50e=c[-1] > e50, above200e=c[-1] > e200, spark=[round(x, 2) for x in c[-60:]])

def group_table(F, key):
    groups = {}
    for s, f in F.items():
        k = INFO.get(s, {}).get(key) or "Other"
        groups.setdefault(k, []).append(f)
    rows = []
    for k, fs in groups.items():
        n = len(fs); rs20 = [f["rs20"] for f in fs if f["rs20"] is not None]; rs60 = [f["rs60"] for f in fs if f["rs60"] is not None]
        rows.append(dict(name=k, n=n, rs20=round(sum(rs20) / len(rs20), 1) if rs20 else None, rs60=round(sum(rs60) / len(rs60), 1) if rs60 else None,
                         rs20_prev=None, above50=round(100 * sum(f["above50"] for f in fs) / n), above200=round(100 * sum(f["above200"] for f in fs) / n),
                         near_high=round(100 * sum(f["from_high"] >= -15 for f in fs) / n), breakouts=sum(f["bo_week"] for f in fs),
                         flow=round(sum(f["flow"] for f in fs) / n, 2), stocks=sorted([f["sym"] for f in fs])))
    return sorted(rows, key=lambda r: -(r["rs20"] or -99))

def update_log(log, bars):
    """Walk each open paper trade forward on daily bars with the study's exit rule."""
    for t in log:
        if t.get("done"): continue
        b = bars.get(t["sym"])
        if not b: continue
        sg = -1 if t.get("side") == "short" else 1
        e, st0 = t["entry"], t["stop"]; r = (e - st0) * sg
        if r <= 0: t.update(done=True, why="bad stop", R=0); continue
        after = [x for x in b if x["d"] > t["date"]]
        day0 = [x for x in b if x["d"] == t["date"]]
        stop = st0; peak = 0; armed = False; res = None
        P = (lambda p: (p - e) * sg / r)
        hi = (lambda x: x["h"] if sg > 0 else x["l"]); lo = (lambda x: x["l"] if sg > 0 else x["h"])
        if day0 and P(day0[0]["c"]) < -1: res = (-1.0, t["date"], "stop day 0")
        if day0: peak = max(peak, P(hi(day0[0])))
        c_hist = [x["c"] for x in b if x["d"] <= t["date"]]
        for i, x in enumerate(after, 1):
            if res: break
            stopR = -1.0 if peak < 2 else 1.0
            if P(x["o"]) <= stopR: res = (P(x["o"]), x["d"], "gap through stop"); break
            if P(lo(x)) <= stopR: res = (stopR, x["d"], "stop" if stopR < 0 else "locked +1x"); break
            peak = max(peak, P(hi(x)))
            c_hist.append(x["c"]); e20 = ema_series(c_hist, 20)[-1]
            if P(x["c"]) > P(e20): armed = True
            elif armed: res = (P(x["c"]), x["d"], "close beyond 20 EMA"); break
            if i >= 5 and peak < 1: res = (P(x["c"]), x["d"], "5-day time stop"); break
        if res:
            t.update(done=True, R=round(res[0], 2), exit_date=res[1], why=res[2])
        else:
            t.update(R_open=round(P(b[-1]["c"]), 2), peak=round(peak, 2))
    return log

def log_summary(log):
    done = [t for t in log if t.get("done") and t.get("why") != "bad stop"]
    def summ(ts):
        if not ts: return None
        cash = [t["R"] - 0.65 / t["risk_pct"] for t in ts]; fut = [t["R"] - 0.20 / t["risk_pct"] for t in ts]
        return dict(n=len(ts), won=round(100 * sum(x > 0 for x in cash) / len(ts)),
                    cash=round(1000 * sum(cash) / len(ts)), fut=round(1000 * sum(fut) / len(ts)))
    lg = [t for t in done if t.get("side", "long") == "long"]; sh = [t for t in done if t.get("side") == "short"]
    bands = {"75-100": [t for t in lg if t["score"] >= 75], "60-74": [t for t in lg if 60 <= t["score"] < 75], "shorts": sh,
             "study5": [t for t in lg if t.get("study5")], "not5": [t for t in lg if t.get("study5") is False]}
    return dict(all=summ(done), bands={k: summ(v) for k, v in bands.items()}, open=sum(1 for t in log if not t.get("done")))

def brief(F, light, secs, cards):
    adv = sum(f["chg"] > 0 for f in F.values()); dec = sum(f["chg"] < 0 for f in F.values())
    nh = sum(f["from_high"] >= -2 for f in F.values()); nl = sum(f["close"] <= f["l52"] * 1.02 for f in F.values())
    top = [s["name"] for s in secs[:2]]; bot = [s["name"] for s in secs[-2:]]
    hi = sum(1 for f in F.values() if not f["fail"])
    out = [dict(c=light["color"], t=f"Market light {light['color'].upper()}: {light['text']}."),
           dict(c="green" if adv >= dec else "red", t=f"Last session, F&O stocks: {adv} up, {dec} down."),
           dict(c="gray", t=f"{nh} F&O stocks within 2% of their 52-week high, {nl} within 2% of their 52-week low."),
           dict(c="gray", t=f"Strongest sectors (20 days vs Nifty): {', '.join(top)}. Weakest: {', '.join(bot)}."),
           dict(c="gray", t=f"{hi} F&O stocks pass all 5 filters and are on the watchlist for the next session (trigger: above previous day high).")]
    vix = next((c for c in cards if c["name"] == "India VIX"), None)
    if vix: out.append(dict(c="green" if vix["chg"] < 0 else "red", t=f"India VIX {vix['last']} ({vix['chg']:+.1f}%)."))
    return out

def main():
    test = "--from-file" in sys.argv
    asof = dt.date.fromisoformat(sys.argv[sys.argv.index("--asof") + 1]) if "--asof" in sys.argv else None
    raw_daily, raw_idx, lots = {}, {}, {}
    if test:
        R = json.load(gzip.open(sys.argv[sys.argv.index("--from-file") + 1], "rt"))
        raw_daily = {s: x for s, x in R["daily"].items() if s in FNO}
        raw_idx = {"Nifty 50": R["index"].get("NIFTY"), "Smallcap 250": R["index"].get("NIFTY SMALLCAP 250"),
                   "Microcap 250": R["index"].get("NIFTY MICROCAP250"), "India VIX": R["index"].get("INDIA VIX")}
    else:
        dh = Dhan()
        try:
            eq, idx, lots = dh.master()
        except Exception as e:
            status(False, f"Could not download Dhan scrip master: {e}", "daily"); return
        for card, names in INDEX_WANT.items():
            sid = next((idx[n] for n in names if n in idx), None)
            if sid: raw_idx[card] = dh.daily(sid, "IDX_I", "INDEX", 430)
            else: print("index not found:", card, "| some names:", [k for k in idx if card.split()[0].upper() in k][:8])
        if dh.auth_fail:
            status(False, "Dhan rejected the token. Replace the DHAN_TOKEN secret, then run the workflow again.", "daily"); return
        for i, s in enumerate(FNO, 1):
            sid = eq.get(s)
            if sid:
                x = dh.daily(sid); time.sleep(0.2)
                if x: raw_daily[s] = x
            if dh.auth_fail:
                status(False, "Dhan rejected the token. Replace the DHAN_TOKEN secret, then run the workflow again.", "daily"); return
        print("daily fetched", len(raw_daily), "errors", dh.errors)
        if len(raw_daily) < 150:
            status(False, f"Only {len(raw_daily)} stocks downloaded - page not updated.", "daily"); return
    nb = to_bars(raw_idx["Nifty 50"], asof); nc = [x["c"] for x in nb]
    asof_d = nb[-1]["d"]
    bars = {s: to_bars(x, asof) for s, x in raw_daily.items()}
    bars = {s: b for s, b in bars.items() if len(b) >= 60 and b[-1]["d"] == asof_d}
    bo = {s: breakout_dates(b) for s, b in bars.items()}
    bd = {s: breakdown_dates(b) for s, b in bars.items()}
    OPT = getattr(dh, "opt", {}) if not test else {}
    d7 = (dt.date.fromisoformat(asof_d) - dt.timedelta(days=7)).isoformat()
    F = {}
    for s, b in bars.items():
        sec = INFO.get(s, {}).get("sec")
        peers = sum(1 for p, dd in bo.items() if p != s and INFO.get(p, {}).get("sec") == sec and dd and dd[-1] >= d7)
        f = features(b, nc, peers)
        f.update(sym=s, cap=CAP.get(s, "-"), mcap=INFO.get(s, {}).get("mcap"), name=INFO.get(s, {}).get("n", s), sec=sec, ind=INFO.get(s, {}).get("ind"), bi=INFO.get(s, {}).get("bi"),
                 lot=lots.get(s), l52=min(x["l"] for x in b[-250:]),
                 bo_week=bool(bo[s] and bo[s][-1] >= (dt.date.fromisoformat(asof_d) - dt.timedelta(days=7)).isoformat()),
                 flow=round((sum(x["c"] * x["v"] for x in b[-5:]) / 5) / max(1, sum(x["c"] * x["v"] for x in b[-50:]) / 50), 2))
        f["score0"], f["parts"] = base_score(f)
        f["warn"] = warnings(f)
        f["fail"] = gates_failed(f)
        f["peers_down"] = sum(1 for p, dd in bd.items() if p != s and INFO.get(p, {}).get("sec") == sec and dd and dd[-1] >= d7)
        sc, pt = base_score_short(f)
        f["short"] = dict(score0=sc, parts=pt, fail=gates_failed_short(f))
        f["opt_long"] = option_name(s, OPT.get(s), f["close"], "long"); f["opt_short"] = option_name(s, OPT.get(s), f["close"], "short")
        F[s] = f
    light = market_light(nc, [x["h"] for x in nb])
    cards = [index_card(k, to_bars(v, asof)) for k, v in raw_idx.items() if v]
    secs = group_table(F, "sec"); inds = group_table(F, "ind")
    # rotation arrow: sector RS20 five sessions ago
    for row in secs:
        prev = []
        for s in row["stocks"]:
            b = bars[s]
            if len(b) > 26 and len(nc) > 26: prev.append((b[-6]["c"] / b[-26]["c"] - 1) * 100 - (nc[-6] / nc[-26] - 1) * 100)
        row["rs20_prev"] = round(sum(prev) / len(prev), 1) if prev else None
    log = load("log.json", []) or []
    log = update_log(log, bars)
    charts = {s: dict(d=[x["d"] for x in b[-130:]], o=[x["o"] for x in b[-130:]], h=[x["h"] for x in b[-130:]],
                      l=[x["l"] for x in b[-130:]], c=[x["c"] for x in b[-130:]], v=[x["v"] for x in b[-130:]]) for s, b in bars.items()}
    funnel = [["F&O stocks", len(F)]]; left = list(F.values())
    for k, txt, g in GATES:
        left = [f for f in left if g(f)]; funnel.append([txt.replace("Not ", "").replace("More than 15% below", "Within 15% of").replace("Weaker", "Stronger").replace("under", "Rs 20 cr+ /"), len(left)])
    funnel[1][0] = "Liquid (Rs 20 cr+ a day)"; funnel[2][0] = "Price 3-10% above buyers' price"; funnel[3][0] = "Stage-2 uptrend"
    funnel[4][0] = "Within 15% of 52-week high"; funnel[5][0] = "Stronger than Nifty (60 days)"
    funnel_s = [["F&O stocks", len(F)]]; left = list(F.values())
    for (k, txt, g), nm in zip(SHORT_GATES, ["Liquid (Rs 20 cr+ a day)", "Price 3-10% below buyers' price", "Stage-4 downtrend", "Within 15% of 52-week low", "Weaker than Nifty (60 days)"]):
        left = [f for f in left if g(f)]; funnel_s.append([nm, len(left)])
    out = dict(asof=asof_d, funnel=funnel, funnel_s=funnel_s, made=now_ist().strftime("%Y-%m-%d %H:%M IST"), light=light, cards=cards,
               brief=brief(F, light, secs, cards), sectors=secs, industries=inds, stocks=F, log=log_summary(log),
               weights=WEIGHTS)
    save("daily.json", out); save("charts.json", charts); save("log.json", log); save("nifty_close.json", nc)
    status(True, f"Evening scan OK: {len(F)} F&O stocks, data as of {asof_d}", "daily")
    print("ok", len(F), "stocks | light", light["color"], "| sectors", len(secs))

if __name__ == "__main__":
    main()
