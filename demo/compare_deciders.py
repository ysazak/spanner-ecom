"""Compares rules, rules + Gemini when unsure, and always Gemini on data/test_questions.json.

Needs Google sign-in. Makes one paid Gemini call per question.
"""
import json
import statistics
import time
from pathlib import Path

import decide
import intent
import knowledge
from embedder import Embedder
from test_quality import offline_facts

questions = json.loads((Path(__file__).parent / "data" / "test_questions.json").read_text())
embedder = Embedder()
facts, right, times, asked = offline_facts(embedder), {"rules": 0, "unsure": 0, "always": 0}, [], 0
decide.TIMEOUT = 5
for q in questions:
    meaning = intent.read(q["q"])["meaning"]
    near = knowledge.closest(facts, embedder.embed([knowledge.without_types(facts, meaning)])[0])
    rules = knowledge.match(near)
    rules = rules and rules.id
    start = time.perf_counter()
    try:
        d = decide.ask(meaning, near, False)
    except decide.DecisionError as e:
        raise SystemExit(f"Stopped at '{q['q']}': {e}")
    times.append((time.perf_counter() - start) * 1000)
    gemini = d.event_id if d.event_probability >= decide.MIN_PROBABILITY else rules
    unsure = decide.unsure(near)
    asked += unsure
    for name, answer in (("rules", rules), ("unsure", gemini if unsure else rules), ("always", gemini)):
        right[name] += answer == q["event"]
    if gemini != q["event"] or rules != q["event"]:
        print(f"{q['q']}: expected {q['event']}, rules {rules}, Gemini {gemini} ({d.event_probability:.2f})")
print(f"\nRight event, of {len(questions)}: {right}")
print(f"Unsure, so Gemini is asked: {asked}. Gemini time: middle {statistics.median(times):.0f} ms, "
      f"slowest {max(times):.0f} ms")
