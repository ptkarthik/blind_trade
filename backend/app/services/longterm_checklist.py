"""
Live long-term analyst checklist (price-based; see app/services/longterm_features.py) and its
monthly forward test. The research (research/longterm_model_research.py) found:
validation 2020-22 the top band beat same-month peers; test 2023-26 it did not. So the app
shows it as a screen with that verdict, and the forward test keeps score from here on.
"""
import asyncio
import json
import logging
import os
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.longterm_forward_trade import LongTermForwardTrade
from app.services.longterm_features import FEATURES, build_features, checklist_reasons, HOLD_DAYS, COST

logger = logging.getLogger(__name__)


def _ist_now():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _clean(df):
    if df is None or len(df) == 0:
        return pd.DataFrame()
    df = df.copy()
    df.columns = [c.lower() for c in df.columns]
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    df.index = idx.normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df[["open", "high", "low", "close", "volume"]].astype(float)


class LongTermChecklist:
    def __init__(self):
        self.model = None
        self._nifty = None
        self._nifty_day = None
        self._lock = asyncio.Lock()

    def load_model(self):
        if self.model is None:
            path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "longterm_model.json")
            with open(path, encoding="utf-8") as fh:
                self.model = json.load(fh)
        return self.model

    async def daily(self, sym):
        from app.services.kite_data import kite_data
        df = pd.DataFrame()
        if kite_data.is_ready:
            df = await kite_data.fetch_ohlc(sym, period="5y", interval="1d")
            await asyncio.sleep(0.35)
        if df is None or df.empty:
            from app.services.market_data import market_service
            df = await market_service.get_ohlc(sym, period="5y", interval="1d")
        return _clean(df)

    async def nifty(self):
        today = _ist_now().date()
        if self._nifty is None or self._nifty_day != today:
            from app.services.kite_data import kite_data
            df = pd.DataFrame()
            if kite_data.is_ready:
                df = await kite_data.get_index_ohlc("NIFTY 50", period="5y", interval="1d")
            if df is None or df.empty:
                from app.services.market_data import market_service
                df = await market_service.get_ohlc("^NSEI", period="5y", interval="1d")
            self._nifty, self._nifty_day = _clean(df), today
        return self._nifty

    def score(self, df: pd.DataFrame, nifty: pd.DataFrame, as_of=None):
        """Score one stock as of `as_of` (default: its last bar). None if not enough history."""
        m = self.load_model()
        if df.empty or nifty.empty:
            return None
        if as_of is not None:
            df = df[df.index <= as_of]
        if len(df) < 800:
            return None
        d = df.index[-1]
        f = build_features(df, nifty["close"], dates=[d])
        if f.empty:
            return None
        row = f.iloc[-1]
        feats = m["features"]
        x = row[feats].astype(float)
        if x.isna().any():
            return None
        z = (np.clip(x.values, m["clip_lo"], m["clip_hi"]) - np.array(m["mean"])) / np.array(m["std"])
        contrib = np.array(m["coef"]) * z
        p = float(1 / (1 + np.exp(-(contrib.sum() + m["intercept"]))))
        bands = m["buckets_validation"]
        band = max(i + 1 for i, b in enumerate(bands) if p >= b["p_from"])
        record = (m.get("buckets_test") or bands)[band - 1]
        return {"probability": p, "band": band, "n_bands": len(bands), "top": band == len(bands),
                "eligible": bool(row["eligible"]), "score_date": d.strftime("%Y-%m-%d"),
                "values": {k: round(float(v), 4) for k, v in x.items()},
                "band_record": record,
                "reasons": checklist_reasons(x, {k: float(c) * 10 for k, c in zip(feats, contrib)})}

    # ---------- monthly forward test ----------
    async def monthly_cycle(self, log=None):
        """Run daily after the close: on a new month, log the cohort; always advance open entries."""
        from app.services.kite_data import kite_data
        if not kite_data.is_ready:
            return
        async with self._lock:
            nifty = await self.nifty()
            if nifty.empty:
                return
            now = _ist_now()
            today = pd.Timestamp(now.date())
            # month-ends: last Nifty session of each finished month
            idx = nifty.index[nifty.index < today.replace(day=1)]
            if len(idx):
                last_me = idx[-1]
                cohort = last_me.strftime("%Y-%m")
                async with AsyncSessionLocal() as db:
                    have = (await db.execute(select(LongTermForwardTrade.id).where(
                        LongTermForwardTrade.cohort == cohort).limit(1))).scalar_one_or_none()
                if not have and (today - last_me).days <= 10:
                    await self._record_cohort(cohort, last_me, nifty, log)
            await self._update(nifty, log)

    async def _record_cohort(self, cohort, month_end, nifty, log):
        m = self.load_model()
        rows = []
        for sym in m["universe"]:
            try:
                df = await self.daily(sym)
                r = self.score(df, nifty, as_of=month_end)
                if r and r["eligible"] and r["score_date"] == month_end.strftime("%Y-%m-%d"):
                    rows.append((sym, r))
            except Exception as e:
                logger.warning(f"long-term checklist failed for {sym}: {e}")
        async with AsyncSessionLocal() as db:
            for sym, r in rows:
                db.add(LongTermForwardTrade(
                    symbol=sym, cohort=cohort, score_date=r["score_date"], probability=round(r["probability"], 4),
                    band=r["band"], n_bands=r["n_bands"], model_version=m.get("version"), checklist=r["values"]))
            await db.commit()
        (log or logger.info)(f" [LONG-TERM FORWARD TEST] cohort {cohort}: logged {len(rows)} stocks "
                             f"({sum(1 for _, r in rows if r['top'])} in the top band)")

    async def _update(self, nifty, log=None):
        now = _ist_now()
        session_done = now.weekday() >= 5 or (now.hour, now.minute) >= (15, 30)
        async with AsyncSessionLocal() as db:
            trades = (await db.execute(select(LongTermForwardTrade).where(
                LongTermForwardTrade.status.in_(["PENDING", "OPEN"])))).scalars().all()
            cache = {}
            for t in trades:
                try:
                    df = cache.get(t.symbol)
                    if df is None:
                        df = cache[t.symbol] = await self.daily(t.symbol)
                    after = df[df.index > pd.Timestamp(t.score_date)]
                    if not session_done:
                        after = after[after.index < pd.Timestamp(now.date())]
                    if after.empty:
                        continue
                    e_day = after.index[0]
                    if t.status == "PENDING":
                        if e_day not in nifty.index:
                            continue
                        t.status, t.entry_date = "OPEN", e_day.strftime("%Y-%m-%d")
                        t.entry_price, t.nifty_entry = float(after["open"].iat[0]), float(nifty["open"].at[e_day])
                    held = after.iloc[:HOLD_DAYS]
                    x_day = held.index[-1]
                    if x_day not in nifty.index:
                        continue
                    t.days_held = len(held)
                    s_ret = held["close"].iat[-1] / t.entry_price - 1
                    n_ret = nifty["close"].at[x_day] / t.nifty_entry - 1
                    t.stock_ret_pct, t.nifty_ret_pct = round(s_ret * 100, 2), round(n_ret * 100, 2)
                    t.excess_pct = round((s_ret - n_ret - COST) * 100, 2)
                    t.exit_price, t.nifty_exit = float(held["close"].iat[-1]), float(nifty["close"].at[x_day])
                    if len(held) >= HOLD_DAYS:
                        t.status, t.exit_date = "CLOSED", x_day.strftime("%Y-%m-%d")
                except Exception as e:
                    logger.warning(f"long-term forward update failed for {t.symbol}: {e}")
            await db.commit()

    async def scorecard(self):
        m = self.load_model()
        async with AsyncSessionLocal() as db:
            trades = (await db.execute(select(LongTermForwardTrade).order_by(
                LongTermForwardTrade.cohort.desc(), LongTermForwardTrade.probability.desc()))).scalars().all()
        cohorts = []
        for c in sorted({t.cohort for t in trades}, reverse=True):
            g = [t for t in trades if t.cohort == c]
            top = [t.excess_pct for t in g if t.band == t.n_bands and t.excess_pct is not None]
            rest = [t.excess_pct for t in g if t.band != t.n_bands and t.excess_pct is not None]
            closed = all(t.status == "CLOSED" for t in g)
            cohorts.append({
                "cohort": c, "stocks": len(g), "top_band": sum(1 for t in g if t.band == t.n_bands),
                "status": "CLOSED" if closed else ("OPEN" if any(t.status == "OPEN" for t in g) else "PENDING"),
                "days_held": max((t.days_held or 0) for t in g),
                "top_avg_excess": round(float(np.mean(top)), 2) if top else None,
                "rest_avg_excess": round(float(np.mean(rest)), 2) if rest else None,
            })
        finished = [c for c in cohorts if c["status"] == "CLOSED" and c["top_avg_excess"] is not None]
        latest = cohorts[0]["cohort"] if cohorts else None
        top_now = [{"symbol": t.symbol, "probability": t.probability, "band": t.band, "status": t.status,
                    "entry_price": t.entry_price, "excess_pct": t.excess_pct, "days_held": t.days_held}
                   for t in trades if t.cohort == latest and t.band == t.n_bands]
        return {
            "model_version": m.get("version"), "verdict": m.get("verdict"),
            "validation": m.get("portfolio_validation"), "test": m.get("portfolio_test"),
            "cohorts": cohorts, "latest_cohort": latest, "latest_top_band": top_now,
            "finished_cohorts": len(finished),
            "top_beat_rest_pct": round(100 * sum(1 for c in finished if c["top_avg_excess"] > (c["rest_avg_excess"] or 0))
                                       / len(finished), 1) if finished else None,
            "note": ("Each month's top band is compared with the other stocks scored the same month. "
                     "Six-month outcomes mean the first verdict arrives about seven months after tracking starts."),
        }


longterm_checklist = LongTermChecklist()
