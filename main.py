"""Run one US stock and Bitcoin paper-trading cycle, or inspect the local account."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path
import sys

from core.portfolio import connect, positions, process, report

WATCH = "AAPL MSFT NVDA AMD GOOGL META AMZN TSLA JPM KO".split()
DB = Path(__file__).with_name("portfolio.sqlite3")


def demo():
    print("\nDEMO — synthetic prices, temporary account, no API calls")
    print("=" * 70)
    with closing(connect(":memory:")) as db:
        closes = [100.] * 20
        for i, price in enumerate([101., 105., 113.]):
            closes.append(price)
            bar = datetime(2026, 1, 5, 15, tzinfo=timezone.utc) + timedelta(minutes=5*i)
            print(process(db, "DEMO", bar, closes, lambda _: {"sentiment": "neutral"}))
            report(db)
            if i < 2:
                print()


def market_open(symbol, calendar, minute):
    return symbol == "BTC-USD" or calendar.is_open_on_minute(minute)


def quote(symbol, calendar):
    import pandas as pd
    import yfinance as yf

    data = yf.Ticker(symbol).history(period="5d", interval="5m", auto_adjust=False)
    if data.empty:
        raise ValueError("No quotes")
    now = pd.Timestamp.now("UTC")
    bars = data.loc[data.index + timedelta(minutes=5) <= now, "Close"].tail(21)
    if len(bars) != 21 or not bars.index.is_monotonic_increasing or not bars.index.is_unique:
        raise ValueError("Incomplete price history")
    start = bars.index[-1].tz_convert("UTC")
    end = start + timedelta(minutes=5)
    if now - end >= timedelta(minutes=5) or not market_open(symbol, calendar, start):
        raise ValueError(f"No fresh completed candle (last end {end})")
    return end.to_pydatetime(), bars.tolist()


def cycle(db, symbols, use_llm):
    import exchange_calendars as xc
    import pandas as pd

    calendar = xc.get_calendar("XNYS")
    def tradable(symbol):
        return market_open(symbol, calendar, pd.Timestamp.now("UTC").floor("min"))

    stock_market_open = tradable("SPY")
    print("\nPAPER-TRADING SCAN")
    print("=" * 70)
    print(f"US market: {'OPEN' if stock_market_open else 'CLOSED'} | "
          f"News review: {'ON' if use_llm else 'OFF'} | Symbols: {', '.join(symbols)}")
    if not stock_market_open:
        print("US stocks will be skipped; BTC-USD remains eligible when requested.")
    review = None
    if use_llm:
        from core.llm import review_news
        from core.scraper import collect_news
        refresh = cache(collect_news)
        def review(symbol):
            return review_news(symbol, refresh=refresh)

    # Revisit open positions first, even if the watchlist changes.
    failed = []
    for symbol in dict.fromkeys([*positions(db), *symbols]):
        if not tradable(symbol):
            continue
        try:
            bar, closes = quote(symbol, calendar)
        except Exception as exc:
            print(f"SKIP {symbol}: quote unavailable — {exc}", file=sys.stderr)
            failed.append(symbol)
            continue
        if tradable(symbol):
            print(process(db, symbol, bar, closes, review))
    if failed:
        print("Warning: saved position values may be stale for " + ", ".join(failed), file=sys.stderr)
    print("\nACCOUNT SUMMARY")
    print("=" * 70)
    return bool(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*", default=WATCH, type=str.upper, help="US stocks or BTC-USD")
    parser.add_argument("--no-llm", action="store_true", help="Deterministic signals only")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if args.demo:
        return demo()
    with closing(connect(DB)) as db:
        failed = False
        if args.history:
            for row in db.execute("SELECT * FROM ledger WHERE action != 'HOLD' ORDER BY id"):
                print(row["bar"], row["symbol"], row["action"], f"price {row['price']:.2f}",
                      f"cash change {row['cash_delta']:+.2f}", f"fee {row['fee']:.2f}")
        elif not args.status:
            failed = cycle(db, args.symbols, not args.no_llm)
        report(db)
        return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
