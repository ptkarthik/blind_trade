"""
Swing "analyst checklist" — the questions an experienced swing trader asks before
buying a breakout, turned into numbers. Used by BOTH the research script that learns
the weights (research/swing_model_research.py) and the live engine, so what is
tested is exactly what runs.

Everything here is causal: the value on day t uses only data up to and including t.

The analyst's order of thinking:
  1. MARKET      — Is the tide in? (3 of 4 stocks follow the index)
  2. TREND       — Is the stock in a Stage-2 uptrend? (stacked, rising averages)
  3. LEADERSHIP  — Is it stronger than the market? (relative strength)
  4. BASE        — Did it rest properly first? (shallow, tight, volatility contracting)
  5. BREAKOUT    — Is today's move real? (volume, strong close, clean clearance)
  6. EXTENSION   — Am I late? (distance from short-term averages, recent run-up)
  7. RISK        — Where am I wrong, and is the stop sensible? (stop distance, volatility)
  8. ROOM        — Is there space to run? (distance to the 52-week high / supply)
"""
import numpy as np
import pandas as pd

# Feature name -> (checklist group, plain-English label shown to the user)
FEATURES = {
    "mkt_above_200":   ("MARKET", "Nifty above its 200-day average"),
    "mkt_ret_20d":     ("MARKET", "Nifty 20-day return %"),
    "mkt_sma50_slope": ("MARKET", "Nifty 50-day average rising (% over 10 days)"),
    "stage2":          ("TREND", "Stage-2 stack: price > 50 > 150 > 200-day averages"),
    "sma200_slope":    ("TREND", "200-day average rising (% over 20 days)"),
    "pct_above_52wl":  ("TREND", "% above 52-week low"),
    "rs_63":           ("LEADERSHIP", "3-month return vs Nifty (pp)"),
    "rs_126":          ("LEADERSHIP", "6-month return vs Nifty (pp)"),
    "rs_line_high":    ("LEADERSHIP", "Relative-strength line at a 3-month high"),
    "base_depth":      ("BASE", "Depth of the prior 30-day base %"),
    "tightness_10":    ("BASE", "Tightness: last-10-day range %"),
    "vcp_ratio":       ("BASE", "Volatility contraction (ATR10 / ATR50)"),
    "vol_ratio":       ("BREAKOUT", "Breakout volume vs 50-day average"),
    "close_pos":       ("BREAKOUT", "Close position in the day's range"),
    "clearance":       ("BREAKOUT", "Close above the pivot %"),
    "ext_ema20":       ("EXTENSION", "% above 20-day EMA"),
    "roc_5":           ("EXTENSION", "5-day run-up %"),
    "rsi":             ("EXTENSION", "RSI (14)"),
    "risk_pct":        ("RISK", "Stop distance % of price"),
    "atr_pct":         ("RISK", "Daily volatility (ATR %)"),
    "dist_52wh":       ("ROOM", "% below the 52-week high (0 = at the high)"),
}

LOOKBACK_PIVOT = 20       # breakout = close above the highest high of the prior 20 sessions
MIN_PRICE = 30.0
MIN_TURNOVER_CR = 3.0     # 20-day average traded value, ₹ crore
STOP_ATR_BUFFER = 0.25
MIN_STOP_ATR, MAX_STOP_ATR = 1.0, 2.5
TARGET_R = 2.0            # trade plan: target = 2 x risk
MAX_HOLD_DAYS = 20


def _atr(df: pd.DataFrame, n: int) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - prev_close).abs(),
                    (df["low"] - prev_close).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def build_features(df: pd.DataFrame, nifty_close: pd.Series) -> pd.DataFrame:
    """
    df: daily OHLCV (DatetimeIndex, normalized dates). nifty_close: Nifty 50 closes.
    Returns a DataFrame aligned to df with every checklist feature plus:
      candidate (bool) – a liquid stock closing above its 20-day pivot today
      stop             – structural stop for a trade entered on the next open
    """
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    c, h, l, v = df["close"], df["high"], df["low"], df["volume"]
    n = nifty_close.reindex(df.index).ffill()

    out = pd.DataFrame(index=df.index)
    sma50, sma150, sma200 = c.rolling(50).mean(), c.rolling(150).mean(), c.rolling(200).mean()
    ema20 = c.ewm(span=20, adjust=False).mean()
    atr14, atr10, atr50 = _atr(df, 14), _atr(df, 10), _atr(df, 50)

    # 1. MARKET
    n_sma200, n_sma50 = n.rolling(200).mean(), n.rolling(50).mean()
    out["mkt_above_200"] = (n > n_sma200).astype(float)
    out["mkt_ret_20d"] = (n / n.shift(20) - 1) * 100
    out["mkt_sma50_slope"] = (n_sma50 / n_sma50.shift(10) - 1) * 100

    # 2. TREND
    out["stage2"] = ((c > sma50) & (sma50 > sma150) & (sma150 > sma200)).astype(float)
    out["sma200_slope"] = (sma200 / sma200.shift(20) - 1) * 100
    low_52 = l.rolling(250, min_periods=200).min()
    high_52 = h.rolling(250, min_periods=200).max()
    out["pct_above_52wl"] = (c / low_52 - 1) * 100

    # 3. LEADERSHIP
    out["rs_63"] = ((c / c.shift(63)) - (n / n.shift(63))) * 100
    out["rs_126"] = ((c / c.shift(126)) - (n / n.shift(126))) * 100
    rs_line = c / n
    out["rs_line_high"] = (rs_line >= rs_line.rolling(63).max() * 0.999).astype(float)

    # 4. BASE (measured on the 30 sessions BEFORE today)
    prior_hi = h.shift(1).rolling(30).max()
    prior_lo = l.shift(1).rolling(30).min()
    out["base_depth"] = (prior_hi - prior_lo) / prior_hi * 100
    out["tightness_10"] = (h.shift(1).rolling(10).max() - l.shift(1).rolling(10).min()) / c.shift(1) * 100
    out["vcp_ratio"] = atr10.shift(1) / atr50.shift(1)

    # 5. BREAKOUT
    pivot = h.shift(1).rolling(LOOKBACK_PIVOT).max()
    vol_avg50 = v.shift(1).rolling(50).mean()
    out["vol_ratio"] = v / vol_avg50
    rng = (h - l).replace(0, np.nan)
    out["close_pos"] = ((c - l) / rng).fillna(1.0)
    out["clearance"] = (c / pivot - 1) * 100

    # 6. EXTENSION
    out["ext_ema20"] = (c / ema20 - 1) * 100
    out["roc_5"] = (c / c.shift(5) - 1) * 100
    out["rsi"] = _rsi(c)

    # 7. RISK — structural stop under the pivot / today's low, bounded by 1–2.5 ATR
    raw_stop = np.minimum(pivot, l) - STOP_ATR_BUFFER * atr14
    risk = (c - raw_stop).clip(lower=MIN_STOP_ATR * atr14, upper=MAX_STOP_ATR * atr14)
    out["stop"] = c - risk
    out["risk_pct"] = risk / c * 100
    out["atr_pct"] = atr14 / c * 100

    # 8. ROOM
    out["dist_52wh"] = (1 - c / high_52) * 100

    turnover_cr = (c * v).shift(1).rolling(20).mean() / 1e7
    out["candidate"] = (c > pivot) & (c >= MIN_PRICE) & (turnover_cr >= MIN_TURNOVER_CR) & sma200.notna()
    out["pivot"] = pivot
    return out


def checklist_reasons(row: pd.Series, contributions: dict) -> list:
    """Turn per-feature model contributions into UI 'reasons', strongest first."""
    items = []
    for f, imp in sorted(contributions.items(), key=lambda kv: -abs(kv[1])):
        group, label = FEATURES[f]
        val = row.get(f)
        shown = "Yes" if f in ("mkt_above_200", "stage2", "rs_line_high") and val == 1 else (
            "No" if f in ("mkt_above_200", "stage2", "rs_line_high") else round(float(val), 2))
        items.append({"text": f"{label}: {shown}", "impact": round(float(imp), 1), "label": group,
                      "value": shown, "type": "positive" if imp > 0 else "negative",
                      "layer": 1 if imp > 0 else 3})
    return items
