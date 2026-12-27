"""Events and product words from Spanner, kept in memory because they are small and change rarely.

Each app copy reads them again every few minutes, so a search needs no extra database call.
"""
import logging
import re
import threading
import time
from collections import namedtuple

import numpy as np

REFRESH_SECONDS, RETRY_SECONDS = 300, 30
# Lowest similarity for an event. Chosen with data/test_questions.json; see test_quality.py.
MIN_SIMILARITY = 0.55

Need = namedtuple("Need", "position title category text vector")
Event = namedtuple("Event", "id name needs")
Snapshot = namedtuple("Snapshot", "events phrase_events phrase_vectors types")
EMPTY = Snapshot({}, [], None, {})


def load(db):
    needs, _ = db.query("""
        SELECT * FROM GRAPH_TABLE(TheLookGraph
          MATCH (e:Event)-[n:Needs]->(k:Category)
          RETURN e.EventId AS EventId, e.Name AS Name, n.Position AS Position, n.Need AS Need,
                 k.CategoryId AS CategoryId, n.SearchText AS SearchText, n.Embedding AS Embedding)
        ORDER BY EventId, Position, CategoryId DESC""")
    phrases, _ = db.query("SELECT EventId, Embedding FROM EventPhrases")
    types, _ = db.query("SELECT Word, CategoryNames FROM ProductTypes")
    events = {}
    for r in needs:
        events.setdefault(r["EventId"], Event(r["EventId"], r["Name"], [])).needs.append(
            Need(int(r["Position"]), r["Need"], r["CategoryId"], r["SearchText"], np.array(r["Embedding"], np.float32)))
    phrases = [p for p in phrases if p["EventId"] in events]
    return Snapshot(events, [p["EventId"] for p in phrases],
                    np.array([p["Embedding"] for p in phrases], np.float32) if phrases else None,
                    {t["Word"]: t["CategoryNames"] for t in types})


def closest(snapshot, vector, size=8):
    """The events with the closest phrases, as (event, similarity), best first."""
    if snapshot.phrase_vectors is None:
        return []
    scores, best = snapshot.phrase_vectors @ vector, {}
    for i in np.argsort(-scores):
        best.setdefault(snapshot.phrase_events[i], float(scores[i]))
        if len(best) == size:
            break
    return [(snapshot.events[e], score) for e, score in best.items()]


def match(candidates):
    """The closest event, or None if it is not close enough."""
    return candidates[0][0] if candidates and candidates[0][1] >= MIN_SIMILARITY else None


def categories(snapshot, words):
    """All categories for the product words, without repeats."""
    return list(dict.fromkeys(c for w in words for c in snapshot.types.get(w.lower(), [])))


def without_types(snapshot, text):
    """'jacket for skiing' -> 'for skiing', so that the product word does not hide the event."""
    rest = " ".join(w for w in text.split() if re.sub(r"\W", "", w.lower()) not in snapshot.types)
    return rest or text


class Knowledge:
    def __init__(self, db):
        self._db, self._lock = db, threading.Lock()
        self._snapshot, self._next = EMPTY, 0
        self.error = None  # Why the last read failed, to show it on the page.

    def get(self):
        # One request reads the data again. The others go on with the old data, except at the start.
        if time.monotonic() >= self._next and self._lock.acquire(blocking=self._next == 0):
            try:
                if time.monotonic() >= self._next:
                    self._snapshot, wait = load(self._db), REFRESH_SECONDS
                    self._next, self.error = time.monotonic() + wait, None
            except Exception as e:  # Search must still work without events.
                self.error = e
                logging.exception("Could not read events and product words")
                self._next = time.monotonic() + RETRY_SECONDS
            finally:
                self._lock.release()
        return self._snapshot
