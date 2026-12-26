"""Writes the events and their needs into the graph. Replaces the old ones. Safe to run again."""
from embedder import Embedder
from events import EVENTS
from spanner import Spanner

rows = [[event, i, f"{department} > {category}", need, f"{department}'s {text}"]
        for event, (_, _, needs) in EVENTS.items()
        for i, (need, text, women, men) in enumerate(needs, 1)
        for department, category in (("Women", women), ("Men", men))]
vectors = Embedder().embed([r[4] for r in rows])
Spanner().commit([
    {"delete": {"table": "Events", "keySet": {"all": True}}},  # Also deletes the needs.
    {"insert": {"table": "Events", "columns": ["EventId", "Name"],
                "values": [[event, name] for event, (name, _, _) in EVENTS.items()]}},
    {"insert": {"table": "EventNeeds",
                "columns": ["EventId", "Position", "CategoryId", "Need", "SearchText", "Embedding"],
                "values": [[r[0], str(r[1]), *r[2:], [round(float(x), 6) for x in v]]
                           for r, v in zip(rows, vectors)]}}])
print(len(EVENTS), "events and", len(rows), "needs loaded")
