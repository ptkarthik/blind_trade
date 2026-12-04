"""
Long-term "analyst checklist" — the price-based questions a long-term investor asks before
owning a stock for the next six months, turned into numbers. Shared by
research/longterm_model_research.py (learns the weights) and the live long-term scan.

Fundamentals (ROE, debt, growth) are deliberately NOT here: no point-in-time history exists
for them, so they cannot be tested. The app shows them separately, marked untested.

Everything is causal (daily bars up to and including the scoring day).

  1. TREND       — Is it in a long-term uptrend? (200-day average, its slope, the stack)
  2. MOMENTUM    — Has it been a winner over 12, 6 and 3 months (skipping the last month)?
  3. LEADERSHIP  — Is it beating Nifty, and how close is it to its 52-week high?
  4. QUALITY     — Was the climb smooth (steady up-weeks, straight-line trend) or lottery-like?
  5. RISK        — Volatility, worst drawdown, sensitivity to the market (beta)
  6. SIZE        — Traded value (a stand-in for size/liquidity)
  7. REVERSAL    — Very long-term (3-year) run-up, which tends to mean-revert
  8. MARKET      — Is the overall market in an uptrend?
"""
import numpy as np
import pandas as pd

FEATURES = {
    "above_200":      ("TREND", "Price vs 200-day average %"),
    "sma200_slope":   ("TREND", "200-day average change over 3 months %"),
    "stage2":         ("TREND", "Price > 50 > 200-day averages (1 = yes)"),
    "mom_12_1":       ("MOMENTUM", "12-month return, skipping the last month %"),
    "mom_6":          ("MOMENTUM", "6-month return %"),
    "mom_1":          ("MOMENTUM", "Last-month return % (short-term reversal)"),
    "rs_12":          ("LEADERSHIP", "12-month return vs Nifty (pp)"),
    "dist_52wh":      ("LEADERSHIP", "% below the 52-week high"),
    "up_weeks":       ("QUALITY", "Share of up-weeks over the last year"),
    "trend_r2":       ("QUALITY", "Straightness of the 1-year trend (R², 0-1)"),
    "vol_1y":         ("RISK", "Annualised volatility %"),
    "maxdd_1y":       ("RISK", "Worst drop from a peak in the last year %"),
    "beta_1y":        ("RISK", "Beta vs Nifty (1 year)"),
    "log_turnover":   ("SIZE", "Traded value (log of 3-month average, ₹ crore)"),
    "ret_3y":         ("REVERSAL", "3-year return %"),
    "mkt_above_200":  ("MARKET", "Nifty above its 200-day average (1 = yes)"),
}

HOLD_DAYS = 126          # six months of trading days
MIN_PRICE = 30.0
MIN_TURNOVER_CR = 5.0    # 3-month average daily traded value, ₹ crore (at the time)
COST = 0.0025            # delivery round trip (STT both sides, charges, slippage)


def _rolling_r2(logp: pd.Series, n: int) -> pd.Series:
    """R² of a straight line fitted to the last n log prices (vectorised)."""
    x = np.arange(n, dtype=float)
    xm = x.mean()
    sxx = ((x - xm) ** 2).sum()
    ym = logp.rolling(n).mean()
    sxy = logp.rolling(n).apply(lambda y: ((x - xm) * (y - y.mean())).sum(), raw=True)
    syy = logp.rolling(n).var(ddof=0) * n
    return (sxy ** 2) / (sxx * syy.replace(0, np.nan))


def build_features(df: pd.DataFrame, nifty_close: pd.Series, dates=None) -> pd.DataFrame:
    """
    df: daily OHLCV for one stock; nifty_close: Nifty daily closes. Returns features for every
    day (or only `dates` if given, which is much faster for the slow R² column), plus `eligible`.
    """
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    c, v = df["close"], df["volume"]
    n = nifty_close.reindex(df.index).ffill()
    ret = c.pct_change()
    nret = n.pct_change()

    out = pd.DataFrame(index=df.index)
    sma50, sma200 = c.rolling(50).mean(), c.rolling(200).mean()
    out["above_200"] = (c / sma200 - 1) * 100
    out["sma200_slope"] = (sma200 / sma200.shift(63) - 1) * 100
    out["stage2"] = ((c > sma50) & (sma50 > sma200)).astype(float)
    out["mom_12_1"] = (c.shift(21) / c.shift(252) - 1) * 100
    out["mom_6"] = (c / c.shift(126) - 1) * 100
    out["mom_1"] = (c / c.shift(21) - 1) * 100
    out["rs_12"] = ((c / c.shift(252)) - (n / n.shift(252))) * 100
    out["dist_52wh"] = (1 - c / df["high"].rolling(252).max()) * 100
    wk = c.shift(0) / c.shift(5) - 1
    out["up_weeks"] = (wk > 0).astype(float).rolling(252).mean().where(wk.notna())  # overlapping 5-day windows
    out["vol_1y"] = ret.rolling(252).std() * np.sqrt(252) * 100
    peak = c.rolling(252).max()
    out["maxdd_1y"] = (1 - c / peak).rolling(252).max() * 100
    cov = ret.rolling(252).cov(nret)
    out["beta_1y"] = cov / nret.rolling(252).var()
    turnover_cr = (c * v).rolling(63).mean() / 1e7
    out["log_turnover"] = np.log10(turnover_cr.clip(lower=0.01))
    out["ret_3y"] = (c / c.shift(756) - 1) * 100
    nsma200 = n.rolling(200).mean()
    out["mkt_above_200"] = (n > nsma200).astype(float).where(nsma200.notna())

    logp = np.log(c)
    if dates is not None:
        out = out.loc[out.index.intersection(dates)]
        r2 = []
        x = np.arange(252, dtype=float)
        xm = x - x.mean()
        for d in out.index:
            i = df.index.get_loc(d)
            if i < 251:
                r2.append(np.nan)
                continue
            y = logp.values[i - 251:i + 1]
            ym = y - y.mean()
            den = (xm ** 2).sum() * (ym ** 2).sum()
            r2.append(((xm * ym).sum() ** 2) / den if den > 0 else np.nan)
        out["trend_r2"] = r2
    else:
        out["trend_r2"] = _rolling_r2(logp, 252)

    close = c.reindex(out.index)
    out["eligible"] = (close >= MIN_PRICE) & (turnover_cr.reindex(out.index) >= MIN_TURNOVER_CR)
    out["close"] = close
    return out


def checklist_reasons(values: pd.Series, contributions: dict) -> list:
    """UI reasons, strongest first. The two 12-month measures (absolute and vs Nifty) are
    nearly the same information with opposite-signed weights, so they are shown as one item."""
    contributions = dict(contributions)
    items = []
    if "mom_12_1" in contributions and "rs_12" in contributions:
        imp = contributions.pop("mom_12_1") + contributions.pop("rs_12")
        txt = (f"12-month performance: {float(values['mom_12_1']):+.1f}% (skipping the last month), "
               f"{float(values['rs_12']):+.1f}pp vs Nifty")
        items.append({"text": txt, "impact": round(float(imp), 1), "label": "MOMENTUM",
                      "value": round(float(values["rs_12"]), 2), "type": "positive" if imp > 0 else "negative",
                      "layer": 1 if imp > 0 else 3})
    for f, imp in contributions.items():
        group, label = FEATURES[f]
        val = values.get(f)
        shown = ("Yes" if val == 1 else "No") if f in ("stage2", "mkt_above_200") else round(float(val), 2)
        items.append({"text": f"{label}: {shown}", "impact": round(float(imp), 1), "label": group,
                      "value": shown, "type": "positive" if imp > 0 else "negative",
                      "layer": 1 if imp > 0 else 3})
    return sorted(items, key=lambda it: -abs(it["impact"]))
