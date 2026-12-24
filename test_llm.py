import json
import unittest
from unittest.mock import Mock, patch

from core.llm import Review, analyze
from core.decision import combine, make_decision
from core.deterministic_bot import StockState, decide


class NewsTests(unittest.TestCase):
    def test_existing_bullish_trend_is_buy(self):
        prices = [100] * 15 + [101] * 6
        self.assertEqual(decide(StockState(prices)), "BUY")

    @patch("core.llm.review_news", return_value={"sentiment": "negative"})
    def test_combined(self, review):
        result = make_decision("ABC", StockState([100] * 20 + [101]), ["chips"])
        review.assert_called_once_with("ABC", ["chips"])
        self.assertEqual(result["deterministic"], "BUY")
        self.assertEqual(result["combined"], "HOLD")

    def test_decisions(self):
        for sentiment in ("negative", "unavailable"):
            self.assertEqual(combine("BUY", sentiment), "HOLD")
            self.assertEqual(combine("SELL", sentiment), "SELL")
        self.assertEqual(combine("HOLD", "positive"), "HOLD")
        self.assertEqual(combine("BUY", "positive"), "BUY")

    def test_review(self):
        client = Mock()
        response = client.responses.parse.return_value
        response.status = "completed"
        response.output_parsed = Review(sentiment="negative", explanation="Recall", evidence_ids=[3])
        context = {"articles": [{"id": 3, "title": "Product recall"}]}
        self.assertEqual(analyze("ABC", context, client).sentiment, "negative")
        self.assertEqual(json.loads(client.responses.parse.call_args.kwargs["input"])["ticker"], "ABC")
        for invalid in ([], [999]):
            response.output_parsed.evidence_ids = invalid
            with self.assertRaises(ValueError):
                analyze("ABC", context, client)

    def test_empty(self):
        client = Mock()
        self.assertEqual(analyze("ABC", {"articles": []}, client).sentiment, "insufficient")
        client.responses.parse.assert_not_called()

