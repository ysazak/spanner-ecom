"""Run with: python -m unittest"""
import re
import unittest

from events import EVENTS
from intent import read
from search import build_event, choose


class AutoModeTest(unittest.TestCase):
    def mode(self, question, orders, weight=1.0):
        r = read(question)
        return choose(r["event"], r["categories"], orders, weight)[0]

    def test_choice(self):
        self.assertEqual(self.mode("what do I need for a ski trip", None), "event")
        self.assertEqual(self.mode("outfit for a beach wedding under 100 dollars", 3), "event")
        self.assertEqual(self.mode("jacket for skiing", None), "hybrid")
        self.assertEqual(self.mode("jacket for skiing", 2), "graph")
        self.assertEqual(self.mode("red coat", 0), "hybrid")
        self.assertEqual(self.mode("red coat", 4, 0), "hybrid")
        self.assertEqual(self.mode("red coat", 4), "graph")

    def test_events(self):
        self.assertEqual(read("beach wedding")["event"], "wedding")
        self.assertIsNone(read("skinny jeans")["event"])
        for event, (_, words, needs) in EVENTS.items():
            re.compile(words)
            self.assertGreaterEqual(len(needs), 3, event)

    def test_event_sql_uses_only_known_parameters(self):
        for department in (None, "Women"):
            sql, params, types = build_event("ski", [0.0], {"department": department, "max_price": 50.0}, 1)
            self.assertEqual(set(re.findall(r"@(\w+)", sql)), set(params))
            self.assertEqual(set(params), set(types))


if __name__ == "__main__":
    unittest.main()
