"""Rules that need no database and no model."""
import re
import unittest

import commerce
import plan

from cache import TTLCache
from search import MODES, build, build_event, choose


class SearchTest(unittest.TestCase):
    def test_auto_mode(self):
        self.assertEqual(choose("Ski trip", False, None)[0], "event")
        self.assertEqual(choose("Ski trip", False, True)[0], "event")
        self.assertEqual(choose("Ski trip", True, None)[0], "hybrid")
        self.assertEqual(choose("Ski trip", True, True)[0], "graph")
        self.assertEqual(choose(None, True, False)[0], "hybrid")
        self.assertEqual(choose(None, True, True, 0)[0], "hybrid")
        self.assertEqual(choose(None, False, True)[0], "graph")

        self.assertEqual(choose(None, True, True, 1, 0.1)[0], "hybrid")
        self.assertEqual(choose(None, True, True, 1, 0.9)[0], "graph")

    def test_only_small_categories_are_read_directly(self):
        needs = [("Women > Swim", [0.0]), ("Women > Shorts", [0.0])]
        self.assertEqual(build_event(needs, {}, small={"Women > Swim"})[0].count("FORCE_INDEX"), 1)
        self.assertEqual(build_event(needs, {})[0].count("FORCE_INDEX"), 2)
        self.assertEqual(build_event(needs, {}, exact=True)[0].count("FORCE_INDEX"), 0)

    def test_cache_loads_only_missing_keys(self):
        cache, asked = TTLCache(60, 10), []

        def load(keys):
            asked.append(keys)
            return {k: k == "a" for k in keys}
        self.assertEqual(cache.get_many(["a", "b", "a"], load), {"a": True, "b": False})
        self.assertEqual(cache.get_many(["b", "c"], load), {"b": False, "c": False})
        self.assertEqual(asked, [["a", "b"], ["c"]])

    def test_commerce_request(self):
        body = commerce.build("text", "red coat", {"department": "Women", "min_price": None, "max_price": 50.0,
                                                   "in_stock": True, "categories": ["Jeans"]}, "visitor-1234")
        self.assertEqual(body["filter"], 'genders: ANY("female") AND price: IN(*, 50.00i) AND availability: ANY("IN_STOCK")')
        self.assertEqual((body["visitorId"], body["queryExpansionSpec"]), ("visitor-1234", {"condition": "DISABLED"}))
        body = commerce.build("hybrid", "coat", {"min_price": 10, "max_price": None}, 'bad" id')
        self.assertEqual((body["filter"], body["queryExpansionSpec"]["condition"]), ("price: IN(10.00i, *)", "AUTO"))
        self.assertEqual(len(body["visitorId"]), 32)

    def test_plan_counts_a_shared_step_once(self):
        scan = {"displayName": "Scan", "kind": "RELATIONAL", "metadata": {"scan_target": "Products"},
                "executionStats": {"rows": {"total": "5"}, "latency": {"total": "2", "unit": "msecs"}}}
        top = {"displayName": "Union All", "kind": "RELATIONAL",
               "childLinks": [{"childIndex": 1}, {"childIndex": 1}, {"childIndex": 2}]}
        value = {"displayName": "Reference", "kind": "SCALAR", "childLinks": [{"childIndex": 1}]}
        tree = plan.build_tree({"queryPlan": {"planNodes": [top, scan, value]}})
        self.assertEqual([(r["rows"], r["ms"]) for r in plan.reads(tree)], [(5, 2)])

    def test_all_parameters_are_defined(self):
        filters = {"department": "Women", "categories": ["Jeans"], "max_price": 50.0, "in_stock": True}
        queries = [build(m, "red", [0.0], filters, 1) for m in MODES if m != "event"]
        queries.append(build_event([("Women > Swim", [0.0]), ("Women > Shorts", [0.0])], filters, 1))
        for sql, params, types in queries:
            self.assertEqual(set(re.findall(r"(?<!\w)@(\w+)", sql)), set(params))
            self.assertEqual(set(params), set(types))

    def test_cache(self):
        calls, cache = [], TTLCache(seconds=60, size=2)
        for key in (1, 1, 2, 3, 1):  # 3 pushes 1 out.
            cache.get(key, lambda: calls.append(key))
        self.assertEqual(calls, [1, 2, 3, 1])


if __name__ == "__main__":
    unittest.main()
