"""
Learn the weights of the long-term analyst checklist.

  python research/longterm_model_research.py build       # month-end samples + 6-month outcomes
  python research/longterm_model_research.py train       # learn 2014-2019, judge 2020-2022
  python research/longterm_model_research.py final-test  # ONE look at 2023-2026

Plan for every sample: scored at a month-end close, buy at the next day's open, sell at the
close 126 trading days (~6 months) later. Outcome = stock return minus Nifty's return over
the same days, minus 0.25% costs. "Win" = it beat Nifty.
Periods are separated so that no 6-month outcome runs into the next period
(train signals to 2019-06, validation 2020-01..2022-06, test from 2023-01).

Known bias: the universe is TODAY's Nifty 500 list (no delisted stocks), which flatters
absolute returns of every group. Comparisons between groups are less affected.
"""
import json, os, pickle, sys, warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
from app.services.longterm_features import FEATURES, build_features, HOLD_DAYS, COST  # noqa: E402

DATA = os.path.join(HERE, "data", "history.pkl")
DATASET = os.path.join(HERE, "data", "longterm_dataset.pkl")
MODEL_OUT = os.path.join(BACKEND, "app", "data", "longterm_model.json")
FEATS = list(FEATURES.keys())
TRAIN = ("2014-01-01", "2019-06-30")
VALID = ("2020-01-01", "2022-06-30")
TEST_FROM = "2023-01-01"


def build():
    blob = pickle.load(open(DATA, "rb"))
    prices, sectors = blob["prices"], blob["sector"]
    nifty = prices.pop("^NSEI")
    nc = nifty["close"]
    idx = nc.index
    month_ends = pd.Series(idx, index=idx).groupby([idx.year, idx.month]).last()
    month_ends = pd.DatetimeIndex(month_ends.values)
    month_ends = month_ends[month_ends >= "2014-01-01"]
    rows = []
    for k, (sym, df) in enumerate(prices.items()):
        df = df[df.index >= "2010-01-01"]
        if len(df) < 300:
            continue
        dates = df.index.intersection(month_ends)
        f = build_features(df, nc, dates=dates)
        f = f[f.eligible]
        pos = {d: i for i, d in enumerate(df.index)}
        for d, r in f.iterrows():
            i = pos[d]
            rec = {"date": d, "symbol": sym, "sector": sectors.get(sym, "Others")}
            rec.update({c: r[c] for c in FEATS})
            if i + 1 + HOLD_DAYS - 1 < len(df):
                e_day, x_day = df.index[i + 1], df.index[i + HOLD_DAYS]
                entry, exitp = df["open"].iat[i + 1], df["close"].iat[i + HOLD_DAYS]
                if e_day in nifty.index and x_day in nifty.index and entry > 0:
                    n_ret = nifty["close"].at[x_day] / nifty["open"].at[e_day] - 1
                    s_ret = exitp / entry - 1
                    rec.update({"ret": s_ret, "nifty_ret": n_ret, "excess": s_ret - n_ret - COST})
            rows.append(rec)
        if k % 50 == 0:
            print(f"{k}/{len(prices)} {sym}: {len(rows)} samples", flush=True)
    d = pd.DataFrame(rows).replace([np.inf, -np.inf], np.nan)
    d.to_pickle(DATASET)
    lab = d.dropna(subset=FEATS + ["excess"])
    print("samples:", len(d), "| labelled with all features:", len(lab), "|", lab.date.min().date(), "->",
          lab.date.max().date(), "| beat Nifty", round((lab.excess > 0).mean() * 100, 1), "%")


def _split(d):
    lab = d.dropna(subset=FEATS + ["excess"])
    tr = lab[(lab.date >= TRAIN[0]) & (lab.date <= TRAIN[1])]
    va = lab[(lab.date >= VALID[0]) & (lab.date <= VALID[1])]
    te = lab[lab.date >= TEST_FROM]
    return tr, va, te


def _prep(train):
    lo, hi = train[FEATS].quantile(0.01), train[FEATS].quantile(0.99)
    cl = train[FEATS].clip(lo, hi, axis=1)
    return lo, hi, cl.mean(), cl.std().replace(0, 1)


def _z(x, lo, hi, mu, sd):
    return ((x[FEATS].clip(lo, hi, axis=1) - mu) / sd).values


def portfolio_report(g, score_col, label):
    """Each month: own the top fifth by score. Compare with all eligible stocks that month."""
    per = []
    for d, m in g.groupby("date"):
        if len(m) < 25:
            continue
        q = m[score_col].rank(pct=True)
        per.append({"date": d, "top": m.excess[q > 0.8].mean(), "bottom": m.excess[q <= 0.2].mean(),
                    "all": m.excess.mean(), "top_win": (m.excess[q > 0.8] > 0).mean()})
    p = pd.DataFrame(per)
    if p.empty:
        print(f"  {label}: no months"); return {}
    spread = p.top - p.bottom
    # non-overlapping months only (every 6th) for an honest confidence range
    no = p.iloc[::6]
    se = (no.top - no["all"]).std(ddof=1) / np.sqrt(len(no)) if len(no) > 1 else np.nan
    res = {"months": len(p), "top_excess": round(float(p.top.mean()) * 100, 2),
           "all_excess": round(float(p["all"].mean()) * 100, 2),
           "bottom_excess": round(float(p.bottom.mean()) * 100, 2),
           "top_minus_all": round(float((p.top - p["all"]).mean()) * 100, 2),
           "top_minus_all_ci95": [round(float((no.top - no["all"]).mean() - 1.96 * se) * 100, 2),
                                  round(float((no.top - no["all"]).mean() + 1.96 * se) * 100, 2)],
           "top_beats_nifty_pct": round(float(p.top_win.mean()) * 100, 1),
           "months_top_beat_all_pct": round(float((p.top > p["all"]).mean()) * 100, 1)}
    print(f"  {label:30s} top {res['top_excess']:+6.2f}% | all {res['all_excess']:+6.2f}% | bottom "
          f"{res['bottom_excess']:+6.2f}% | top-all {res['top_minus_all']:+5.2f}pp "
          f"[{res['top_minus_all_ci95'][0]:+.2f}..{res['top_minus_all_ci95'][1]:+.2f}] | top won "
          f"{res['months_top_beat_all_pct']:.0f}% of months | {len(p)} months  (6-month excess vs Nifty)")
    return res


def bucket_table(p, y, r, edges):
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (p >= a) & (p < b)
        if m.sum() == 0:
            continue
        out.append({"p_from": round(float(a), 4), "p_to": round(float(b), 4), "n": int(m.sum()),
                    "pred_win": round(float(p[m].mean()), 3), "actual_win": round(float(y[m].mean()), 3),
                    "avg_excess_pct": round(float(r[m].mean()) * 100, 2)})
    return out


def show(title, tbl):
    print(f"\n  {title}")
    for t in tbl:
        print(f"  {t['p_from']:.3f}-{min(t['p_to'],1):.3f}  n={t['n']:6d}  predicted {t['pred_win']*100:5.1f}%  "
              f"actual {t['actual_win']*100:5.1f}%  avg 6m excess {t['avg_excess_pct']:+6.2f}%")


def train():
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    d = pd.read_pickle(DATASET)
    tr, va, _ = _split(d)
    print(f"train {len(tr)} ({tr.date.min().date()}..{tr.date.max().date()}) beat Nifty {(tr.excess>0).mean()*100:.1f}%")
    print(f"valid {len(va)} ({va.date.min().date()}..{va.date.max().date()}) beat Nifty {(va.excess>0).mean()*100:.1f}%")
    lo, hi, mu, sd = _prep(tr)
    ytr, yva = (tr.excess > 0).astype(int).values, (va.excess > 0).astype(int).values
    m = LogisticRegression(C=0.05, max_iter=3000).fit(_z(tr, lo, hi, mu, sd), ytr)
    ptr = m.predict_proba(_z(tr, lo, hi, mu, sd))[:, 1]
    pva = m.predict_proba(_z(va, lo, hi, mu, sd))[:, 1]
    print(f"\nAUC: train {roc_auc_score(ytr, ptr):.3f} | validation {roc_auc_score(yva, pva):.3f}")
    print("\nLearned weights (per 1 std-dev; + raises the odds of beating Nifty):")
    for f_, c_ in sorted(zip(FEATS, m.coef_[0]), key=lambda kv: -abs(kv[1])):
        print(f"  {c_:+.3f}  [{FEATURES[f_][0]:10s}] {FEATURES[f_][1]}")
    tr, va = tr.assign(p=ptr), va.assign(p=pva)
    print("\nOwn the top fifth each month (higher is better):")
    portfolio_report(tr, "p", "TRAIN checklist model")
    r_va = portfolio_report(va, "p", "VALID checklist model")
    portfolio_report(va, "mom_12_1", "VALID yardstick: 12-1 momentum")
    portfolio_report(va.assign(lowvol=-va.vol_1y), "lowvol", "VALID yardstick: low volatility")
    edges = list(np.quantile(ptr, [0, .2, .4, .6, .8, 1.0]))
    edges[0], edges[-1] = 0.0, 1.0001
    t_va = bucket_table(pva, yva, va.excess.values, edges)
    show("VALIDATION by probability band", t_va)
    model = {
        "version": "longterm-checklist-v1",
        "question": "Will the stock beat Nifty over the next 6 months (after 0.25% costs)?",
        "trained_on": f"{tr.date.min().date()}..{tr.date.max().date()}",
        "validated_on": f"{va.date.min().date()}..{va.date.max().date()}",
        "plan": {"entry": "next day's open", "hold_days": HOLD_DAYS, "cost_pct": COST * 100,
                 "review": "monthly; own the top fifth by probability"},
        "features": FEATS, "clip_lo": lo.round(6).tolist(), "clip_hi": hi.round(6).tolist(),
        "mean": mu.round(6).tolist(), "std": sd.round(6).tolist(),
        "coef": [round(float(c_), 6) for c_ in m.coef_[0]], "intercept": round(float(m.intercept_[0]), 6),
        "auc_validation": round(float(roc_auc_score(yva, pva)), 4),
        "buckets_validation": t_va, "portfolio_validation": r_va,
    }
    json.dump(model, open(MODEL_OUT, "w"), indent=1)
    print("\nwrote", MODEL_OUT)


def final_test():
    from sklearn.metrics import roc_auc_score
    d = pd.read_pickle(DATASET)
    _, _, te = _split(d)
    mdl = json.load(open(MODEL_OUT))
    lo, hi = pd.Series(mdl["clip_lo"], FEATS), pd.Series(mdl["clip_hi"], FEATS)
    mu, sd = pd.Series(mdl["mean"], FEATS), pd.Series(mdl["std"], FEATS)
    p = 1 / (1 + np.exp(-(_z(te, lo, hi, mu, sd) @ np.array(mdl["coef"]) + mdl["intercept"])))
    y = (te.excess > 0).astype(int).values
    print(f"TEST {len(te)} samples ({te.date.min().date()}..{te.date.max().date()}) beat Nifty {y.mean()*100:.1f}% | AUC {roc_auc_score(y, p):.3f}")
    te = te.assign(p=p)
    print("\nOwn the top fifth each month:")
    r_te = portfolio_report(te, "p", "TEST checklist model")
    portfolio_report(te, "mom_12_1", "TEST yardstick: 12-1 momentum")
    for yr, g in te.groupby(te.date.dt.year):
        portfolio_report(g, "p", f"  signals in {yr}")
    edges = [b["p_from"] for b in mdl["buckets_validation"]] + [1.0001]
    t_te = bucket_table(p, y, te.excess.values, edges)
    show("TEST by probability band (bands fixed on validation)", t_te)
    mdl.update({"buckets_test": t_te, "portfolio_test": r_te, "auc_test": round(float(roc_auc_score(y, p)), 4),
                "tested_on": f"{te.date.min().date()}..{te.date.max().date()}"})
    json.dump(mdl, open(MODEL_OUT, "w"), indent=1)


if __name__ == "__main__":
    {"build": build, "train": train, "final-test": final_test}[sys.argv[1]]()
