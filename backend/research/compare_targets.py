"""Which learning target ranks trades best by PAYOFF? Judged on validation (2020-2022) only."""
import sys, os, numpy as np, pandas as pd
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from research.swing_model_research import DATASET, FEATS, TRAIN_END, VAL_END, _prep, _z
from sklearn.linear_model import LogisticRegression, Ridge
d = pd.read_pickle(DATASET)
tr, va = d[d.date < TRAIN_END], d[(d.date >= TRAIN_END) & (d.date < VAL_END)]
lo, hi, mu, sd = _prep(tr); Xtr, Xva = _z(tr, lo, hi, mu, sd), _z(va, lo, hi, mu, sd)
models = {
  "A  P(hit 2R target)":  LogisticRegression(C=0.05, max_iter=2000).fit(Xtr, tr.win).predict_proba(Xva)[:, 1],
  "B  P(trade ends in profit)": LogisticRegression(C=0.05, max_iter=2000).fit(Xtr, (tr.R > 0)).predict_proba(Xva)[:, 1],
  "C  expected R (ridge)": Ridge(alpha=50).fit(Xtr, tr.R.clip(-1.5, 2.5)).predict(Xva),
}
for name, s in models.items():
    q = pd.qcut(s, 5, labels=False)
    rows = [va.R.values[q == k] for k in range(5)]
    print(f"{name:30s} quintile avgR (low->high): " + "  ".join(f"{r.mean():+.3f}" for r in rows)
          + f"   | top-bottom {rows[4].mean()-rows[0].mean():+.3f}   top win(R>0) {(rows[4]>0).mean()*100:.0f}%")
# train-period check too (overfit sanity)
