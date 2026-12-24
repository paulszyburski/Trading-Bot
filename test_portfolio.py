import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from core.portfolio import balance, connect, positions, process


class PaperTests(unittest.TestCase):
    bar = datetime(2026, 1, 5, 15, tzinfo=timezone.utc)
    prices = [100.] * 20 + [101.]

    def test_restart_and_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "account.db"
            with closing(connect(path)) as db:
                process(db, "ABC", self.bar, self.prices)
            with closing(connect(path)) as db:
                review = Mock(return_value={"sentiment": "positive"})
                process(db, "ABC", self.bar, self.prices, review)
                self.assertEqual(balance(db), 9000)
                self.assertAlmostEqual(positions(db)["ABC"]["shares"], 999/101)
                process(db, "ABC", self.bar + timedelta(hours=1), self.prices + [90.], review)
                self.assertAlmostEqual(balance(db), 9000 + 999/101*90*.999)
                self.assertFalse(positions(db))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0], 2)
                review.assert_called_once_with("ABC")

    def test_news_and_repeat(self):
        with closing(connect(":memory:")) as db:
            review = Mock(return_value={"sentiment": "negative"})
            for _ in range(2):
                process(db, "ABC", self.bar, self.prices, review)
            review.assert_called_once_with("ABC")
            self.assertEqual(balance(db), 10000)
            self.assertFalse(positions(db))

    def test_trend_exit_and_unavailable_review(self):
        with closing(connect(":memory:")) as db:
            process(db, "ABC", self.bar, self.prices)
            later = self.bar + timedelta(days=7)
            prices = [102.] * 20 + [100.]
            process(db, "ABC", later, prices, lambda _: {"sentiment": "positive"})
            self.assertIn("ABC", positions(db))
            process(db, "ABC", later + timedelta(hours=1), prices,
                    lambda _: {"sentiment": "unavailable"})
            self.assertNotIn("ABC", positions(db))

    def test_profit_target(self):
        with closing(connect(":memory:")) as db:
            process(db, "ABC", self.bar, self.prices)
            process(db, "ABC", self.bar + timedelta(hours=1), self.prices + [115.],
                    lambda _: {"sentiment": "positive"})
            self.assertNotIn("ABC", positions(db))

    def test_budget(self):
        with closing(connect(":memory:")) as db:
            for i in range(11):
                process(db, str(i), self.bar, self.prices)
            self.assertEqual(len(positions(db)), 10)
            self.assertEqual(balance(db), 0)

    def test_descriptive_decision_report(self):
        with closing(connect(":memory:")) as db:
            output = process(db, "ABC", self.bar, self.prices)
            self.assertIn("ABC", output)
            self.assertIn("Price", output)
            self.assertIn("SMA(5)", output)
            self.assertIn("Strategy   BUY", output)
            self.assertIn("Decision   BUY", output)
            self.assertIn("opened", output)

class BitcoinTests(unittest.TestCase):
    def test_weekend(self):
        from unittest.mock import patch
        from main import cycle
        with closing(connect(":memory:")) as db, patch("main.quote") as quote, patch("exchange_calendars.get_calendar") as calendar:
            calendar.return_value.is_open_on_minute.return_value = False
            quote.return_value = (PaperTests.bar, PaperTests.prices)
            cycle(db, ["AAPL", "BTC-USD"], False)
            quote.assert_called_once_with("BTC-USD", calendar.return_value)
            self.assertEqual(list(positions(db)), ["BTC-USD"])
