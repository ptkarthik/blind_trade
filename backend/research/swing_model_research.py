"""
Learn the weights of the swing analyst checklist from history.

  python research/swing_model_research.py build      # features + outcomes for every past breakout
  python research/swing_model_research.py train      # learn on 2014-2019, judge on 2020-2022, write model
  python research/swing_model_research.py final-test # ONE look at 2023-2026 (never used for choices)

Trade plan simulated for every breakout (same as the live engine):
  buy next day's open (skip if it gaps > 2% above the signal close or opens below the stop),
  stop under the pivot / day's low (1-2.5 ATR), target = 2 x risk, else sell at the close of day 20.
  Costs: 0.3% of entry per round trip. Same-day stop+target counts as a stop (conservative).
"""
import json, os, pickle, sys
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
from app.services.swing_features import (FEATURES, build_features, TARGET_R, MAX_HOLD_DAYS)  # noqa: E402

DATA = os.path.join(HERE, "data", "history.pkl")
DATASET = os.path.join(HERE, "data", "swing_dataset.pkl")
MODEL_OUT = os.path.join(BACKEND, "app", "data", "swing_model.json")
COST = 0.003
FRESH_GAP = 10            # a breakout counts only if the stock had none in the prior 10 sessions
TRAIN_END, VAL_END = "2020-01-01", "2023-01-01"
FEATS = list(FEATURES.keys())


def simulate(df, i, stop):
    """Outcome of a trade signalled on bar i. Returns (win, R, days, exit_reason) or None."""
    if i + 1 >= len(df):
        return None
    entry = df["open"].iat[i + 1]
    if entry > df["close"].iat[i] * 1.02 or entry <= stop:
        return None
    risk = entry - stop
    target = entry + TARGET_R * risk
    end = min(len(df), i + 1 + MAX_HOLD_DAYS)
    if end - (i + 1) < MAX_HOLD_DAYS:
        return None  # not enough future data to finish the trade
    for k, j in enumerate(range(i + 1, end), start=1):
        o, hi, lo = df["open"].iat[j], df["high"].iat[j], df["low"].iat[j]
        if o < stop and k > 1:
            return 0, (o - entry) / risk - entry * COST / risk, k, "GAP_STOP"
        if lo <= stop:
            return 0, (stop - entry) / risk - entry * COST / risk, k, "STOP"
        if hi >= target:
            return 1, TARGET_R - entry * COST / risk, k, "TARGET"
    ex = df["close"].iat[end - 1]
    return 0, (ex - entry) / risk - entry * COST / risk, MAX_HOLD_DAYS, "TIME"


def build():
    blob = pickle.load(open(DATA, "rb"))
    prices, sectors = blob["prices"], blob["sector"]
    nifty = prices.pop("^NSEI")["close"]
    rows = []
    for k, (sym, df) in enumerate(prices.items()):
        f = build_features(df, nifty)
        cand_idx = np.flatnonzero(f["candidate"].values)
        last = -10**9
        for i in cand_idx:
            if i - last <= FRESH_GAP:
                last = i
                continue
            last = i
            res = simulate(df, i, f["stop"].iat[i])
            if res is None:
                continue
            rec = {"date": df.index[i], "symbol": sym, "sector": sectors.get(sym, "Others"),
                   "win": res[0], "R": res[1], "days": res[2], "exit": res[3]}
            rec.update({c: f[c].iat[i] for c in FEATS})
            rows.append(rec)
        if k % 100 == 0:
            print(f"{k}/{len(prices)} stocks, {len(rows)} breakouts", flush=True)
    d = pd.DataFrame(rows).dropna(subset=FEATS)
    d.to_pickle(DATASET)
    print("dataset:", len(d), "breakouts |", d.date.min().date(), "->", d.date.max().date(),
          "| base win rate", round(d.win.mean() * 100, 1), "% | avg R", round(d.R.mean(), 3))


def _prep(train):
    lo, hi = train[FEATS].quantile(0.01), train[FEATS].quantile(0.99)
    def tx(x):
        z = x[FEATS].clip(lo, hi, axis=1)
        return z
    clipped = tx(train)
    mu, sd = clipped.mean(), clipped.std().replace(0, 1)
    return lo, hi, mu, sd


def _z(x, lo, hi, mu, sd):
    return ((x[FEATS].clip(lo, hi, axis=1) - mu) / sd).values


def bucket_table(p, y, r, edges):
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (p >= a) & (p < b)
        if m.sum() == 0:
            continue
        rr = r[m]
        se = rr.std(ddof=1) / np.sqrt(m.sum()) if m.sum() > 1 else np.nan
        out.append({"p_from": round(float(a), 3), "p_to": round(float(b), 3), "n": int(m.sum()),
                    "pred_win": round(float(p[m].mean()), 3), "actual_win": round(float(y[m].mean()), 3),
                    "avg_R": round(float(rr.mean()), 3), "avg_R_ci95": [round(float(rr.mean() - 1.96 * se), 3),
                                                                         round(float(rr.mean() + 1.96 * se), 3)]})
    return out


def show(title, tbl):
    print(f"\n  {title}")
    print(f"  {'prob band':>13s} {'n':>6s} {'predicted':>9s} {'actual':>7s} {'avg R':>7s}  95% CI")
    for t in tbl:
        print(f"  {t['p_from']:.2f}-{min(t['p_to'],1):.2f}    {t['n']:6d} {t['pred_win']*100:8.1f}% {t['actual_win']*100:6.1f}% "
              f"{t['avg_R']:+7.3f}  [{t['avg_R_ci95'][0]:+.2f}..{t['avg_R_ci95'][1]:+.2f}]")


def train():
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    d = pd.read_pickle(DATASET)
    tr = d[d.date < TRAIN_END]
    va = d[(d.date >= TRAIN_END) & (d.date < VAL_END)]
    print(f"train {len(tr)} ({tr.date.min().date()}..{tr.date.max().date()}) win {(tr.R>0).mean()*100:.1f}% profitable, avgR {tr.R.mean():+.3f}")
    print(f"valid {len(va)} ({va.date.min().date()}..{va.date.max().date()}) win {(va.R>0).mean()*100:.1f}% profitable, avgR {va.R.mean():+.3f}")
    lo, hi, mu, sd = _prep(tr)
    Xtr, Xva = _z(tr, lo, hi, mu, sd), _z(va, lo, hi, mu, sd)
    # Strong L2 penalty keeps weights modest and stable (we want robust, not perfect-fit)
    # Target = the trade ENDS IN PROFIT (after costs). Chosen over "hits the 2R target"
    # because it ranks by payoff: on validation, P(target) favoured tight stops that also
    # stop out more, so its top band earned no more than its bottom band.
    ytr, yva = (tr.R > 0).astype(int).values, (va.R > 0).astype(int).values
    m = LogisticRegression(C=0.05, max_iter=2000)
    m.fit(Xtr, ytr)
    ptr, pva = m.predict_proba(Xtr)[:, 1], m.predict_proba(Xva)[:, 1]
    print(f"\nAUC (0.5 = coin flip): train {roc_auc_score(ytr, ptr):.3f} | validation {roc_auc_score(yva, pva):.3f}")

    print("\nLearned weights (per 1 std-dev; + raises the odds the trade ends in profit):")
    w = sorted(zip(FEATS, m.coef_[0]), key=lambda kv: -abs(kv[1]))
    for f, c in w:
        g, lab = FEATURES[f]
        print(f"  {c:+.3f}  [{g:10s}] {lab}")

    edges = list(np.quantile(ptr, [0, .2, .4, .6, .8, 1.0]))
    edges[0], edges[-1] = 0.0, 1.0001
    t_tr = bucket_table(ptr, ytr, tr.R.values, edges)
    t_va = bucket_table(pva, yva, va.R.values, edges)
    show("TRAIN 2014-2019 by predicted-probability quintile", t_tr)
    show("VALIDATION 2020-2022 (not used for learning)", t_va)

    model = {
        "version": "swing-checklist-v1",
        "trained_on": f"{tr.date.min().date()}..{tr.date.max().date()}",
        "validated_on": f"{va.date.min().date()}..{va.date.max().date()}",
        "trade_plan": {"entry": "next open (skip >2% gap up)", "target_R": TARGET_R, "max_hold_days": MAX_HOLD_DAYS,
                       "cost_pct": COST * 100},
        "features": FEATS,
        "clip_lo": lo.round(6).tolist(), "clip_hi": hi.round(6).tolist(),
        "mean": mu.round(6).tolist(), "std": sd.round(6).tolist(),
        "coef": [round(float(c), 6) for c in m.coef_[0]], "intercept": round(float(m.intercept_[0]), 6),
        "target": "trade ends in profit after costs (R > 0)",
        "auc_validation": round(float(roc_auc_score(yva, pva)), 4),
        "buckets_validation": t_va,
    }
    json.dump(model, open(MODEL_OUT, "w"), indent=1)
    print("\nwrote", MODEL_OUT)


def final_test():
    from sklearn.metrics import roc_auc_score
    d = pd.read_pickle(DATASET)
    te = d[d.date >= VAL_END]
    mdl = json.load(open(MODEL_OUT))
    lo, hi = pd.Series(mdl["clip_lo"], FEATS), pd.Series(mdl["clip_hi"], FEATS)
    mu, sd = pd.Series(mdl["mean"], FEATS), pd.Series(mdl["std"], FEATS)
    p = 1 / (1 + np.exp(-(_z(te, lo, hi, mu, sd) @ np.array(mdl["coef"]) + mdl["intercept"])))
    print(f"TEST {len(te)} breakouts ({te.date.min().date()}..{te.date.max().date()}) profitable {(te.R>0).mean()*100:.1f}% avgR {te.R.mean():+.3f}")
    yte = (te.R > 0).astype(int).values
    print(f"AUC test: {roc_auc_score(yte, p):.3f}")
    edges = [b["p_from"] for b in mdl["buckets_validation"]] + [1.0001]
    t_te = bucket_table(p, yte, te.R.values, edges)
    show("TEST 2023-2026 — same probability bands as validation", t_te)
    # Record (not fit) the unseen-period track record so the app shows the most recent evidence
    mdl["buckets_test"] = t_te
    mdl["tested_on"] = f"{te.date.min().date()}..{te.date.max().date()}"
    mdl["auc_test"] = round(float(roc_auc_score(yte, p)), 4)
    json.dump(mdl, open(MODEL_OUT, "w"), indent=1)
    te = te.assign(p=p)
    for y, g in te.groupby(te.date.dt.year):
        top = g[g.p >= edges[-2]]
        print(f"  {y}: all {len(g):4d} avgR {g.R.mean():+.3f} | top band {len(top):3d} avgR {top.R.mean() if len(top) else float('nan'):+.3f}")


if __name__ == "__main__":
    {"build": build, "train": train, "final-test": final_test}[sys.argv[1]]()
