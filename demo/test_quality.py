"""How often the app finds the right event and product type for data/test_questions.json."""
import json
import re
import unittest
from pathlib import Path

try:
    import numpy as np
    from embedder import Embedder
except ImportError:
    np = None

DATA = Path(__file__).parent / "data"


def offline_facts(embedder):
    """The events and product words from the files, without Spanner."""
    import knowledge
    events = json.loads((DATA / "events.json").read_text())
    phrases = [(e["id"], p) for e in events for p in e["phrases"]]
    return knowledge.Snapshot({e["id"]: knowledge.Event(e["id"], e["name"], []) for e in events},
                              [e for e, _ in phrases], np.array(embedder.embed([p for _, p in phrases])),
                              json.loads((DATA / "product_types.json").read_text()))


@unittest.skipUnless(np, "Needs requirements.txt")
class QualityTest(unittest.TestCase):
    def test_questions(self):
        import intent
        import knowledge
        embedder = Embedder()
        facts = offline_facts(embedder)
        questions, wrong = json.loads((DATA / "test_questions.json").read_text()), []
        for q in questions:
            meaning = intent.read(q["q"])["meaning"]
            event = knowledge.match(knowledge.closest(
                facts, embedder.embed([knowledge.without_types(facts, meaning)])[0]))
            found = event and event.id, bool(knowledge.categories(facts, re.findall(r"\w+", meaning)))
            if found != (q["event"], q["type"]):
                wrong.append(f"{q['q']}: expected {q['event'], q['type']}, found {found}")
        print(f"\nRight: {len(questions) - len(wrong)} of {len(questions)}", *wrong, sep="\n  ")
        self.assertLessEqual(len(wrong), len(questions) * 0.1)


if __name__ == "__main__":
    unittest.main()
