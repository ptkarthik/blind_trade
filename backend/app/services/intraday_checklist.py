"""
Live intraday analyst checklist (opening-range breakouts / breakdowns) + its forward test.

Every 15 minutes from 10:01 to 13:46 IST (just after each 15-minute bar closes) scan() pulls
15-minute bars from Kite for the research universe (app/data/intraday_model.json), builds the
same features as research/intraday_model_research.py, and scores today's events. Every event
(all probabilities, both sides) is logged to intraday_forward_trades and followed with the
exact backtested plan by update() — shared code: intraday_features.simulate.

Signals (probability >= the threshold fixed on validation) are what the UI shows as
actionable. The test said: ranks well, small edge concentrated in 2024, flat 2025-26.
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
from app.models.intraday_forward_trade import IntradayForwardTrade
from app.services.intraday_features import (FEATURES, build_features, simulate, side_row,
                                            checklist_reasons, COST, TARGET_R)

logger = logging.getLogger(__name__)
NIFTY = "^NSEI"


def _ist_now():
    return datetime.utcnow() + timedelta(hours=5, minutes=30)


class IntradayChecklist:
    def __init__(self):
        self.model = None
        self._hist = {}          # symbol -> 15m bars before today
        self._hist_day = None
        self._lock = asyncio.Lock()
        self.last_scan = None    # {"time": ..., "events": [...]}
        self._latest = {}        # symbol -> bars seen by the latest scan (reused by update)

    def load_model(self):
        if self.model is None:
            path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "intraday_model.json")
            with open(path, encoding="utf-8") as fh:
                self.model = json.load(fh)
        return self.model

    # ---------- data ----------
    @staticmethod
    def _clean(df):
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.copy()
        idx = pd.to_datetime(df.index)
        if idx.tz is not None:
            idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
        df.index = idx
        df = df[~df.index.duplicated(keep="last")].sort_index()
        return df[["open", "high", "low", "close", "volume"]].astype(float)

    async def _fetch(self, sym, period):
        from app.services.kite_data import kite_data
        if sym == NIFTY:
            df = await kite_data.get_index_ohlc("NIFTY 50", period=period, interval="15m")
        else:
            df = await kite_data.fetch_ohlc(sym, period=period, interval="15m")
        await asyncio.sleep(0.35)  # Kite historical API: ~3 requests a second
        return self._clean(df)

    async def _bars(self, sym, now):
        """History (cached once a day) + today's finished bars."""
        today = pd.Timestamp(now.date())
        if self._hist_day != today:
            self._hist, self._hist_day = {}, today
        if sym not in self._hist:
            h = await self._fetch(sym, "6mo")
            self._hist[sym] = h[h.index < today] if not h.empty else h
        t = await self._fetch(sym, "2d")
        t = t[t.index >= today] if not t.empty else t
        df = pd.concat([self._hist[sym], t]) if not t.empty else self._hist[sym]
        df = df[~df.index.duplicated(keep="last")].sort_index()
        # keep only finished bars (index = bar START time)
        return df[df.index <= pd.Timestamp(now) - timedelta(minutes=15)]

    # ---------- scoring ----------
    def _score(self, values: pd.Series):
        m = self.load_model()
        feats = m["features"]
        x = np.array([values[f] for f in feats], dtype=float)
        lo, hi = np.array(m["clip_lo"]), np.array(m["clip_hi"])
        z = (np.clip(x, lo, hi) - np.array(m["mean"])) / np.array(m["std"])
        contrib = np.array(m["coef"]) * z
        p = float(1 / (1 + np.exp(-(contrib.sum() + m["intercept"]))))
        bands = m.get("buckets_validation", [])
        band = 1
        for i, b in enumerate(bands):
            if p >= b["p_from"]:
                band = i + 1
        return p, band, len(bands), dict(zip(feats, contrib))

    async def scan(self, log=None):
        """Score today's opening-range events for the universe and log them. Returns events."""
        from app.services.kite_data import kite_data
        if not kite_data.is_ready:
            (log or logger.info)(" [INTRADAY CHECKLIST] Kite not connected — scan skipped")
            return []
        async with self._lock:
            m = self.load_model()
            now = _ist_now()
            today = pd.Timestamp(now.date())
            nifty = await self._bars(NIFTY, now)
            if nifty.empty or nifty.index.max() < today:
                (log or logger.info)(" [INTRADAY CHECKLIST] no Nifty bars for today yet")
                return []
            events = []
            for sym in m["universe"]:
                try:
                    df = await self._bars(sym, now)
                    self._latest[sym] = df
                    if df.empty or df.index.max() < today:
                        continue
                    f = build_features(df, nifty)
                    tf = f[f.index >= today]
                    for side, sgn in (("L", 1), ("S", -1)):
                        ev = tf[tf[f"{side}_event"].fillna(False)]
                        if ev.empty:
                            continue
                        ts = ev.index[0]
                        row = ev.iloc[0]
                        vals = side_row(row, side)
                        vals["is_short"] = float(side == "S")
                        if vals.isna().any():
                            continue
                        p, band, nb, contrib = self._score(vals)
                        latest = ts == tf.index[-1]
                        events.append({
                            "symbol": sym, "side": "LONG" if side == "L" else "SHORT",
                            "signal_bar": ts.strftime("%H:%M"), "signal_close": round(float(row["close"]), 2),
                            "stop": round(float(row[f"{side}_stop"]), 2), "probability": round(p, 4),
                            "band": band, "n_bands": nb, "is_signal": p >= m.get("signal_threshold", 1.0),
                            "fresh": bool(latest),
                            "values": {k: round(float(v), 4) for k, v in vals.items()},
                            "reasons": checklist_reasons(vals.drop("is_short"),
                                                         {k: v * 10 for k, v in contrib.items() if k != "is_short"}),
                        })
                except Exception as e:
                    logger.warning(f"intraday checklist failed for {sym}: {e}")
            await self._record(events, today)
            await self.update(log=log, use_scan_bars=True)
            events.sort(key=lambda e: -e["probability"])
            self.last_scan = {"time": now.strftime("%Y-%m-%d %H:%M"), "events": events}
            n_sig = sum(1 for e in events if e["is_signal"])
            (log or logger.info)(f" [INTRADAY CHECKLIST] {now:%H:%M} — {len(events)} events today, {n_sig} signal(s)")
            return events

    async def _record(self, events, today):
        d = today.strftime("%Y-%m-%d")
        async with AsyncSessionLocal() as db:
            for e in events:
                q = await db.execute(select(IntradayForwardTrade.id).where(
                    IntradayForwardTrade.symbol == e["symbol"], IntradayForwardTrade.trade_date == d,
                    IntradayForwardTrade.side == e["side"]))
                if q.scalar_one_or_none():
                    continue
                db.add(IntradayForwardTrade(
                    symbol=e["symbol"], trade_date=d, side=e["side"], signal_bar=e["signal_bar"],
                    signal_close=e["signal_close"], stop=e["stop"], probability=e["probability"],
                    is_signal=int(e["is_signal"]), band=e["band"], n_bands=e["n_bands"],
                    model_version=self.load_model().get("version"), checklist=e["values"]))
            await db.commit()

    async def update(self, log=None, use_scan_bars=False):
        """Advance today's pending/open forward trades with the shared simulate()."""
        now = _ist_now()
        session_over = (now.hour, now.minute) >= (15, 30) or now.weekday() >= 5
        async with AsyncSessionLocal() as db:
            res = await db.execute(select(IntradayForwardTrade).where(
                IntradayForwardTrade.status.in_(["PENDING", "OPEN"])))
            trades = res.scalars().all()
            for t in trades:
                try:
                    day = pd.Timestamp(t.trade_date)
                    if use_scan_bars and day == pd.Timestamp(now.date()) and t.symbol in self._latest:
                        bars = self._latest[t.symbol]   # same bars the scan just used
                    elif day == pd.Timestamp(now.date()):
                        bars = await self._fetch(t.symbol, "2d")
                    else:
                        bars = await self._fetch(t.symbol, "5d" if day >= pd.Timestamp(now.date()) - timedelta(days=4) else "1mo")
                    bars = bars[(bars.index >= day) & (bars.index < day + timedelta(days=1))]
                    bars = bars[(bars.index.time >= pd.Timestamp("09:15").time()) & (bars.index.time <= pd.Timestamp("15:15").time())]
                    if day == pd.Timestamp(now.date()):
                        bars = bars[bars.index <= pd.Timestamp(now) - timedelta(minutes=15)]
                    sig_ts = pd.Timestamp(f"{t.trade_date} {t.signal_bar}")
                    if sig_ts not in bars.index:
                        continue
                    k = bars.index.get_loc(sig_ts)
                    if k + 1 >= len(bars):
                        continue  # entry bar not finished yet
                    sgn = 1 if t.side == "LONG" else -1
                    atr = float(t.checklist.get("risk_pct", 0) / max(t.checklist.get("risk_atr", 1), 1e-9) * t.signal_close / 100) \
                        if t.checklist else 0.0
                    o, h, l, c = (bars[x].values for x in ("open", "high", "low", "close"))
                    times = [x.time() for x in bars.index]
                    entry = float(o[k + 1])
                    out = simulate(o, h, l, c, times, k, sgn, t.stop, t.signal_close, atr)
                    if out is None:
                        t.status = "SKIPPED"
                        t.entry_price = entry
                        t.skip_reason = (f"Next bar opened {entry:.2f}, at/beyond the stop {t.stop:.2f}"
                                         if sgn * (entry - t.stop) <= 0 else
                                         f"Next bar opened {entry:.2f}, too far past the signal close {t.signal_close:.2f}")
                        continue
                    t.entry_price = entry
                    risk = sgn * (entry - t.stop)
                    t.target = round(entry + sgn * TARGET_R * risk, 2)
                    r, reason, held = out
                    exit_idx = k + held
                    finished = reason in ("STOP", "TARGET") or (reason == "EOD" and (
                        times[exit_idx] >= pd.Timestamp("15:00").time() or session_over))
                    if finished:
                        t.status, t.exit_reason, t.r_multiple = "CLOSED", reason, round(float(r), 3)
                        t.exit_bar = bars.index[exit_idx].strftime("%H:%M")
                        t.exit_price = round(float(t.target if reason == "TARGET" else (
                            c[exit_idx] if reason == "EOD" else (o[exit_idx] if (exit_idx > k + 1 and sgn * (o[exit_idx] - t.stop) < 0) else t.stop))), 2)
                        t.unrealized_r = None
                    else:
                        t.status = "OPEN"
                        t.last_price = round(float(c[-1]), 2)
                        t.unrealized_r = round(sgn * (c[-1] - entry) / risk - entry * COST / risk, 3)
                except Exception as e:
                    logger.warning(f"intraday forward update failed for {t.symbol}: {e}")
            await db.commit()

    async def scorecard(self):
        from app.services.forward_test import ForwardTester
        m = self.load_model()
        async with AsyncSessionLocal() as db:
            res = await db.execute(select(IntradayForwardTrade).order_by(
                IntradayForwardTrade.trade_date.desc(), IntradayForwardTrade.signal_bar.desc()))
            trades = res.scalars().all()
        closed = [t for t in trades if t.status == "CLOSED"]
        st = ForwardTester._stats
        tb = m.get("buckets_test") or []
        bands = []
        for i in range(1, (len(tb) or 5) + 1):
            exp = tb[i - 1] if i - 1 < len(tb) else {}
            bands.append({"band": i, "live": st([t.r_multiple for t in closed if t.band == i]),
                          "backtest": {"n": exp.get("n"), "avg_R": exp.get("avg_R"),
                                       "profitable_pct": round(100 * exp["actual_win"], 1) if exp.get("actual_win") is not None else None}})
        return {
            "model_version": m.get("version"), "backtest_period": m.get("tested_on"),
            "signal_threshold": m.get("signal_threshold"), "signals_backtest": m.get("signals_test"),
            "tracking_since": min((t.trade_date for t in trades), default=None),
            "counts": {s: sum(1 for t in trades if t.status == s) for s in ("PENDING", "OPEN", "CLOSED", "SKIPPED")},
            "signals": st([t.r_multiple for t in closed if t.is_signal]),
            "others": st([t.r_multiple for t in closed if not t.is_signal]),
            "bands": bands,
            "note": ("Signals = probability at or above the line fixed on 2022-23. In the 2024-26 test they earned "
                     "+0.09R per trade, but almost all of it in 2024; 2025-26 were flat. Costs (0.15%) decide most "
                     "of the result."),
            "last_scan": self.last_scan,
            "trades": [{c.name: getattr(t, c.name) for c in IntradayForwardTrade.__table__.columns
                        if c.name not in ("checklist", "created_at", "updated_at")} for t in trades],
        }


intraday_checklist = IntradayChecklist()
