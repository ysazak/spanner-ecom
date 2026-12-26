"""Tests the real SQL and the whole app on the Spanner emulator. Skipped without the emulator:

docker run -d -p 9020:9020 gcr.io/cloud-spanner-emulator/emulator
SPANNER_API=http://localhost:9020/v1/ python -m unittest
"""
import json
import os
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LOCAL = os.environ.get("SPANNER_API", "").startswith(("http://localhost", "http://127.0.0.1"))
ROOT = Path(__file__).parent
NAMES = {"Outerwear & Coats": ["Waterproof ski jacket", "Red wool winter coat", "Denim jacket"],
         "Sleep & Lounge": ["Thermal base layer", "Cotton pajama set"], "Sweaters": ["Wool sweater"],
         "Underwear": ["Thermal long underwear"], "Accessories": ["Warm winter gloves", "Leather belt"],
         "Socks": ["Ski socks"], "Socks & Hosiery": ["Ski socks", "Sheer tights"],
         "Jeans": ["Skinny jeans"], "Dresses": ["Summer dress", "Formal wedding dress"]}


@unittest.skipUnless(LOCAL, "Set SPANNER_API to a local emulator")
class SpannerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.update(SPANNER_PROJECT="test", SPANNER_INSTANCE="test", SPANNER_ACCESS_TOKEN="emulator",
                          SPANNER_DATABASE=f"t{os.getpid()}")
        import app
        import load_knowledge
        import load_popularity
        import spanner
        cls.app, http = app, app.db._http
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
        d = self.search("what do I need for a ski trip, women under 50 dollars")
        self.assertEqual((d["understood"]["mode"], d["understood"]["event"]), ("Shop by event", "Ski trip"))
        self.assertEqual(list(dict.fromkeys(r["Need"] for r in d["rows"])),
                         ["Warm jacket", "Base layer", "Fleece or sweater", "Gloves, hat or scarf", "Warm socks"])
        self.assertEqual(d["rows"][0]["ProductId"], self.jacket)
        self.assertTrue(all(r["Price"] == "20" and r["Category"].startswith("Women") for r in d["rows"]))
        owned = self.search("what do I need for a ski trip, women under 50 dollars", user=1)["rows"]
        self.assertNotIn(self.jacket, [r["ProductId"] for r in owned])

    def test_event_and_product_type_together(self):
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
