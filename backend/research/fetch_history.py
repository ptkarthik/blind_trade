"""
Download full daily history (split/bonus-adjusted) for the Nifty 500 universe + Nifty 50.
Output: research/data/history.pkl  ->  {symbol: DataFrame[open, high, low, close, volume]}

Caveat: uses TODAY's Nifty 500 list, so stocks that were delisted/dropped are missing
(survivorship bias -> results look somewhat better than reality).
"""
import json, os, pickle, sys
import yfinance as yf

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
OUT = os.path.join(HERE, "data", "history.pkl")


def norm(df):
    df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
    if df.index.tz is not None:
        df.index = df.index.tz_localize(None)
    df.index = df.index.normalize()
    return df[df["volume"] > 0]


def main():
    uni = json.load(open(os.path.join(BACKEND, "app", "data", "nifty500.json")))
    data, meta = {}, {}
    data["^NSEI"] = norm(yf.Ticker("^NSEI").history(period="max", interval="1d", auto_adjust=True))
    for k, row in enumerate(uni):
        s = row["symbol"]
        try:
            df = yf.Ticker(s).history(period="max", interval="1d", auto_adjust=True)
            if len(df) > 300:
                data[s] = norm(df)
                meta[s] = row.get("sector", "Others")
        except Exception as e:
            print("fail", s, e, file=sys.stderr)
        if k % 50 == 0:
            print(f"{k}/{len(uni)}", flush=True)
    pickle.dump({"prices": data, "sector": meta}, open(OUT, "wb"))
    print("saved", len(data) - 1, "stocks; nifty from", data["^NSEI"].index[0].date())


if __name__ == "__main__":
    main()
