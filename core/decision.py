"""Produce a combined trading signal without placing orders."""
import json

if __package__:
    from .deterministic_bot import StockState, decide, threshold_exit
else:
    from deterministic_bot import StockState, decide, threshold_exit


def combine(signal, sentiment, state=None):
    if signal == "SELL" and sentiment == "positive" and state is not None:
        if state.invested > 0 and not threshold_exit(state):
            return "HOLD"
    if signal == "BUY" and sentiment in ("negative", "unavailable"):
        return "HOLD"
    return signal


def make_decision(symbol: str, state: StockState, topics=()):
    if __package__:
        from .llm import review_news
    else:
        from llm import review_news

    signal = decide(state)
    news = review_news(symbol, topics)
    return {"deterministic": signal, "news": news,
            "combined": combine(signal, news["sentiment"], state)}


def main(use_llm=True):
    from math import isfinite
    import argparse
    from datetime import date, datetime, timedelta, timezone

    import yfinance as yf

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", nargs="?", default="AAPL")
    parser.add_argument("--invested", type=float, default=0)
    parser.add_argument("--entry", type=float)
    parser.add_argument("--bought", type=date.fromisoformat)
    parser.add_argument("--llm", action="store_true", default=use_llm, help="Review recent BBC news with OpenAI")
    parser.add_argument("--topics", nargs="+", default=[], help="Optional news keywords")
    args = parser.parse_args()
    if args.invested:
        if not args.bought or not args.entry or args.entry <= 0 or not isfinite(args.entry):
            parser.error("Provide a positive entry price and purchase date.")
    elif args.entry is not None or args.bought is not None:
        parser.error("Provide a positive invested amount for an existing position.")

    data = yf.Ticker(args.symbol).history(period="1mo", interval="5m", auto_adjust=False)
    if data.empty:
        parser.error("No price data returned.")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
    closes = data.loc[data.index <= cutoff, "Close"].dropna()
    if closes.empty:
        parser.error("No completed candles available.")
    last = closes.index[-1]
    price = closes.iloc[-1]
    profit = args.invested * (price - args.entry) / args.entry if args.entry else 0
    days = (last.date() - args.bought).days if args.bought else 0
    try:
        state = StockState(closes.tolist(), args.invested, profit, days)
        result = make_decision(args.symbol, state, args.topics) if args.llm else {"combined": decide(state)}
    except ValueError as error:
        parser.error(str(error))
    print(f"{args.symbol} | {last} | Close {price:.2f} | P/L {profit:+.2f} | {result['combined']}")
    if args.llm:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
