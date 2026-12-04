"""
Walk-forward replay of the CURRENT intraday engine (IntradayEngine.analyze_stock) on history.

  python research/intraday_engine_audit.py [FROM=2025-01-01] [TO=2026-12-04] [N_STOCKS=100]

At each scheduled scan time (9:45 and 13:30 IST) the engine sees only the 15-minute bars that
had finished by then. Each BUY / SHORT signal is traded the way its card says:
enter at the next bar's open (skip if that open is already past the stop), the card's stop and
target (touch; if both in one bar, the stop counts), else square off at the 15:00 bar's close.
Costs: 0.15% of price per round trip (STT, charges, slippage).

Stand-ins (no history exists for them): sector heat off, earnings block off, Kite market depth
off, cross-scan persistence empty. India VIX and advance/decline are rebuilt from history.
"""
import asyncio, os, pickle, sys, time, warnings
from datetime import datetime, timedelta, time as dtime

import numpy as np
import pandas as pd
import pytz

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

IST = pytz.timezone("Asia/Kolkata")
DATA = os.path.join(HERE, "data", "intraday")
OUT = os.path.join(HERE, "data", "intraday_engine_audit.pkl")
SKIPS = {}
DECISIONS = [dtime(9, 45), dtime(13, 30)]
COST = 0.0015


def load(sym):
    df = pd.read_pickle(os.path.join(DATA, sym.replace("^", "_") + ".pkl")).astype(float)
    return df


class FakeDT(datetime):
    current = datetime(2026, 1, 1, 9, 45)  # IST-naive, set per decision

    @classmethod
    def now(cls, tz=None):
        return IST.localize(cls.current) if tz is not None else cls.current

    @classmethod
    def utcnow(cls):
        return cls.current - timedelta(hours=5, minutes=30)


def index_contexts(nifty, vix, ad, days):
    """Rebuild IntradayEngine._get_index_context for every (day, decision time), in order."""
    from app.services import ta_intraday
    out, regime = {}, "Mixed"
    for d in days:
        for T in DECISIONS:
            ts = datetime.combine(d, T)
            n = nifty[(nifty.index <= ts - timedelta(minutes=15)) & (nifty.index >= ts - timedelta(days=7))]
            if len(n) < 30:
                continue
            close = n["close"].iloc[-1]
            adx = ta_intraday.ADXIndicator(high=n["high"], low=n["low"], close=n["close"]).adx()
            curr_adx, adx_ma = adx.iloc[-1], adx.iloc[-6:].mean()
            dates = pd.Series(n.index.date).unique()
            prev_close = n[n.index.date == dates[-2]]["close"].iloc[-1]
            day_ret = (close - prev_close) / prev_close
            if regime == "Trend":
                if curr_adx < 18 and adx_ma < 20 and abs(day_ret) < 0.002:
                    regime = "Range"
            elif (curr_adx > 25 and adx_ma > 22) or abs(day_ret) > 0.004:
                regime = "Trend"
            strength, weight = "NORMAL", 1.0
            if regime == "Trend":
                strength, weight = ("STRONG_TREND", 1.15) if curr_adx > 30 else ("WEAK_TREND", 1.05)
            elif curr_adx < 20:
                strength, weight = "CHOP", 0.85
            v = vix[vix.index <= ts - timedelta(minutes=15)]["close"]
            n_tz = n.copy()
            n_tz.index = n_tz.index.tz_localize(IST)
            out[(d, T)] = {
                "day_change_pct": round(day_ret * 100, 2), "india_vix": float(v.iloc[-1]) if len(v) else 15.0,
                "regime": regime, "regime_strength": strength,
                "market_trend": "BULLISH" if day_ret > 0.003 else ("BEARISH" if day_ret < -0.003 else "NEUTRAL"),
                "sector_momentum_stall": bool(n["high"].iloc[-1] < n["high"].iloc[-3]),
                "regime_weight": weight, "15m_returns": n_tz["close"].pct_change().dropna(),
                "vwap": ta_intraday.IntradayTechnicalAnalysis.calculate_vwap(n_tz), "close": close,
                "ad_ratio": ad.get((d, T), 1.0),
            }
    return out


def simulate(day_bars, i_entry, is_short, stop, target):
    """Trade from bar i_entry (enter at its open) to the 15:00 bar. Returns (R, reason) or None."""
    if i_entry >= len(day_bars):
        return None
    entry = day_bars["open"].iat[i_entry]
    risk = (stop - entry) if is_short else (entry - stop)
    if risk <= 0:
        return None
    cost_r = entry * COST / risk
    sgn = -1 if is_short else 1
    for j in range(i_entry, len(day_bars)):
        hi, lo = day_bars["high"].iat[j], day_bars["low"].iat[j]
        hit_stop = hi >= stop if is_short else lo <= stop
        hit_tgt = (lo <= target) if is_short else (hi >= target)
        if hit_stop:
            return sgn * (stop - entry) / risk - cost_r, "STOP"
        if hit_tgt:
            return sgn * (target - entry) / risk - cost_r, "TARGET"
        if day_bars.index[j].time() >= dtime(15, 0):
            return sgn * (day_bars["close"].iat[j] - entry) / risk - cost_r, "EOD"
    return sgn * (day_bars["close"].iat[-1] - entry) / risk - cost_r, "EOD"


async def main():
    frm = pd.Timestamp(sys.argv[1] if len(sys.argv) > 1 else "2025-01-01")
    to = pd.Timestamp(sys.argv[2] if len(sys.argv) > 2 else "2026-12-04")
    n_st = int(sys.argv[3]) if len(sys.argv) > 3 else 100

    import app.services.intraday_engine as ie
    from app.services.earnings_service import earnings_service
    ie.datetime = FakeDT
    earnings_service.is_in_earnings_window = lambda s: False
    eng = ie.IntradayEngine()
    eng._save_persistence_cache = lambda: None

    hist = pickle.load(open(os.path.join(HERE, "data", "history.pkl"), "rb"))["prices"]
    files = sorted(f[:-4] for f in os.listdir(DATA) if f.endswith(".pkl") and not f.startswith("_"))
    syms = files[:n_st]
    nifty = load("^NSEI")
    vix = load("^INDIAVIX") if os.path.exists(os.path.join(DATA, "_INDIAVIX.pkl")) else pd.DataFrame({"close": []})
    days = sorted({d for d in nifty.index.normalize() if frm <= d <= to})
    days = [d.date() for d in days]

    # advance/decline across the loaded universe at each decision time
    print("building market breadth...", flush=True)
    start = frm - pd.Timedelta(days=60)
    bars = {s: load(s) for s in syms}
    bars = {s: b[b.index >= start] for s, b in bars.items()}
    up = {k: 0 for k in [(d, T) for d in days for T in DECISIONS]}
    dn = dict(up)
    for s, b in bars.items():
        dclose = b["close"].groupby(b.index.normalize()).last()
        prev = dclose.shift(1)
        closes = b["close"]
        for d in days:
            p = prev.get(pd.Timestamp(d))
            if p is None or np.isnan(p):
                continue
            for T in DECISIONS:
                c = closes.get(pd.Timestamp(datetime.combine(d, T) - timedelta(minutes=15)))
                if c is None:
                    continue
                if c > p: up[(d, T)] += 1
                else: dn[(d, T)] += 1
    ad = {k: up[k] / max(dn[k], 1) for k in up}
    ctxs = index_contexts(nifty, vix, ad, days)
    print(f"contexts: {len(ctxs)}  stocks: {len(syms)}  days: {len(days)}", flush=True)

    rows, t0, calls = [], time.time(), 0
    global SKIPS
    SKIPS = {}
    for k, s in enumerate(syms):
        b = bars[s]
        daily = hist.get(s)
        for d in days:
            day_bars = b[b.index.normalize() == pd.Timestamp(d)]
            if len(day_bars) < 20:
                continue
            for T in DECISIONS:
                ctx = ctxs.get((d, T))
                if ctx is None:
                    continue
                ts = datetime.combine(d, T)
                seen = b[(b.index <= ts - timedelta(minutes=15)) & (b.index >= ts - timedelta(days=7))].copy()
                if len(seen) < 100:
                    continue
                seen.index = seen.index.tz_localize(IST)
                h1 = b[(b.index <= ts - timedelta(minutes=15)) & (b.index >= ts - timedelta(days=40))]
                h1 = h1.resample("60min", origin="start_day", offset="15min").agg(
                    {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
                d1 = daily[daily.index < pd.Timestamp(d)].tail(260) if daily is not None else None
                pulse = {s: {"15m": seen, "1h": h1, "1d": d1, "price": float(seen["close"].iat[-1])}}
                FakeDT.current = ts
                eng.persistence_cache = {}
                calls += 1
                try:
                    res = await eng.analyze_stock(s, global_index_ctx=ctx, pulse_data=pulse, sector_heat=None)
                except Exception as e:
                    res = {"skip_reason": f"error {e}"}
                if not res or res.get("skip_reason") or res.get("score") is None:
                    why = (res or {}).get("skip_reason", "none")
                    why = why.split("(")[0].strip()
                    SKIPS[why] = SKIPS.get(why, 0) + 1
                    continue
                sig = res.get("signal", "")
                is_short = "SHORT" in str(res.get("alpha_mode", res.get("mode", ""))) or sig in ("SELL_SHORT", "SELL_STRONG")
                i_entry = int(np.searchsorted(day_bars.index.values, np.datetime64(ts)))
                out = None
                if res.get("stop_loss") and res.get("target"):
                    out = simulate(day_bars, i_entry, is_short, float(res["stop_loss"]), float(res["target"]))
                rows.append({"date": pd.Timestamp(d), "time": T.strftime("%H:%M"), "symbol": s, "score": res["score"],
                             "signal": sig, "mode": res.get("alpha_mode") or res.get("mode"), "short": is_short,
                             "entry_card": res.get("entry"), "stop": res.get("stop_loss"), "target": res.get("target"),
                             "R": out[0] if out else np.nan, "exit": out[1] if out else None})
        el = time.time() - t0
        print(f"[{k+1}/{len(syms)}] {s}: {len(rows)} scored rows, {calls} calls, {el/max(calls,1)*1000:.0f} ms/call, {el/60:.1f} min",
              flush=True)
        pd.DataFrame(rows).to_pickle(OUT)
    print("skip reasons:", dict(sorted(SKIPS.items(), key=lambda kv: -kv[1])), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
