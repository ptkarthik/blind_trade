"""
Learn the weights of the intraday analyst checklist (opening-range breakouts and breakdowns).

  python research/intraday_model_research.py build       # every past event + its outcome
  python research/intraday_model_research.py train       # learn 2017-2021, judge 2022-2023
  python research/intraday_model_research.py final-test  # ONE look at 2024-2026

Trade plan simulated for every event (same as the live engine):
  signal = first 15-min close beyond the opening range (9:15-9:45), on the VWAP side of the trade,
  up to the 13:30 bar. Enter at the next bar's open (skip if it is already past the stop or more
  than 0.5 x 15-min ATR beyond the signal close). Stop at the opening-range midpoint, kept between
  0.5 and 1.5 x 15-min ATR. Target 2R. Otherwise square off at the close of the 15:00 bar.
  Stop and target touched in the same bar counts as the stop. Costs: 0.15% of price per round trip.
"""
import json, os, sys, warnings
from datetime import time as dtime

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
from app.services.intraday_features import (FEATURES, build_features, TARGET_R, EXIT_BAR,  # noqa: E402
                                            MAX_ENTRY_SLIP_ATR, simulate)

DATA = os.path.join(HERE, "data", "intraday")
DATASET = os.path.join(HERE, "data", "intraday_dataset.pkl")
MODEL_OUT = os.path.join(BACKEND, "app", "data", "intraday_model.json")
COST = 0.0015
TRAIN_END, VAL_END = "2022-01-01", "2024-01-01"
FEATS = list(FEATURES.keys()) + ["is_short"]
EXIT_T = dtime(*map(int, EXIT_BAR.split(":")))


def build():
    nifty = pd.read_pickle(os.path.join(DATA, "_NSEI.pkl")).astype(float)
    files = sorted(f for f in os.listdir(DATA) if f.endswith(".pkl") and not f.startswith("_"))
    rows = []
    for n_done, fn in enumerate(files):
        sym = fn[:-4]
        df = pd.read_pickle(os.path.join(DATA, fn)).astype(float)
        f = build_features(df, nifty)
        days = f.index.normalize()
        for side, sgn in (("L", 1), ("S", -1)):
            ev = np.flatnonzero(f[f"{side}_event"].fillna(False).values)
            for i in ev:
                d = days[i]
                lo_i = np.searchsorted(days.values, d.to_datetime64(), side="left")
                hi_i = np.searchsorted(days.values, d.to_datetime64(), side="right")
                sl = slice(lo_i, hi_i)
                k = i - lo_i
                # bars aligned to f (build_features trims to 9:15-15:15)
                bars = df.loc[f.index[sl]]
                res = simulate(bars["open"].values, bars["high"].values, bars["low"].values, bars["close"].values,
                               [t.time() for t in bars.index], k, sgn, f[f"{side}_stop"].iat[i],
                               f["close"].iat[i], f["atr15"].iat[i])
                if res is None:
                    continue
                rec = {"date": d, "time": f.index[i].strftime("%H:%M"), "symbol": sym, "side": side,
                       "R": res[0], "exit": res[1], "bars": res[2], "is_short": float(sgn == -1)}
                rec.update({k_: f[f"{side}_{k_}"].iat[i] for k_ in FEATURES})
                rows.append(rec)
        if n_done % 20 == 0:
            print(f"{n_done+1}/{len(files)} {sym}: {len(rows)} events", flush=True)
    d = pd.DataFrame(rows).replace([np.inf, -np.inf], np.nan).dropna(subset=list(FEATURES))
    d.to_pickle(DATASET)
    print("dataset:", len(d), "events |", d.date.min().date(), "->", d.date.max().date(),
          "| profitable", round((d.R > 0).mean() * 100, 1), "% | avg R", round(d.R.mean(), 3))
    print(d.groupby("side").R.agg(["count", "mean"]))


def _prep(train):
    lo, hi = train[FEATS].quantile(0.01), train[FEATS].quantile(0.99)
    clipped = train[FEATS].clip(lo, hi, axis=1)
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
        out.append({"p_from": round(float(a), 4), "p_to": round(float(b), 4), "n": int(m.sum()),
                    "pred_win": round(float(p[m].mean()), 3), "actual_win": round(float(y[m].mean()), 3),
                    "avg_R": round(float(rr.mean()), 3),
                    "avg_R_ci95": [round(float(rr.mean() - 1.96 * se), 3), round(float(rr.mean() + 1.96 * se), 3)]})
    return out


def show(title, tbl):
    print(f"\n  {title}")
    print(f"  {'prob band':>15s} {'n':>7s} {'predicted':>9s} {'actual':>7s} {'avg R':>7s}  95% CI")
    for t in tbl:
        print(f"  {t['p_from']:.3f}-{min(t['p_to'],1):.3f}   {t['n']:7d} {t['pred_win']*100:8.1f}% {t['actual_win']*100:6.1f}% "
              f"{t['avg_R']:+7.3f}  [{t['avg_R_ci95'][0]:+.3f}..{t['avg_R_ci95'][1]:+.3f}]")


def describe(d, label):
    print(f"{label}: {len(d)} events ({d.date.min().date()}..{d.date.max().date()}) "
          f"profitable {(d.R>0).mean()*100:.1f}% avgR {d.R.mean():+.3f} | long {d[d.side=='L'].R.mean():+.3f} "
          f"short {d[d.side=='S'].R.mean():+.3f}")


def train():
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    d = pd.read_pickle(DATASET)
    tr = d[d.date < TRAIN_END]
    va = d[(d.date >= TRAIN_END) & (d.date < VAL_END)]
    describe(tr, "train"); describe(va, "valid")
    lo, hi, mu, sd = _prep(tr)
    Xtr, Xva = _z(tr, lo, hi, mu, sd), _z(va, lo, hi, mu, sd)
    ytr, yva = (tr.R > 0).astype(int).values, (va.R > 0).astype(int).values
    m = LogisticRegression(C=0.05, max_iter=3000)
    m.fit(Xtr, ytr)
    ptr, pva = m.predict_proba(Xtr)[:, 1], m.predict_proba(Xva)[:, 1]
    print(f"\nAUC (0.5 = coin flip): train {roc_auc_score(ytr, ptr):.3f} | validation {roc_auc_score(yva, pva):.3f}")
    print("\nLearned weights (per 1 std-dev; + raises the odds the trade ends in profit):")
    for f_, c_ in sorted(zip(FEATS, m.coef_[0]), key=lambda kv: -abs(kv[1])):
        g, lab = FEATURES.get(f_, ("SIDE", "Short trade (1) vs long (0)"))
        print(f"  {c_:+.3f}  [{g:9s}] {lab}")
    edges = list(np.quantile(ptr, [0, .2, .4, .6, .8, 1.0]))
    edges[0], edges[-1] = 0.0, 1.0001
    t_tr = bucket_table(ptr, ytr, tr.R.values, edges)
    t_va = bucket_table(pva, yva, va.R.values, edges)
    show("TRAIN 2017-2021 by predicted-probability quintile", t_tr)
    show("VALIDATION 2022-2023 (not used for learning)", t_va)
    for side in ("L", "S"):
        mm = (va.side == side).values
        show(f"VALIDATION {side} only", bucket_table(pva[mm], yva[mm], va.R.values[mm], edges))
    model = {
        "version": "intraday-checklist-v1",
        "setup": "opening-range breakout (long) / breakdown (short), 15-minute bars",
        "trained_on": f"{tr.date.min().date()}..{tr.date.max().date()}",
        "validated_on": f"{va.date.min().date()}..{va.date.max().date()}",
        "trade_plan": {"entry": "next 15-min bar open", "stop": "opening-range midpoint, 0.5-1.5 x ATR15",
                       "target_R": TARGET_R, "exit": f"close of the {EXIT_BAR} bar", "cost_pct": COST * 100},
        "features": FEATS,
        "clip_lo": lo.round(6).tolist(), "clip_hi": hi.round(6).tolist(),
        "mean": mu.round(6).tolist(), "std": sd.round(6).tolist(),
        "coef": [round(float(c_), 6) for c_ in m.coef_[0]], "intercept": round(float(m.intercept_[0]), 6),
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
    describe(te, "TEST")
    yte = (te.R > 0).astype(int).values
    print(f"AUC test: {roc_auc_score(yte, p):.3f}")
    edges = [b["p_from"] for b in mdl["buckets_validation"]] + [1.0001]
    t_te = bucket_table(p, yte, te.R.values, edges)
    show("TEST 2024-2026 — same probability bands as validation", t_te)
    for side in ("L", "S"):
        mm = (te.side == side).values
        show(f"TEST {side} only", bucket_table(p[mm], yte[mm], te.R.values[mm], edges))
    te = te.assign(p=p)
    th = mdl.get("signal_threshold", edges[-2])
    sig = te[te.p >= th]
    se = sig.R.std() / np.sqrt(max(len(sig), 1))
    print(f"\n  SIGNALS (p >= {th}): n={len(sig)} profitable {(sig.R>0).mean()*100:.1f}% avgR {sig.R.mean():+.3f} "
          f"[{sig.R.mean()-1.96*se:+.3f}..{sig.R.mean()+1.96*se:+.3f}] | long {sig[sig.side=='L'].R.mean():+.3f} "
          f"(n={int((sig.side=='L').sum())}) short {sig[sig.side=='S'].R.mean():+.3f} (n={int((sig.side=='S').sum())})")
    for cost in (0.0010, 0.0007):
        r = sig.R + (COST - cost) * 100 / sig.risk_pct
        print(f"    at {cost*100:.2f}% costs: avgR {r.mean():+.3f}")
    for y, g in te.groupby(te.date.dt.year):
        top = g[g.p >= edges[-2]]
        s2 = g[g.p >= th]
        print(f"  {y}: all {len(g):6d} avgR {g.R.mean():+.3f} | top band {len(top):5d} avgR "
              f"{top.R.mean() if len(top) else float('nan'):+.3f} | signals {len(s2):4d} avgR "
              f"{s2.R.mean() if len(s2) else float('nan'):+.3f}")
    mdl["signals_test"] = {"n": int(len(sig)), "avg_R": round(float(sig.R.mean()), 3),
                           "profitable_pct": round(float((sig.R > 0).mean() * 100), 1),
                           "ci95": [round(float(sig.R.mean() - 1.96 * se), 3), round(float(sig.R.mean() + 1.96 * se), 3)]}
    mdl["buckets_test"] = t_te
    mdl["tested_on"] = f"{te.date.min().date()}..{te.date.max().date()}"
    mdl["auc_test"] = round(float(roc_auc_score(yte, p)), 4)
    json.dump(mdl, open(MODEL_OUT, "w"), indent=1)


if __name__ == "__main__":
    {"build": build, "train": train, "final-test": final_test}[sys.argv[1]]()
