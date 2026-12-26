"""Loads data/events.json and data/product_types.json into Spanner. Replaces the old data."""
import json
from pathlib import Path

from embedder import Embedder
from spanner import Spanner

DATA = Path(__file__).parent / "data"


def mutations(embedder):
    events = json.loads((DATA / "events.json").read_text())
    types = json.loads((DATA / "product_types.json").read_text())
    phrases = [(e["id"], p) for e in events for p in e["phrases"]]
    needs = [(e["id"], str(i), f"{department} > {n[department.lower()]}", n["need"],
              f"{department}'s {n['text']}")
             for e in events for i, n in enumerate(e["needs"], 1) for department in ("Women", "Men")]
    vectors = [[round(float(x), 6) for x in v]
               for v in embedder.embed([p for _, p in phrases] + [n[4] for n in needs])]

    def insert(table, columns, values):
        return {"insert": {"table": table, "columns": columns, "values": values}}

    return [
        {"delete": {"table": "Events", "keySet": {"all": True}}},  # Also deletes phrases and needs.
        {"delete": {"table": "ProductTypes", "keySet": {"all": True}}},
        insert("Events", ["EventId", "Name"], [[e["id"], e["name"]] for e in events]),
        insert("EventPhrases", ["EventId", "Phrase", "Embedding"],
               [[*p, v] for p, v in zip(phrases, vectors)]),
        insert("EventNeeds", ["EventId", "Position", "CategoryId", "Need", "SearchText", "Embedding"],
               [[*n, v] for n, v in zip(needs, vectors[len(phrases):])]),
        insert("ProductTypes", ["Word", "CategoryNames"], [[w, c] for w, c in types.items()])]


if __name__ == "__main__":
    Spanner().commit(mutations(Embedder()))  # One transaction: searches never see half of the data.
    print("Events and product words loaded")
