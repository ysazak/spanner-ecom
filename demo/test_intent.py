"""Run with: python -m unittest"""
import unittest

from intent import read
from search import to_text_query


class IntentTest(unittest.TestCase):
    def check(self, question, low, high, department="Any", words=None):
        r = read(question)
        self.assertEqual((r["min_price"], r["max_price"], r["department"]), (low, high, department), question)
        if words is not None:
            self.assertEqual(to_text_query(" ".join(r["keywords"])), words, question)

    def test_prices(self):
        self.check(" warm red winter coat for women  under 50 dolar", None, 50, "Women",
                   "warm OR red OR winter OR coat")
        self.check("jeans under $50", None, 50, words="jeans")
        self.check("jeans below 1,200.50 usd", None, 1200.5, words="jeans")
        self.check("men's jacket less than 80 dollers", None, 80, "Men", "jacket")
        self.check("dress between 20 and 60 dollars", 20, 60, words="dress")
        self.check("dress $20-$60", 20, 60, words="dress")
        self.check("shirt 20 to 40 dollars", 20, 40, words="shirt")
        self.check("socks around $10", 8, 12, words="socks")
        self.check("coat over 100", 100, None, words="coat")
        self.check("coat over 100 under 200", 100, 200, words="coat")
        self.check("a gift for my wife for 30 dollars", None, 30, "Women", "gift")
        self.check("hoodie max 40", None, 40, words="hoodie")

    def test_not_prices(self):
        self.check("levi's 501 jeans", None, None, words="levi OR 501 OR jeans")
        self.check("3 pack socks", None, None, words="3 OR pack OR socks")
        self.check("coat for women over 50", None, None, "Women")
        self.check("coat for women over 50 dollars", 50, None, "Women", "coat")
        self.check("collar shirt", None, None, words="collar OR shirt")

    def test_product_type(self):
        self.assertEqual(read("red coat")["categories"], ["Outerwear & Coats", "Blazers & Jackets"])
        self.assertEqual(read("warm gloves")["categories"], ["Accessories"])
        self.assertEqual(read("skirt with leggings")["categories"], [])
        self.assertEqual(read("gift for dad")["categories"], [])

    def test_other(self):
        self.check("matching pajamas for men and women", None, None, "Any")
        self.assertTrue(read("red dress in stock")["in_stock"])
        self.assertEqual(read("under 50")["keywords"], [])


if __name__ == "__main__":
    unittest.main()
