"""
Download 15-minute history from Kite for the intraday research (resumable).

  python research/fetch_intraday.py [N_STOCKS=200] [FROM=2017-01-01]

Universe: the N most liquid stocks by median daily traded value over the last year
(from research/data/history.pkl), plus the Nifty 50 index. Saved one file per symbol in
research/data/intraday/<SYMBOL>.pkl (IST-naive DatetimeIndex, open/high/low/close/volume).
Kite allows 200 days of 15-minute data per request and ~3 requests a second.
"""
import asyncio, os, pickle, sys, time
from datetime import date, datetime, timedelta

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from app.services.kite_data import kite_data  # noqa: E402

OUT = os.path.join(HERE, "data", "intraday")
CHUNK_DAYS = 195


def universe(n):
    blob = pickle.load(open(os.path.join(HERE, "data", "history.pkl"), "rb"))
    tv = {}
    for s, df in blob["prices"].items():
        if s.startswith("^"):
            continue
        last = df.tail(250)
        tv[s] = float((last["close"] * last["volume"]).median())
    return sorted(tv, key=tv.get, reverse=True)[:n]


def fetch(kite, token, start):
    frames, d0, end = [], start, date.today()
    while d0 <= end:
        d1 = min(d0 + timedelta(days=CHUNK_DAYS), end)
        for attempt in range(4):
            try:
                rec = kite.historical_data(token, d0.strftime("%Y-%m-%d"), d1.strftime("%Y-%m-%d"), "15minute")
                break
            except Exception as e:
                if attempt == 3:
                    raise
                time.sleep(2 + attempt * 3)
        if rec:
            frames.append(pd.DataFrame(rec))
        time.sleep(0.34)
        d0 = d1 + timedelta(days=1)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames)
    idx = pd.to_datetime(df["date"])
    df.index = idx.dt.tz_localize(None) if idx.dt.tz is not None else idx
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df[["open", "high", "low", "close", "volume"]].astype("float32")


async def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    start = datetime.strptime(sys.argv[2], "%Y-%m-%d").date() if len(sys.argv) > 2 else date(2017, 1, 1)
    os.makedirs(OUT, exist_ok=True)
    await kite_data.initialize()
    if not kite_data.is_ready:
        sys.exit("Kite is not connected — log in from the app first.")
    kite = kite_data._kite
    syms = ["^NSEI"] + universe(n)
    t0 = time.time()
    for i, s in enumerate(syms):
        path = os.path.join(OUT, s.replace("^", "_") + ".pkl")
        if os.path.exists(path):
            continue
        token = 256265 if s == "^NSEI" else kite_data.get_token(s)
        if token is None:
            print(f"{s}: no Kite token, skipped", flush=True)
            continue
        try:
            df = fetch(kite, token, start)
        except Exception as e:
            print(f"{s}: failed ({e})", flush=True)
            continue
        df.to_pickle(path)
        print(f"[{i+1}/{len(syms)}] {s}: {len(df)} bars {df.index.min()} -> {df.index.max()}  ({time.time()-t0:.0f}s)", flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
