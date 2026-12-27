"""Tests the real SQL and the whole app on the Spanner emulator. Skipped without the emulator:

docker run -d -p 9020:9020 gcr.io/cloud-spanner-emulator/emulator
SPANNER_API=http://localhost:9020/v1/ python -m unittest
"""
import json
import os
import re
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOCAL = os.environ.get("SPANNER_API", "").startswith(("http://localhost", "http://127.0.0.1"))
ROOT = Path(__file__).parent
NAMES = {"Outerwear & Coats": ["Waterproof ski jacket", "Red wool winter coat", "Denim jacket"],
         "Sleep & Lounge": ["Thermal base layer", "Cotton pajama set"], "Sweaters": ["Wool sweater"],
         "Underwear": ["Thermal long underwear"], "Accessories": ["Warm winter gloves", "Leather belt"],
         "Socks": ["Ski socks"], "Socks & Hosiery": ["Ski socks", "Sheer tights"],
         "Jeans": ["Skinny jeans"], "Dresses": ["Summer dress", "Formal wedding dress"]}


class FakeGemini(BaseHTTPRequestHandler):
    """Answers like the Decisions API. The tests set the answer."""
    calls, choice, probability, personal, status, delay = [], "none", 0.9, 0.9, 200, 0

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGemini.calls.append(body)
        time.sleep(FakeGemini.delay)
        answers = {"event": {"type": "choice", "choice": self.choice, "confidence": self.probability,
                             "probabilities": {self.choice: self.probability}}}
        if "personal" in body["questions"]:
            answers["personal"] = {"type": "noul", "noul": self.personal, "confidence": self.personal}
        try:
            self.send_response(self.status)
            self.end_headers()
            self.wfile.write(json.dumps({"answers": answers}).encode())
        except BrokenPipeError:
            pass

    def log_message(self, *_):
        pass

    @classmethod
    def start(cls):
        server = ThreadingHTTPServer(("127.0.0.1", 0), cls)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server.server_port


class FakeCommerce(BaseHTTPRequestHandler):
    """Answers like AI Commerce Search, with product IDs only."""
    calls, ids, status = [], [], 200

    def do_POST(self):
        FakeCommerce.calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(json.dumps({"error": {"message": "no"}} if self.status != 200 else {
            "results": [{"id": i} for i in self.ids], "totalSize": len(self.ids),
            "queryExpansionInfo": {"expandedQuery": True}}).encode())

    log_message, start = FakeGemini.log_message, classmethod(FakeGemini.start.__func__)


def search_limit(n):
    """The size check with a lower limit, so that the small test data counts as large."""
    import search
    return search.SMALL_CATEGORIES.replace(f"LIMIT {search.SMALL_CATEGORY + 1}", f"LIMIT {n + 1}").replace(
        f"<= {search.SMALL_CATEGORY}", f"<= {n}")


@unittest.skipUnless(LOCAL, "Set SPANNER_API to a local emulator")
class SpannerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.update(SPANNER_PROJECT="test", SPANNER_INSTANCE="test", SPANNER_ACCESS_TOKEN="emulator",
                          DECISION_API=f"http://127.0.0.1:{FakeGemini.start()}/decisions",
                          SPANNER_DATABASE=f"t{os.getpid()}")
        import app
        import load_knowledge
        import load_popularity
        import spanner
        cls.app, http = app, app.db._http
        app.commerce.API = f"http://127.0.0.1:{FakeCommerce.start()}/"  # Never the real service.
        instance = spanner.API + "projects/test/instances"
        http.post(instance, json={"instanceId": "test", "instance": {
            "config": "projects/test/instanceConfigs/emulator-config", "displayName": "t", "nodeCount": 1}})
        ddl = []
        for name in ("thelook_graph", "search_indexes", "search_knowledge"):
            text = re.sub(r"--[^\n]*", "", (ROOT.parent / "spanner" / f"{name}.sql").read_text())
            ddl += [s.strip() for s in text.split(";") if s.strip()]
        r = http.post(instance + "/test/databases", json={
            "createStatement": f"CREATE DATABASE {os.environ['SPANNER_DATABASE']}", "extraStatements": ddl})
        assert r.ok and "error" not in r.json(), r.text

        types = json.loads((ROOT / "data" / "events.json").read_text())
        categories = {f"{d} > {n[d.lower()]}" for e in types for n in e["needs"] for d in ("Women", "Men")}
        products = [(c, n, price) for c in sorted(categories) for n in NAMES.get(c.split(" > ")[1], ["Plain item"])
                    for price in (20, 80)]
        vectors = app.embedder.embed([n for _, n, _ in products])

        def insert(table, columns, values):
            return {"insert": {"table": table, "columns": columns, "values": values}}

        app.db.commit([
            insert("Users", ["UserId"], [["1"], ["2"], ["3"]]),
            insert("Brands", ["BrandId", "Name"], [["b", "Brand"]]),
            insert("DistributionCenters", ["DistributionCenterId", "Name"], [["1", "Center"]]),
            insert("Categories", ["CategoryId", "Department", "Name"], [[c, *c.split(" > ")] for c in categories]),
            insert("Products", ["ProductId", "Name", "RetailPrice", "AvailableQuantity", "BrandId", "CategoryId",
                                "DistributionCenterId", "Embedding"],
                   [[str(i), n, str(price), "5", "b", c, "1", [float(x) for x in v]]
                    for i, ((c, n, price), v) in enumerate(zip(products, vectors), 1)]),
        ])
        cls.jacket = str(next(i for i, p in enumerate(products, 1)
                              if p == ("Women > Outerwear & Coats", "Waterproof ski jacket", 20)))
        app.db.commit([
            insert("Orders", ["OrderId", "UserId", "Status"], [["1", "1", "Complete"], ["2", "2", "Complete"],
                                                              ["3", "2", "Returned"]]),
            insert("OrderItems", ["OrderId", "OrderItemId", "ProductId"],
                   [["1", "1", cls.jacket], ["2", "1", cls.jacket], ["2", "2", "1"], ["3", "1", "2"]])])
        app.db.commit(load_knowledge.mutations(app.embedder))
        cls.changed = load_popularity.refresh(app.db), load_popularity.refresh(app.db)
        cls.http = app.app.test_client()

    def setUp(self):
        vars_ = dict(choice="none", probability=0.9, personal=0.9, status=200, delay=0)
        for k, v in vars_.items():
            setattr(FakeGemini, k, v)
        FakeCommerce.calls.clear()
        self.app.commerce._needs._items.clear()
        FakeCommerce.ids, FakeCommerce.status = ["3", "1", "2"], 200
        FakeGemini.calls.clear()
        self.app.decide._answers._items.clear()
        self.app.decide._state.update(failures=0, until=0)

    def test_gemini_only_when_unsure(self):
        self.search("ski trip")
        self.assertEqual(len(FakeGemini.calls), 0)
        FakeGemini.choice = "gym"
        for _ in range(2):  # The second answer comes from the cache.
            d = self.search("clothes for spinning lessons", decider="always")["understood"]
            self.assertEqual((d["mode"], d["event"]), ("Shop by event", "Gym workout"))
            self.assertIn("Gemini, 90% sure", d["decided_by"])
        self.assertEqual(len(FakeGemini.calls), 1)
        body = FakeGemini.calls[0]
        self.assertEqual(body["model"], "gemini-decision-2")
        self.assertLessEqual(len(body["questions"]["event"]["criteria"]), 9)

    def test_gemini_can_correct_the_rules(self):
        self.assertEqual(self.search("ski trip", decider="always")["understood"]["mode"], "Hybrid")
        self.app.decide._answers._items.clear()
        FakeGemini.probability = 0.5  # Not sure enough.
        self.assertEqual(self.search("ski trip", decider="always")["understood"]["mode"], "Shop by event")

    def test_gemini_decides_about_the_graph(self):
        FakeGemini.personal = 0.05
        self.assertEqual(self.search("skinny jeans", user=1, decider="always")["understood"]["mode"], "Hybrid")
        self.assertNotIn("personal", self._questions("red coat", user=3))  # No orders, so not asked.

    def _questions(self, q, **options):
        FakeGemini.calls.clear()
        self.search(q, decider="always", **options)
        return FakeGemini.calls[0]["questions"]

    def test_gemini_failures_do_not_stop_the_search(self):
        for change in ({"status": 429}, {"delay": 1.5}):
            for k, v in change.items():
                setattr(FakeGemini, k, v)
            with self.assertLogs(level="WARNING"):
                d = self.search("ski trip", decider="always")["understood"]
            self.assertEqual(d["mode"], "Shop by event")
            self.assertTrue(d["decided_by"].startswith("Rules"))
        with self.assertLogs(level="WARNING"):
            self.search("beach holiday", decider="always")
        FakeGemini.calls.clear()  # After 3 failures the app stops asking for a while.
        self.search("yoga class", decider="always")
        self.assertEqual(FakeGemini.calls, [])

    def search(self, q, mode="auto", **options):
        r = self.http.post("/api/search", json={"q": q, "mode": mode, "reader": "rules", "details": True, **options})
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def test_popularity(self):
        self.assertGreater(self.changed[0], 0)
        self.assertEqual(self.changed[1], 0)  # Nothing changed, so nothing is written again.
        rows, _ = self.app.db.query("SELECT ProductId, Buyers FROM Products WHERE Buyers > 0 ORDER BY ProductId")
        self.assertEqual({r["ProductId"]: r["Buyers"] for r in rows}, {"1": "1", self.jacket: "2"})

    def test_every_mode_applies_the_filters(self):
        for mode in ("text", "vector", "hybrid", "graph"):
            for exact in (False, True):
                rows = self.search("red winter coat for women under 50 dolar", mode, user=1, exact=exact)["rows"]
                self.assertTrue(rows, mode)
                for r in rows:
                    self.assertIn(r["Category"], ("Women > Outerwear & Coats", "Women > Blazers & Jackets"), mode)
                    self.assertEqual(r["Price"], "20", mode)

    def test_event_groups(self):
        FakeGemini.choice = "ski"
        d = self.search("what do I need for a ski trip, women under 50 dollars")
        self.assertEqual((d["understood"]["mode"], d["understood"]["event"]), ("Shop by event", "Ski trip"))
        self.assertEqual(list(dict.fromkeys(r["Need"] for r in d["rows"])),
                         ["Warm jacket", "Base layer", "Fleece or sweater", "Gloves, hat or scarf", "Warm socks"])
        self.assertEqual(d["rows"][0]["ProductId"], self.jacket)
        self.assertTrue(all(r["Price"] == "20" and r["Category"].startswith("Women") for r in d["rows"]))
        owned = self.search("what do I need for a ski trip, women under 50 dollars", user=1)["rows"]
        self.assertNotIn(self.jacket, [r["ProductId"] for r in owned])

    def test_commerce_search_keeps_googles_order(self):
        for mode in ("text", "vector", "hybrid"):
            d = self.search("red coat for women under 50 dollars", mode, engine="commerce")
            self.assertEqual([r["ProductId"] for r in d["rows"]], ["3", "1", "2"])
            self.assertEqual((d["understood"]["engine"], d["understood"]["google"]["total"]), ("commerce", 3))
            self.assertEqual([s["key"] for s in d["steps"]], ["rank"])
            self.assertIn("price: IN(*, 50.00i)", FakeCommerce.calls[-1]["filter"])
        self.assertEqual(self.search("red coat", engine="commerce")["understood"]["engine"], "commerce")  # Auto.
        FakeCommerce.ids = []
        self.assertEqual(self.search("red coat", "hybrid", engine="commerce")["rows"], [])

    def test_commerce_finds_and_the_graph_ranks(self):
        jacket, other = self.jacket, next(str(i) for i in range(1, 9) if str(i) != self.jacket)
        FakeCommerce.ids = [other, jacket]
        for mode in ("graph", "auto"):
            d = self.search("red coat", mode, user=1, engine="commerce")
            self.assertEqual((d["understood"]["mode"], d["understood"]["engine"]), ("Hybrid + graph", "commerce"))
            self.assertEqual([r["ProductId"] for r in d["rows"]], [jacket, other])  # Ordered before.
            self.assertEqual(d["rows"][0]["CommercePos"], "2")
            self.assertEqual(FakeCommerce.calls[-1]["pageSize"], 100)
            self.assertNotIn("SEARCH(", d["sql"])
            self.assertNotIn("DISTANCE", d["sql"])
        d = self.search("red coat", "graph", user=1, engine="commerce", weight=0)
        self.assertEqual([r["ProductId"] for r in d["rows"]], [other, jacket])

    def test_commerce_shop_by_event(self):
        FakeCommerce.ids = [self.jacket, "1", "2", "3", "4"]
        d = self.search("ski trip for women under 50 dollars", "event", engine="commerce")
        self.assertEqual(len(dict.fromkeys(r["Need"] for r in d["rows"])), 5)
        self.assertEqual(d["rows"][0]["ProductId"], self.jacket)
        self.assertEqual(len(FakeCommerce.calls), 5)
        self.assertTrue(all('categories: ANY("Women > ' in c["filter"] and "IN(*, 50.00i)" in c["filter"]
                            for c in FakeCommerce.calls))
        self.assertNotIn("DISTANCE", d["sql"])
        owned = self.search("ski trip for women under 50 dollars", "event", user=1, engine="commerce")["rows"]
        self.assertNotIn(self.jacket, [r["ProductId"] for r in owned])
        self.assertEqual(len(FakeCommerce.calls), 5)  # The answers were remembered.

    def test_event_search_shows_why_events_are_missing(self):
        from unittest.mock import patch
        import knowledge
        import spanner
        for error, text in ((spanner.SpannerError(403, "no access"), "no access"), (ValueError("no login"), "no login")):
            known = knowledge.Knowledge(self.app.db)
            with patch.object(self.app, "known", known), patch.object(knowledge, "load", side_effect=error):
                with self.assertLogs(level="ERROR"):
                    r = self.http.post("/api/search", json={"q": "ski trip", "mode": "event", "reader": "rules"})
                self.assertEqual(r.status_code, 502)
                self.assertIn(text, r.get_json()["error"])

    def test_commerce_need_with_few_products(self):
        FakeCommerce.ids = ["1"]
        self.search("ski trip for women", "event", engine="commerce")
        self.assertEqual(len(FakeCommerce.calls), 10)
        self.assertIn("Warm socks", [c["query"] for c in FakeCommerce.calls])

    def test_example_questions(self):
        groups = json.loads((ROOT / "static" / "examples.json").read_text())
        questions = [q for g in groups.values() for q in g]
        self.assertEqual(len(questions), len(set(questions)))
        FakeGemini.status = 500  # The rules decide.
        with self.assertLogs(level="WARNING"):
            for name, group in groups.items():
                for q in group:
                    mode = self.search(q)["understood"]["mode"]
                    if name.startswith("Events"):
                        self.assertEqual(mode, "Shop by event", q)
                    elif not name.startswith("Unclear"):
                        self.assertEqual(mode, "Hybrid", q)

    def test_commerce_error_is_shown(self):
        FakeCommerce.status = 403
        r = self.http.post("/api/search", json={"q": "coat", "mode": "text", "engine": "commerce", "reader": "rules"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("roles/retail.viewer", r.get_json()["error"])

    def test_large_categories_use_the_vector_index(self):
        from unittest.mock import patch
        category = "Women > Outerwear & Coats"
        self.assertEqual(self.app.small_categories([category]), {category})
        FakeGemini.choice = "ski"
        q = "what do I need for a ski trip, women under 50 dollars"
        self.assertNotIn("FORCE_INDEX", self.search(q)["sql"])
        self.app.category_sizes._items.clear()
        limit = search_limit(1)
        with patch.object(self.app.search, "SMALL_CATEGORIES", limit):
            self.assertEqual(self.app.small_categories([category]), set())
            self.assertIn("FORCE_INDEX", self.search(q)["sql"])
        self.app.category_sizes._items.clear()

    def test_event_and_product_type_together(self):
        FakeGemini.choice = "ski"
        d = self.search("women's jacket for skiing")
        self.assertEqual((d["understood"]["mode"], d["understood"]["event"]), ("Hybrid", "Ski trip"))
        self.assertEqual(d["rows"][0]["Name"], "Waterproof ski jacket")
        self.assertEqual({r["Category"] for r in d["rows"]},
                         {"Women > Outerwear & Coats", "Women > Blazers & Jackets"})

    def test_auto_uses_the_graph_only_for_known_shoppers(self):
        self.assertEqual(self.search("skinny jeans", user=1)["understood"]["mode"], "Hybrid + graph")
        self.assertEqual(self.search("skinny jeans", user=3)["understood"]["mode"], "Hybrid")
        self.assertEqual(self.search("skinny jeans")["understood"]["mode"], "Hybrid")

    def test_no_details(self):
        d = self.search("skinny jeans", details=False)
        self.assertTrue(d["rows"])
        self.assertNotIn("plan", d)

    def test_no_event_found(self):
        r = self.http.post("/api/search", json={"q": "leather belt", "mode": "event", "reader": "rules"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Examples", r.get_json()["error"])

    def test_personal_order(self):
        rows = self.search("women's jacket", "graph", user=1)["rows"]
        self.assertEqual({r["CategoryItems"] for r in rows if r["Category"] == "Women > Outerwear & Coats"}, {"1"})
        self.assertEqual({r["BrandItems"] for r in rows}, {"1"})

    def test_also_ordered(self):
        r = self.http.post("/api/also-ordered", json={"product": self.jacket, "details": True}).get_json()
        self.assertEqual([x["ProductId"] for x in r["rows"]], ["1", "2"])

    def test_many_searches_at_the_same_time_use_one_session(self):
        questions = ["red coat", "ski trip", "skinny jeans", "party outfit"] * 15
        with ThreadPoolExecutor(16) as pool:
            codes = list(pool.map(lambda q: self.app.app.test_client().post(
                "/api/search", json={"q": q, "mode": "auto", "reader": "rules", "user": 1}).status_code, questions))
        self.assertEqual(set(codes), {200})

    def test_new_session_when_the_old_one_is_gone(self):
        self.app.db._session = self.app.db._session.rsplit("/", 1)[0] + "/gone"
        self.assertTrue(self.search("skinny jeans")["rows"])

    def test_search_works_without_knowledge(self):
        class Broken:
            def query(self, *_):
                raise RuntimeError("no table")
        with self.assertLogs(level="ERROR"):
            facts = self.app.knowledge.Knowledge(Broken()).get()
        self.assertEqual(facts.events, {})


if __name__ == "__main__":
    unittest.main()
