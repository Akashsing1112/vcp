"""Market-hours job (every 30 min): today's 5-minute candles for F&O stocks -> price vs previous day high, VWAP,
final score, READY / WAIT / WATCH, and the paper-trade log. Writes docs/s1/live.json, log.json, status.json.
Test without Dhan:  python scanner/live.py --test"""
import os, sys, json, time, random, datetime as dt
sys.path.insert(0, os.path.dirname(__file__))
from common import *

def market_open():
    n = now_ist()
    return n.weekday() < 5 and 9 * 60 + 15 <= n.hour * 60 + n.minute <= 15 * 60 + 35

def evaluate(f, bars, light):
    c = [x[4] for x in bars]; v = [x[5] for x in bars]
    tp = [(x[2] + x[3] + x[4]) / 3 for x in bars]
    vw = sum(tp[i] * v[i] for i in range(len(bars))) / max(1, sum(v))
    px = c[-1]; day_low = min(x[3] for x in bars); day_high = max(x[2] for x in bars)
    live = dict(px=round(px, 2), chg=round((px / f["close"] - 1) * 100, 2), vwap=round(vw, 2), vwap_pct=round((px / vw - 1) * 100, 2),
                above_pdh=px > f["pdh"], pdh_pct=round((px / f["pdh"] - 1) * 100, 2), day_low=day_low, day_high=day_high)
    avp = (px / f["avwap"] - 1) * 100 if f.get("avwap") else None
    ff = dict(f, avwap_pct=None if avp is None else round(avp, 1))
    s, parts = base_score(ff)
    parts["pdh"] = live["above_pdh"]
    if live["above_pdh"]: s += WEIGHTS["pdh"]
    stop = day_low; risk_pct = (px - stop) / px * 100 if px > stop else 0
    warn = warnings(ff, live)
    fail = gates_failed(ff)
    if light["color"] == "red" and s >= 60: st = "WATCH"; why = "Market light red"
    elif s >= 60 and live["above_pdh"] and live["vwap_pct"] <= 1 and 0.4 <= risk_pct <= 4 and (s >= 75 or light["color"] == "green"):
        st = "READY"; why = "All checks pass"
    elif s >= 60:
        st = "WAIT"
        why = ("Wait for previous day high" if not live["above_pdh"] else "Chasing - wait for pullback to VWAP" if live["vwap_pct"] > 1
               else "Stop too wide (over 4%)" if risk_pct > 4 else "Stop too tight" if risk_pct < 0.4 else "Score 60-74 needs a green market")
    elif s >= 45: st = "WATCH"; why = "Score 45-59"
    else: st = "-"; why = ""
    r = px - stop
    live.update(score=s, parts=parts, fail=fail, status=st, why=why, warn=warn, stop=round(stop, 2), risk_pct=round(risk_pct, 2),
                t2=round(px + 2 * r, 2) if r > 0 else None, avwap_pct=ff["avwap_pct"],
                lot_risk=round(f["lot"] * r) if f.get("lot") and r > 0 else None)
    return live

def evaluate_short(f, bars, light):
    """Mirror of the long rules for F&O shorts (futures / puts). NOT tested in our study."""
    c = [x[4] for x in bars]; v = [x[5] for x in bars]
    tp = [(x[2] + x[3] + x[4]) / 3 for x in bars]
    vw = sum(tp[i] * v[i] for i in range(len(bars))) / max(1, sum(v))
    px = c[-1]; day_high = max(x[2] for x in bars)
    avp = (px / f["avwap"] - 1) * 100 if f.get("avwap") else None
    ff = dict(f, avwap_pct=None if avp is None else round(avp, 1))
    s, parts = base_score_short(ff)
    below = px < f["pdl"]; parts["pdl"] = below
    if below: s += 15
    vwp = (px / vw - 1) * 100
    stop = day_high; risk_pct = (stop - px) / px * 100 if stop > px else 0
    fail = gates_failed_short(ff)
    if s >= 60 and below and -1 <= vwp <= 0 and 0.4 <= risk_pct <= 4 and (s >= 75 or light["color"] != "green"):
        st, why = "READY", "All short checks pass (untested rules)"
    elif s >= 60:
        st = "WAIT"
        why = ("Wait for break below previous day low" if not below else "Chasing - more than 1% below VWAP" if vwp < -1
               else "Above VWAP" if vwp > 0 else "Stop too wide (over 4%)" if risk_pct > 4 else "Stop too tight" if risk_pct < 0.4
               else "Score 60-74 short needs a non-green market")
    elif s >= 45: st, why = "WATCH", "Score 45-59"
    else: st, why = "-", ""
    r = stop - px
    return dict(px=round(px, 2), chg=round((px / f["close"] - 1) * 100, 2), vwap=round(vw, 2), vwap_pct=round(vwp, 2),
                below_pdl=below, pdl_pct=round((px / f["pdl"] - 1) * 100, 2), score=s, parts=parts, fail=fail, status=st, why=why,
                stop=round(stop, 2), risk_pct=round(risk_pct, 2), t2=round(px - 2 * r, 2) if r > 0 else None, avwap_pct=ff["avwap_pct"],
                lot_risk=round(f["lot"] * r) if f.get("lot") and r > 0 else None)

def main():
    test = "--test" in sys.argv
    if not test and not market_open() and os.environ.get("FORCE") != "1":
        print("Market closed - nothing to do."); return
    daily = load("daily.json")
    if not daily: print("Run the evening scan first."); return
    F = daily["stocks"]; light = daily["light"]
    m5 = {}
    if test:
        random.seed(2)
        for s, f in F.items():
            px = f["close"]; bars = []
            for i in range(30):
                o = px; px *= 1 + random.uniform(-0.004, 0.0045)
                bars.append([int(time.time()) + i * 300, o, max(o, px) * 1.001, min(o, px) * 0.999, px, random.randint(1000, 9000)])
            m5[s] = bars
    else:
        dh = Dhan(); eq, idx, lots = dh.master()
        for s in F:
            sid = eq.get(s)
            if not sid: continue
            x = dh.m5_today(sid); time.sleep(0.15)
            if dh.auth_fail:
                status(False, "Dhan rejected the token. Replace the DHAN_TOKEN secret, then run the workflow again.", "live"); return
            if x and x["close"]:
                today = now_ist().date()
                m5[s] = [[t, x["open"][i], x["high"][i], x["low"][i], x["close"][i], x["volume"][i]]
                         for i, t in enumerate(x["timestamp"]) if ist_date(t) == today]
                if not m5[s]: m5.pop(s)
        if len(m5) < 100:
            status(False, f"Only {len(m5)} stocks had today's candles - page not updated.", "live"); return
    L, LS = {}, {}
    for s, bars in m5.items():
        if s in F and bars:
            L[s] = evaluate(F[s], bars, light); LS[s] = evaluate_short(F[s], bars, light)
    # paper-trade log: first READY per stock per day
    log = load("log.json", []) or []
    today = now_ist().date().isoformat(); hhmm = now_ist().strftime("%H:%M")
    have = {(t["sym"], t["date"], t.get("side", "long")) for t in log}
    for side, LL in (("long", L), ("short", LS)):
        for s, l in LL.items():
            if l["status"] == "READY" and (s, today, side) not in have:
                log.append(dict(sym=s, side=side, date=today, time=hhmm, entry=l["px"], stop=l["stop"], risk_pct=l["risk_pct"], score=l["score"],
                                light=light["color"], sec=F[s].get("sec"), study5=not l["fail"]))
    keep = {s for s in L if L[s]["score"] >= 45 or LS[s]["score"] >= 45 or not L[s]["fail"] or not LS[s]["fail"]}
    out = dict(date=today, time=now_ist().strftime("%Y-%m-%d %H:%M IST"), live=L, live_s=LS,
               m5={s: [[b[0], round(b[1], 2), round(b[2], 2), round(b[3], 2), round(b[4], 2), b[5]] for b in m5[s]] for s in keep})
    save("live.json", out); save("log.json", log)
    n = {k: sum(1 for l in L.values() if l["status"] == k) for k in ("READY", "WAIT", "WATCH")}
    n["READY short"] = sum(1 for l in LS.values() if l["status"] == "READY")
    status(True, f"Live scan OK at {hhmm}: {n['READY']} ready, {n['WAIT']} wait, {n['WATCH']} watch", "live")
    print("live ok", n)

if __name__ == "__main__":
    main()
