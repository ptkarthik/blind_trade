"""
Intraday "analyst checklist" — the questions an experienced intraday trader asks before
taking an opening-range breakout (long) or breakdown (short), turned into numbers.
Shared by research/intraday_model_research.py (learns the weights) and the live engine,
so what is tested is exactly what runs. Input is 15-minute bars only (IST-naive index,
bar START times, 9:15 ... 15:15). Everything is causal: a value on bar k uses bars <= k.

The analyst's order of thinking (all signed so that + means "with the trade"):
  1. MARKET     — Is Nifty moving my way today, and is it above/below its open?
  2. CONTEXT    — Gap from yesterday, daily trend, room to yesterday's high/low.
  3. STRENGTH   — Is the stock beating (or for shorts, lagging) Nifty today and this week?
  4. VOLUME     — Is volume unusually heavy for this time of day? Is the breakout bar heavy?
  5. RANGE      — How wide was the opening range vs normal? How late is the breakout?
  6. VWAP       — Distance from VWAP; is VWAP sloping my way?
  7. EXTENSION  — How much of a normal day's range is already used? 15-min RSI.
  8. BAR        — Did the breakout bar close strong? Is it an outsized bar?
  9. RISK       — Stop distance in % and in 15-min ATRs.
"""
import numpy as np
import pandas as pd

FEATURES = {
    "mkt_day_ret":     ("MARKET", "Nifty move today % (with the trade)"),
    "mkt_vs_open":     ("MARKET", "Nifty vs its open % (with the trade)"),
    "gap_pct":         ("CONTEXT", "Gap from yesterday's close % (with the trade)"),
    "daily_trend":     ("CONTEXT", "Yesterday's close vs 20-day average % (with the trade)"),
    "above_sma50":     ("CONTEXT", "Daily trend agrees: price vs 50-day average (1 = yes)"),
    "room_pdh":        ("CONTEXT", "Distance past yesterday's high/low, in daily ATRs"),
    "rs_day":          ("STRENGTH", "Today's move vs Nifty (pp, with the trade)"),
    "rs_5d":           ("STRENGTH", "5-day move vs Nifty (pp, with the trade)"),
    "rvol_tod":        ("VOLUME", "Volume so far vs normal for this time of day"),
    "bar_vol_ratio":   ("VOLUME", "Breakout-bar volume vs normal for this slot"),
    "or_width_atr":    ("RANGE", "Opening-range width in daily ATRs"),
    "minutes_in":      ("RANGE", "Minutes since the open when it broke"),
    "vwap_dist":       ("VWAP", "Distance from VWAP % (with the trade)"),
    "vwap_slope":      ("VWAP", "VWAP slope over the last hour % (with the trade)"),
    "day_range_used":  ("EXTENSION", "Today's move from the open, in daily ATRs (with the trade)"),
    "rsi15":           ("EXTENSION", "15-minute RSI (with the trade: 50 = neutral)"),
    "bar_close_pos":   ("BAR", "Breakout bar closed near its high/low (1 = at the extreme)"),
    "bar_range_atr":   ("BAR", "Breakout bar size in 15-min ATRs"),
    "risk_pct":        ("RISK", "Stop distance % of price"),
    "risk_atr":        ("RISK", "Stop distance in 15-min ATRs"),
}

OR_BARS = 2                 # opening range = 9:15 and 9:30 bars (complete at 9:45)
LAST_SIGNAL_BAR = "13:30"   # last bar whose close may trigger (entry by 13:45)
EXIT_BAR = "15:00"          # square off at the close of the 15:00 bar (15:15)
STOP_ATR_MIN, STOP_ATR_MAX = 0.5, 1.5
MAX_ENTRY_SLIP_ATR = 0.5    # skip if the next open is already > 0.5 ATR past the signal close
TARGET_R = 2.0
MIN_PRICE = 50.0
MIN_TURNOVER_CR = 20.0      # 20-day average daily traded value, crore
COST = 0.0015               # round trip incl. STT, charges and slippage, fraction of price
_EXIT_T = pd.Timestamp(EXIT_BAR).time()


def _rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _daily(df):
    g = df.groupby(df.index.normalize())
    d = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                      "close": g["close"].last(), "volume": g["volume"].sum()})
    pc = d["close"].shift(1)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - pc).abs(), (d["low"] - pc).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    d["ema20"] = d["close"].ewm(span=20, adjust=False).mean()
    d["sma50"] = d["close"].rolling(50).mean()
    d["turnover_cr"] = (d["close"] * d["volume"]).rolling(20).mean() / 1e7
    d["ret5"] = d["close"] / d["close"].shift(5) - 1
    return d


def _nifty_frame(nifty: pd.DataFrame, index) -> pd.DataFrame:
    n = nifty[["open", "close"]].astype(float)
    day = n.index.normalize()
    nd = n.groupby(day).agg(open=("open", "first"), close=("close", "last"))
    prev_close = nd["close"].shift(1)
    out = pd.DataFrame(index=n.index)
    out["n_close"] = n["close"]
    out["n_prev"] = prev_close.reindex(day).values
    out["n_open"] = nd["open"].reindex(day).values
    out["n_ret5"] = (nd["close"].shift(1) / nd["close"].shift(6) - 1).reindex(day).values
    return out.reindex(index)


def build_features(df: pd.DataFrame, nifty: pd.DataFrame) -> pd.DataFrame:
    """
    df, nifty: 15-minute OHLCV bars (IST-naive start times). Returns, per bar, the long and
    short versions of every feature (prefix L_/S_), plus event flags, stops and bookkeeping.
    """
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[(df.index.time >= pd.Timestamp("09:15").time()) & (df.index.time <= pd.Timestamp("15:15").time())]
    day = df.index.normalize()
    o, h, l, c, v = df["open"], df["high"], df["low"], df["close"], df["volume"]
    gb = df.groupby(day)
    bar_no = gb.cumcount()

    dd = _daily(df)
    prev = dd.shift(1)                       # yesterday's completed daily values
    P = prev.reindex(day)
    P.index = df.index

    # opening range
    or_hi = h.where(bar_no < OR_BARS).groupby(day).transform("max")
    or_lo = l.where(bar_no < OR_BARS).groupby(day).transform("min")
    day_open = gb["open"].transform("first")

    # VWAP (cumulative typical price x volume)
    tp = (h + l + c) / 3
    vwap = (tp * v).groupby(day).cumsum() / v.groupby(day).cumsum().replace(0, np.nan)
    # VWAP an hour ago, or at the first bar when less than an hour has passed (still causal)
    vwap_prev4 = vwap.groupby(day).shift(4).fillna(vwap.groupby(day).transform("first"))

    # 15-min ATR across days, RSI
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    atr15 = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rsi = _rsi(c)

    # time-of-day volume baselines (prior 20 sessions, same slot)
    vt = pd.DataFrame({"d": day, "k": bar_no.values, "v": v.values})
    piv = vt.pivot_table(index="d", columns="k", values="v", aggfunc="sum")
    cum = piv.cumsum(axis=1)
    base_cum = cum.rolling(20, min_periods=10).mean().shift(1)
    base_bar = piv.rolling(20, min_periods=10).mean().shift(1)
    key = pd.MultiIndex.from_arrays([day, bar_no.values])
    cum_today = cum.stack().reindex(key).values
    rvol = cum_today / base_cum.stack().reindex(key).values
    bar_vr = v.values / base_bar.stack().reindex(key).values

    nf = _nifty_frame(nifty, df.index)
    mkt_ret = (nf["n_close"] / nf["n_prev"] - 1) * 100
    mkt_vs_open = (nf["n_close"] / nf["n_open"] - 1) * 100
    stock_ret = (c / P["close"] - 1) * 100

    out = pd.DataFrame(index=df.index)
    out["bar_no"] = bar_no.values
    out["close"] = c
    out["or_hi"], out["or_lo"], out["vwap"], out["atr15"] = or_hi, or_lo, vwap, atr15
    out["tradable"] = (P["close"] >= MIN_PRICE) & (P["turnover_cr"] >= MIN_TURNOVER_CR) & P["sma50"].notna()

    in_window = (bar_no >= OR_BARS) & (df.index.time <= pd.Timestamp(LAST_SIGNAL_BAR).time())
    above = (c > or_hi).astype(int).where(bar_no >= OR_BARS, 0)
    below = (c < or_lo).astype(int).where(bar_no >= OR_BARS, 0)
    first_above = (above == 1) & (above.groupby(day).cumsum() == 1)
    first_below = (below == 1) & (below.groupby(day).cumsum() == 1)
    out["L_event"] = in_window & first_above & (c > vwap) & out["tradable"]
    out["S_event"] = in_window & first_below & (c < vwap) & out["tradable"]

    or_mid = (or_hi + or_lo) / 2
    for side, sgn in (("L", 1), ("S", -1)):
        raw_risk = (c - or_mid) * sgn
        risk = raw_risk.clip(lower=STOP_ATR_MIN * atr15, upper=STOP_ATR_MAX * atr15)
        out[f"{side}_stop"] = c - sgn * risk
        f = {}
        f["mkt_day_ret"] = sgn * mkt_ret
        f["mkt_vs_open"] = sgn * mkt_vs_open
        f["gap_pct"] = sgn * (day_open / P["close"] - 1) * 100
        f["daily_trend"] = sgn * (P["close"] / P["ema20"] - 1) * 100
        f["above_sma50"] = ((P["close"] > P["sma50"]) if sgn == 1 else (P["close"] < P["sma50"])).astype(float)
        f["room_pdh"] = ((c - P["high"]) if sgn == 1 else (P["low"] - c)) / P["atr"]
        f["rs_day"] = sgn * (stock_ret - mkt_ret)
        f["rs_5d"] = sgn * (P["ret5"] * 100 - nf["n_ret5"] * 100)
        f["rvol_tod"] = pd.Series(rvol, index=df.index)
        f["bar_vol_ratio"] = pd.Series(bar_vr, index=df.index)
        f["or_width_atr"] = (or_hi - or_lo) / P["atr"]
        f["minutes_in"] = (bar_no + 1) * 15.0
        f["vwap_dist"] = sgn * (c / vwap - 1) * 100
        f["vwap_slope"] = sgn * (vwap / vwap_prev4 - 1) * 100
        f["day_range_used"] = sgn * (c - day_open) / P["atr"]
        f["rsi15"] = sgn * (rsi - 50)
        rng = (h - l).replace(0, np.nan)
        f["bar_close_pos"] = (((c - l) / rng) if sgn == 1 else ((h - c) / rng)).fillna(0.5)
        f["bar_range_atr"] = (h - l) / atr15
        f["risk_pct"] = risk / c * 100
        f["risk_atr"] = risk / atr15
        for k in FEATURES:
            out[f"{side}_{k}"] = f[k]
    return out


def simulate(o, h, l, c, times, k, sgn, stop, sig_close, atr, cost=COST):
    """Trade signalled at bar k (same-day arrays). Returns (R, exit_reason, bars_held) or None."""
    if k + 1 >= len(o):
        return None
    entry = o[k + 1]
    risk = sgn * (entry - stop)
    if risk <= 0 or sgn * (entry - sig_close) > MAX_ENTRY_SLIP_ATR * atr:
        return None
    target = entry + sgn * TARGET_R * risk
    cost_r = entry * cost / risk
    for j in range(k + 1, len(o)):
        hit_stop = (l[j] <= stop) if sgn == 1 else (h[j] >= stop)
        hit_tgt = (h[j] >= target) if sgn == 1 else (l[j] <= target)
        if hit_stop:
            # a later bar that opens beyond the stop fills at that open (gap), else at the stop
            px = o[j] if (j > k + 1 and sgn * (o[j] - stop) < 0) else stop
            return sgn * (px - entry) / risk - cost_r, "STOP", j - k
        if hit_tgt:
            return TARGET_R - cost_r, "TARGET", j - k
        if times[j] >= _EXIT_T:
            return sgn * (c[j] - entry) / risk - cost_r, "EOD", j - k
    return sgn * (c[-1] - entry) / risk - cost_r, "EOD", len(o) - 1 - k


def side_row(feat_row: pd.Series, side: str) -> pd.Series:
    """Pull the plain feature vector for one side ('L' or 'S') from a build_features row."""
    return pd.Series({k: feat_row[f"{side}_{k}"] for k in FEATURES})


def checklist_reasons(values: pd.Series, contributions: dict) -> list:
    items = []
    for f, imp in sorted(contributions.items(), key=lambda kv: -abs(kv[1])):
        group, label = FEATURES[f]
        val = values.get(f)
        shown = ("Yes" if val == 1 else "No") if f == "above_sma50" else round(float(val), 2)
        items.append({"text": f"{label}: {shown}", "impact": round(float(imp), 1), "label": group,
                      "value": shown, "type": "positive" if imp > 0 else "negative",
                      "layer": 1 if imp > 0 else 3})
    return items
