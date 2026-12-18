"""VCP detector (rule v1). Works on one stock + one timeframe of candles."""
import numpy as np

P = {
 '5':  dict(look=225, base=(24, 70), rise_min=2.5, range_max=1.3, last_pb_max=0.5, near_max=0.8, retr_floor=0.5),
 '15': dict(look=130, base=(16, 45), rise_min=4.0, range_max=2.2, last_pb_max=0.9, near_max=1.2, retr_floor=0.5),
 '60': dict(look=60,  base=(8, 22),  rise_min=7.0, range_max=4.5, last_pb_max=1.8, near_max=2.0, retr_floor=0.5),
}

def _arr(x, k):
    return np.array(x[k], dtype=float)

def _swings(h, l, thr):
    pts = []; dirn = 0; hi = (0, h[0]); lo = (0, l[0])
    for i in range(1, len(h)):
        if h[i] > hi[1]: hi = (i, h[i])
        if l[i] < lo[1]: lo = (i, l[i])
        if dirn >= 0 and (hi[1]-l[i])/hi[1]*100 >= thr and i > hi[0]:
            pts.append((hi[0], hi[1], 'H')); dirn = -1; lo = (i, l[i])
        elif dirn <= 0 and (h[i]-lo[1])/lo[1]*100 >= thr and i > lo[0]:
            pts.append((lo[0], lo[1], 'L')); dirn = 1; hi = (i, h[i])
    return pts

def detect(x, tf, side='L'):
    """Returns a dict describing the setup, or None. side 'L' = long, 'S' = short (mirror, untested)."""
    p = P[tf]
    o, h, l, c, v = [_arr(x, k) for k in ('open', 'high', 'low', 'close', 'volume')]
    n = len(c)
    if n < p['look'] or n < 70:
        return None
    oh, ol = h.copy(), l.copy()          # original prices, for drawing the base box
    if side == 'S':
        h, l = -ol, -oh; c = -c; o = -o
        off = abs(min(l.min(), h.min(), c.min())) * 2 + 1
        h, l, c, o = h+off, l+off, c+off, o+off
    best = None
    for W in range(p['base'][0], p['base'][1]+1, 4):
        b = slice(n-W, n)
        bh = h[b].max(); bl = l[b].min()
        rng = (bh-bl)/bh*100
        if rng > p['range_max']: continue
        pre = slice(max(0, n-W-p['look']), n-W)
        if pre.stop-pre.start < 20: continue
        plo = l[pre].min()
        rise = (bh-plo)/plo*100
        if rise < p['rise_min']: continue
        retr = (bl-plo)/(bh-plo)
        if retr < p['retr_floor']: continue
        thr = max(rng/6, 0.08)
        sw = _swings(h[b], l[b], thr)
        pbs = []
        for k in range(len(sw)-1):
            if sw[k][2] == 'H' and sw[k+1][2] == 'L':
                pbs.append((sw[k][1]-sw[k+1][1])/sw[k][1]*100)
        if len(pbs) < 2: continue
        shrink = all(pbs[i+1] <= pbs[i]*1.05 for i in range(len(pbs)-1)) or pbs[-1] <= 0.6*max(pbs)
        if not shrink: continue
        if pbs[-1] > p['last_pb_max']: continue
        dist = (bh-c[-1])/bh*100
        if dist > p['near_max'] or c[-1] > bh*1.003: continue
        t = W//3
        vr = v[b][-t:].mean()/max(v[b][:t].mean(), 1)
        if vr > 0.85: continue
        ma = c[-50:].mean(); ma0 = c[-60:-10].mean()
        if not (c[-1] > ma >= ma0*0.999): continue
        cand = dict(W=W, rise=round(rise, 1), range=round(rng, 2),
                    pbs=[round(q, 2) for q in pbs], dist=round(dist, 2),
                    vr=round(vr, 2), retr=round(retr, 2))
        if side == 'L':
            cand['top'] = float(oh[b].max()); cand['bot'] = float(ol[b].min())
        else:
            cand['top'] = float(oh[b].max()); cand['bot'] = float(ol[b].min())
        if best is None or cand['range'] < best['range']:
            best = cand
    return best
