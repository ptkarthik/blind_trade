"""
Forward test (paper tracking) of the swing checklist model.

1. record_from_scan(): after a swing scan, every CONFIRMED checklist breakout (scored on a
   finished daily candle, i.e. not provisional) is logged once per symbol + date, all bands.
   Logging every band lets us check live whether the top band keeps beating the rest.
2. update_all(): replays the backtested plan on daily bars for each pending/open entry:
   buy at the next session's open unless it gaps > 2% above the signal close or opens at/below
   the stop; then exit at the stop (or a gap below it), the 2R target, or the close of day 20.
   Same-day stop + target counts as the stop. 0.3% round-trip costs. Identical to
   research/swing_model_research.py:simulate, so live results compare like-for-like.
   Because it works from daily bars it catches up correctly after the app was off.
"""
import json
import logging
import math
import os
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import select

from app.db.session import AsyncSessionLocal
from app.models.forward_trade import ForwardTrade

logger = logging.getLogger(__name__)

COST = 0.003
TARGET_R = 2.0
MAX_HOLD_DAYS = 20
MAX_GAP_UP = 1.02


def _ist_now():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


def _model_meta():
    try:
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "swing_model.json")
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


class ForwardTester:
    async def record_from_scan(self, results: list, log=None) -> int:
        """Log confirmed checklist breakouts from a swing scan. Returns how many were new."""
        rows = [r for r in (results or []) if r.get("probability") is not None
                and r.get("signal_date") and not r.get("provisional")]
        if not rows:
            return 0
        added = 0
        async with AsyncSessionLocal() as db:
            for r in rows:
                exists = await db.execute(select(ForwardTrade.id).where(
                    ForwardTrade.symbol == r["symbol"], ForwardTrade.signal_date == r["signal_date"]))
                if exists.scalar_one_or_none():
                    continue
                db.add(ForwardTrade(
                    symbol=r["symbol"], sector=r.get("sector"), signal_date=r["signal_date"],
                    signal_close=float(r["price"]), stop=float(r["stop_loss"]),
                    probability=float(r["probability"]), band=int(r["probability_band"]),
                    n_bands=int(r["probability_bands"]), model_version=r.get("model_version"),
                    checklist={k: (None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v))
                               for k, v in (r.get("checklist") or {}).items()},
                ))
                added += 1
            await db.commit()
        if log:
            log(f" [FORWARD TEST] Logged {added} new confirmed breakout(s) ({len(rows)} confirmed in this scan)")
        return added

    async def _daily_bars(self, symbol: str) -> pd.DataFrame:
        df = pd.DataFrame()
        try:
            from app.services.kite_data import kite_data
            if kite_data.is_ready:
                df = await kite_data.fetch_ohlc(symbol, period="6mo", interval="1d")
        except Exception as e:
            logger.warning(f"forward test: Kite bars failed for {symbol}: {e}")
        if df is None or df.empty:
            from app.services.swing_engine import SwingEngine
            df, _ = await SwingEngine()._fetch_swing_ohlc_with_evasion(symbol, period="1y", interval="1d")
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.copy()
        df.columns = [c.lower() for c in df.columns]
        idx = pd.to_datetime(df.index)
        if idx.tz is not None:
            idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
        df.index = idx.normalize()
        df = df[~df.index.duplicated(keep="last")].sort_index()
        return df[["open", "high", "low", "close"]].astype(float)

    @staticmethod
    def _step(t: ForwardTrade, df: pd.DataFrame, now: datetime):
        """Advance one entry through the plan using the bars after its signal date."""
        today = pd.Timestamp(now.date())
        session_done = now.weekday() >= 5 or (now.hour, now.minute) >= (15, 30)
        bars = df[df.index > pd.Timestamp(t.signal_date)]
        if bars.empty:
            return
        def complete(ts):
            return ts < today or session_done

        if t.status == "PENDING":
            first = bars.iloc[0]
            o = float(first["open"])
            t.entry_date = bars.index[0].strftime("%Y-%m-%d")
            if o > t.signal_close * MAX_GAP_UP:
                t.status, t.skip_reason = "SKIPPED", f"Opened {o:.2f}, more than 2% above the signal close {t.signal_close:.2f}"
                t.entry_price = o
                return
            if o <= t.stop:
                t.status, t.skip_reason = "SKIPPED", f"Opened {o:.2f}, at or below the stop {t.stop:.2f}"
                t.entry_price = o
                return
            t.status, t.entry_price = "OPEN", o
            t.target = round(o + TARGET_R * (o - t.stop), 2)

        if t.status != "OPEN":
            return
        entry, stop, target = t.entry_price, t.stop, t.target
        risk = entry - stop
        cost_r = entry * COST / risk
        held = bars[bars.index >= pd.Timestamp(t.entry_date)]
        for k, (ts, b) in enumerate(held.iterrows(), start=1):
            o, hi, lo, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
            exit_px = reason = None
            if k > 1 and o < stop:
                exit_px, reason = o, "GAP_STOP"
            elif lo <= stop:
                exit_px, reason = stop, "STOP"
            elif hi >= target:
                exit_px, reason = target, "TARGET"
            elif k >= MAX_HOLD_DAYS and complete(ts):
                exit_px, reason = c, "TIME"
            t.days_held = k
            t.last_price = c
            if exit_px is not None:
                t.status, t.exit_price, t.exit_reason = "CLOSED", round(exit_px, 2), reason
                t.exit_date = ts.strftime("%Y-%m-%d")
                t.r_multiple = round((exit_px - entry) / risk - cost_r, 3)
                t.unrealized_r = None
                return
        if t.last_price is not None:
            t.unrealized_r = round((t.last_price - entry) / risk - cost_r, 3)

    async def update_all(self, log=None) -> dict:
        now = _ist_now()
        changed = {"entered": 0, "skipped": 0, "closed": 0, "open": 0, "errors": 0}
        async with AsyncSessionLocal() as db:
            res = await db.execute(select(ForwardTrade).where(ForwardTrade.status.in_(["PENDING", "OPEN"])))
            trades = res.scalars().all()
            for t in trades:
                before = t.status
                try:
                    df = await self._daily_bars(t.symbol)
                    if df.empty:
                        continue
                    self._step(t, df, now)
                except Exception as e:
                    changed["errors"] += 1
                    logger.warning(f"forward test update failed for {t.symbol}: {e}")
                    continue
                if before == "PENDING" and t.status in ("OPEN", "CLOSED"):
                    changed["entered"] += 1
                if t.status == "SKIPPED":
                    changed["skipped"] += 1
                if t.status == "CLOSED" and before != "CLOSED":
                    changed["closed"] += 1
                if t.status == "OPEN":
                    changed["open"] += 1
            await db.commit()
        msg = f" [FORWARD TEST] update: {changed}"
        (log or logger.info)(msg)
        return changed

    @staticmethod
    def _stats(rs: list) -> dict:
        n = len(rs)
        if n == 0:
            return {"n": 0}
        mean = sum(rs) / n
        sd = (sum((r - mean) ** 2 for r in rs) / (n - 1)) ** 0.5 if n > 1 else None
        se = sd / n ** 0.5 if sd else None
        wins = sum(1 for r in rs if r > 0)
        gl = -sum(r for r in rs if r <= 0)
        return {"n": n, "profitable_pct": round(100 * wins / n, 1), "avg_R": round(mean, 3),
                "total_R": round(sum(rs), 2),
                "ci95": [round(mean - 1.96 * se, 3), round(mean + 1.96 * se, 3)] if se else None,
                "profit_factor": round(sum(r for r in rs if r > 0) / gl, 2) if gl > 0 else None}

    async def scorecard(self) -> dict:
        async with AsyncSessionLocal() as db:
            res = await db.execute(select(ForwardTrade).order_by(ForwardTrade.signal_date.desc()))
            trades = res.scalars().all()
        mdl = _model_meta()
        tb = mdl.get("buckets_test") or []
        closed = [t for t in trades if t.status == "CLOSED"]
        top = [t.r_multiple for t in closed if t.band == t.n_bands]
        rest = [t.r_multiple for t in closed if t.band != t.n_bands]
        by_band = {}
        for t in closed:
            by_band.setdefault(t.band, []).append(t.r_multiple)
        bands = []
        for i in range(1, (len(tb) or 5) + 1):
            live = self._stats(by_band.get(i, []))
            exp = tb[i - 1] if i - 1 < len(tb) else {}
            bands.append({"band": i, "live": live,
                          "backtest": {"n": exp.get("n"), "avg_R": exp.get("avg_R"),
                                       "profitable_pct": round(100 * exp["actual_win"], 1) if exp.get("actual_win") is not None else None}})
        counts = {s: sum(1 for t in trades if t.status == s) for s in ("PENDING", "OPEN", "CLOSED", "SKIPPED")}
        first = min((t.signal_date for t in trades), default=None)
        return {
            "model_version": mdl.get("version"), "backtest_period": mdl.get("tested_on"),
            "tracking_since": first, "counts": counts,
            "top_band": self._stats(top), "lower_bands": self._stats(rest), "bands": bands,
            "note": ("Ranking check: the top band should keep beating the lower bands. "
                     "Telling a +0.04R edge apart from zero needs thousands of trades, so early "
                     "numbers mostly show whether live fills behave like the backtest."),
            "trades": [{c.name: getattr(t, c.name) for c in ForwardTrade.__table__.columns
                        if c.name not in ("checklist", "created_at", "updated_at")} for t in trades],
        }


forward_tester = ForwardTester()
