"""Long-only USD paper account. Each row records the account change for one candle."""
import json
import sqlite3
from datetime import date, timezone
from statistics import mean

from .decision import combine
from .deterministic_bot import StockState, decide

START = 10_000.0
LIMIT = START / 10
FEE = 0.001


def _pct(change, base):
    return change / base * 100 if base else 0.0


def _decision_report(symbol, bar, closes, state, signal, news, action,
                     price, delta, fee, shares, cost, realized):
    """Build a compact explanation of one stock's full decision path."""
    fast = mean(closes[-5:])
    slow = mean(closes[-20:])
    previous = float(closes[-2])
    period_start = float(closes[-21])
    trend = "bullish" if fast > slow else "bearish" if fast < slow else "flat"
    position = "none"
    if state.invested:
        position = (
            f"${state.invested:,.2f} cost | {state.days_held}d held | "
            f"P/L {state.profit:+,.2f} ({_pct(state.profit, state.invested):+.2f}%)"
        )

    if news:
        sentiment = news.get("sentiment", "n/a")
        detail = news.get("explanation") or news.get("error") or news.get("reason")
        news_line = f"{sentiment}" + (f" — {detail}" if detail else "")
    else:
        news_line = "not requested"

    if action == "BUY":
        result = f"opened {shares:.5f} shares for ${cost:,.2f} (fee ${fee:,.2f})"
    elif action == "SELL":
        result = f"closed position | cash {delta:+,.2f} | realized P/L {realized:+,.2f}"
    else:
        result = "no account change"

    return "\n".join((
        f"┌─ {symbol}  {bar.isoformat()}",
        f"│ Price      ${price:,.2f} | candle {_pct(price - previous, previous):+.2f}% "
        f"| 20-bar {_pct(price - period_start, period_start):+.2f}%",
        f"│ Trend      {trend} | SMA(5) ${fast:,.2f} vs SMA(20) ${slow:,.2f}",
        f"│ Position   {position}",
        f"│ Strategy   {signal} | News: {news_line}",
        f"│ Decision   {action} — {result}",
        "└" + "─" * 68,
    ))


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS ledger (
        id INTEGER PRIMARY KEY, symbol TEXT, bar TEXT, price REAL,
        signal TEXT, news TEXT, action TEXT, fee REAL, cash_delta REAL,
        shares REAL, cost REAL, bought TEXT, realized REAL,
        UNIQUE(symbol, bar))""")
    return db


def positions(db):
    return {r["symbol"]: r for r in db.execute("""
        SELECT * FROM ledger WHERE id IN (SELECT MAX(id) FROM ledger GROUP BY symbol)
        AND shares > 0""")}


def balance(db):
    return START + db.execute("SELECT COALESCE(SUM(cash_delta),0) FROM ledger").fetchone()[0]


def process(db, symbol, bar, closes, review=None):
    """bar is the completed candle's end in UTC. Fill at its close as a price proxy."""
    bar = bar.astimezone(timezone.utc)
    with db:
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("SELECT MAX(bar) FROM ledger WHERE symbol=?", (symbol,)).fetchone()[0]
        if last and bar.isoformat() <= last:
            return "SKIP duplicate or older candle"
        pos = positions(db).get(symbol)
        price = float(closes[-1])
        shares, cost, bought = (pos["shares"], pos["cost"], pos["bought"]) if pos else (0, 0, None)
        days = (bar.date() - date.fromisoformat(bought)).days if bought else 0
        state = StockState(closes, cost, shares * price - cost, days)
        signal = decide(state)
        news = {}
        action = signal
        delta = fee = realized = 0.0
        budget = min(LIMIT, balance(db))
        if signal == "BUY" and budget < 0.01:
            action = "HOLD"
            news = {"reason": "No available cash"}
        elif signal in ("BUY", "SELL") and review:
            news = review(symbol)
            action = combine(signal, news["sentiment"], state)
        if action == "BUY":
            cost = budget
            fee = cost * FEE
            shares = (cost - fee) / price
            bought = bar.date().isoformat()
            delta = -cost
        elif action == "SELL":
            gross = shares * price
            fee = gross * FEE
            delta = gross - fee
            realized = delta - cost
            shares = cost = 0.0
            bought = None
        db.execute("""INSERT INTO ledger
            (symbol,bar,price,signal,news,action,fee,cash_delta,shares,cost,bought,realized)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (symbol, bar.isoformat(), price, signal, json.dumps(news), action, fee,
             delta, shares, cost, bought, realized))
        return _decision_report(
            symbol, bar, closes, state, signal, news, action,
            price, delta, fee, shares, cost, realized,
        )


def report(db):
    cash = balance(db)
    realized, fees = db.execute("SELECT COALESCE(SUM(realized),0), COALESCE(SUM(fee),0) FROM ledger").fetchone()
    value = cash
    for symbol, row in positions(db).items():
        mark = row["shares"] * row["price"]
        value += mark
        print(f"{symbol} {row['shares']:.5f} shares | value ${mark:,.2f} | "
              f"open P/L {mark-row['cost']:+.2f} | marked {row['bar']}")
    print(f"Cash ${cash:,.2f} | Equity ${value:,.2f} | P/L {value-START:+,.2f} ({value/START-1:+.2%})")
    print(f"Realized {realized:+,.2f} | Unrealized {value-START-realized:+,.2f} | Fees ${fees:.2f}")
