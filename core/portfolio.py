"""Long-only USD paper account. Each row records the account change for one candle."""
import json
import sqlite3
from datetime import date, timezone

from .decision import combine
from .deterministic_bot import StockState, decide

START = 10_000.0
LIMIT = START / 10
FEE = 0.001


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
        reason = news.get("error") or news.get("sentiment") or news.get("reason", "")
        return f"{action} at {price:.2f} | cash change {delta:+.2f} {reason}".strip()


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
