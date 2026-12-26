"""Asks the Gemini decision model when the simple rules are unsure.

The model does not write text. It chooses between fixed answers and gives a probability for each.
If it is slow, unsure or not available, the search goes on with the rules.
"""
import logging
import os
import threading
import time
from collections import namedtuple

import requests

import google_login
from cache import TTLCache

MODEL = "gemini-decision-2"
LOCATION = os.environ.get("DECISION_LOCATION", "eu")  # eu, us, global, or off.
HOST = "aiplatform.googleapis.com" if LOCATION == "global" else f"aiplatform.{LOCATION}.rep.googleapis.com"
API = os.environ.get("DECISION_API") or "https://{}/v1beta1/projects/{}/locations/{}/decisions".format(
    HOST, os.environ.get("SPANNER_PROJECT", "project-573dc2c3-5486-4226-928"), LOCATION)
TIMEOUT = 1.0  # Seconds. A late answer is worse than the answer of the rules.
MIN_PROBABILITY = 0.6
# Between these similarities, the embedding alone is often wrong about the event.
UNSURE = (0.40, 0.70)
MIN_LEAD = 0.05  # The best two events are nearly equal, such as gym and yoga for "pilates".
MAX_FAILURES, PAUSE = 3, 30  # After 3 failures in a row, wait 30 seconds before the next call.

Decision = namedtuple("Decision", "event_id event_probability personal")
_http = requests.Session()
_http.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=64))
_answers = TTLCache(seconds=24 * 3600, size=100000)
_lock, _state = threading.Lock(), {"failures": 0, "until": 0}


class DecisionError(Exception):
    pass


def available():
    return LOCATION != "off"


def unsure(candidates):
    if not candidates or candidates[0][1] < UNSURE[0]:
        return False
    lead = candidates[0][1] - candidates[1][1] if len(candidates) > 1 else 1
    return candidates[0][1] < UNSURE[1] or lead < MIN_LEAD


def ask(question, candidates, ask_personal):
    """candidates: the closest events as (event, similarity). Returns a Decision.

    Only the closest events are sent, so the request stays small with thousands of events.
    """
    events = {e.id: e.name for e, _ in candidates}
    key = " ".join(question.lower().split()), tuple(sorted(events)), ask_personal
    return _answers.get(key, lambda: _ask(question, events, ask_personal))


def _ask(question, events, ask_personal):
    questions = {"event": {
        "type": "choice",
        "instructions": "Which event, sport or occasion is this clothing shopper buying for? Choose "
                        "none if the shopper only describes a product, a colour or a season.",
        "criteria": {**events, "none": "No event, sport or occasion from this list"}}}
    if ask_personal:
        questions["personal"] = {
            "type": "noul",
            "instructions": "Would the shopper's favourite brands and categories help to order the results?",
            "criteria": {"true_description": "The request is open, so personal taste matters",
                         "false_description": "The request names an exact brand, model or product"}}
    with _lock:
        if time.monotonic() < _state["until"]:
            raise DecisionError("Gemini had several errors, so the app waits before it asks again.")
    try:
        r = _http.post(API, headers=google_login.headers(name_project=True), timeout=TIMEOUT, json={
            "model": MODEL, "input": [{"type": "text", "text": question}], "questions": questions})
        if not r.ok:
            raise DecisionError(f"Gemini returned an error ({r.status_code}).")
        answers = r.json().get("answers") or {}
        if "event" not in answers:  # Blocked by a safety filter, for example.
            raise DecisionError("Gemini gave no answer.")
        event = answers["event"]
        personal = answers.get("personal", {}).get("noul")
        result = Decision(None if event["choice"] == "none" else event["choice"],
                          float(event["probabilities"][event["choice"]]),
                          None if personal is None else float(personal))
        if result.event_id and result.event_id not in events:
            raise DecisionError("Gemini chose an unknown event.")
    except Exception as e:
        with _lock:
            _state["failures"] += 1
            if _state["failures"] >= MAX_FAILURES:
                _state.update(failures=0, until=time.monotonic() + PAUSE)
        logging.warning("Decision model: %s", e)
        if isinstance(e, DecisionError):
            raise
        raise DecisionError("Gemini was too slow." if isinstance(e, requests.Timeout)
                            else "Gemini could not be reached.")
    with _lock:
        _state["failures"] = 0
    return result
