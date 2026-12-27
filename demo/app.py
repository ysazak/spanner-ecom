"""Demo: text, vector, hybrid and graph search on Spanner, with the execution plan.

Google AI Commerce Search can find the products instead. Spanner always does the graph part.
"""
import os
import re
import time

import numpy as np
from flask import Flask, jsonify, request

import claude
import commerce
import decide
import intent
import knowledge
import plan
import search
from cache import TTLCache
from embedder import Embedder
from spanner import Spanner, SpannerError

app = Flask(__name__, static_folder="static", static_url_path="")
db, embedder = Spanner(), Embedder()
known = knowledge.Knowledge(db)
shoppers = TTLCache(seconds=300, size=100000)
category_sizes = TTLCache(seconds=3600, size=100000)


class BadInput(Exception):
    pass


@app.errorhandler(BadInput)
def bad_input(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(commerce.CommerceError)
@app.errorhandler(claude.ClaudeError)
def claude_error(e):
    return jsonify(error=str(e)), 502


@app.errorhandler(SpannerError)
def spanner_error(e):
    hint = " Your Google login may have expired." if e.status == 401 else ""
    return jsonify(error=f"Spanner error ({e.status}): {e}{hint}"), 502


def number(value, name, kind=float, low=0, high=1e9):
    if value in (None, ""):
        return None
    try:
        n = kind(value)
    except (TypeError, ValueError):
        raise BadInput(f"{name} must be a number.")
    if not low <= n <= high:
        raise BadInput(f"{name} must be between {low} and {high:g}.")
    return n


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 2)


def has_orders(user):
    """Reads one row at most, however many orders the shopper has."""
    return shoppers.get(user, lambda: bool(db.query(
        "SELECT 1 AS Found FROM Orders WHERE UserId = @user LIMIT 1",
        {"user": str(user)}, {"user": {"code": "INT64"}})[0]))


def small_categories(categories):
    """The categories that are faster to read without the vector index. Remembered for an hour."""
    def load(missing):
        rows, _ = db.query(search.SMALL_CATEGORIES, {"categories": missing},
                           {"categories": {"code": "ARRAY", "arrayElementType": {"code": "STRING"}}})
        return {r["CategoryId"]: r["Small"] for r in rows}
    return {c for c, small in category_sizes.get_many(categories, load).items() if small}


def mix(first, second, share):
    """A search vector between two meanings. share is the part of the second one."""
    v = np.asarray(first) + share * np.asarray(second)
    return [float(x) for x in v / np.linalg.norm(v)]


def run(mode, sql, params, types, details=True, google=False):
    """details=False skips the execution plan, which costs extra time. Real shops should use that."""
    if not details:
        return {"rows": db.query(sql, params, types)[0], "timing": []}
    start = time.perf_counter()
    rows, stats = db.query(sql, params, types, profile=True)
    request_ms = elapsed(start)
    shown = {k: f"[{len(v)} numbers: {v[0]:.4f}, {v[1]:.4f}, ...]" if k.startswith("vector") else v
             for k, v in params.items()}
    tree = plan.build_tree(stats)
    if not tree:
        raise SpannerError(500, "Spanner returned no execution plan.")
    (steps, overlap), numbers = plan.steps(tree, stats, mode, google), plan.summary(stats)
    spanner_ms = plan.to_ms(numbers["elapsed_time"])
    planning_ms = min(spanner_ms, plan.to_ms(numbers["query_plan_creation_time"]))
    timing = [
        {"title": "Send to Spanner and back", "ms": max(0, request_ms - spanner_ms), "where": "network"},
        {"title": "Make the query plan", "ms": planning_ms, "where": "spanner"},
        *({"title": s["title"], "ms": s["ms"], "where": "spanner", "key": s["key"]} for s in steps),
        {"title": "Other Spanner work, such as waiting", "where": "spanner",
         "ms": max(0, spanner_ms - planning_ms - sum(s["ms"] for s in steps) + overlap)},
    ]
    if overlap >= 0.1:
        timing.append({"title": "Steps that ran at the same time", "ms": -overlap, "where": "spanner"})
    return {"rows": rows, "sql": sql, "params": shown, "plan": tree, "reads": plan.reads(tree),
            "steps": steps, "stats": numbers, "plan_text": plan.as_text(tree), "timing": timing}


def finish(result, start, before=()):
    """Adds the app's own steps and the total time."""
    timing = [*before, *result["timing"]]
    total = elapsed(start)
    timing.append({"title": "Other app work", "where": "app",
                   "ms": max(0, total - sum(t["ms"] for t in timing))})
    for t in timing:
        t["ms"] = round(t["ms"], 2)
    return jsonify(result | {"timing": timing, "total_ms": total})


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/config")
def config():
    return jsonify(commerce=commerce.available(), gemini=decide.available(), claude=claude.available(), models=list(claude.MODELS.items()))


@app.post("/api/search")
def api_search():
    start = time.perf_counter()
    body = request.get_json()
    question = str(body.get("q") or "").strip()[:500]
    mode, reader = body.get("mode"), body.get("reader")
    if not question:
        raise BadInput("Type what you want to find.")
    if mode != "auto" and mode not in search.MODES:
        raise BadInput("Unknown search mode.")
    engine = body.get("engine") or "spanner"
    if engine not in ("spanner", "commerce") or (engine == "commerce" and not commerce.available()):
        raise BadInput("This search engine is not available.")
    filters = {"in_stock": bool(body.get("in_stock")), "department": body.get("department"),
               "min_price": None, "categories": [], "max_price": number(body.get("max_price"), "Max price")}
    user = number(body.get("user"), "Shopper ID", int, 1, 2**62)
    weight = number(body.get("weight"), "Graph weight", float, 0, 5)
    weight = 1.0 if weight is None else weight

    step, found, note, timing = time.perf_counter(), None, None, []
    if reader in claude.MODELS:
        try:
            found = claude.understand(question, reader).model_dump()
        except claude.ClaudeError as e:
            note = f"{e} The built-in rules were used."
    if found is None and reader != "off":
        found, reader = intent.read(question), "rules"
    if found:
        # A filter set by hand is stronger than one from the question.
        if not filters["department"] and found["department"] != "Any":
            filters["department"] = found["department"]
        if filters["max_price"] is None:
            filters["max_price"] = found["max_price"]
        filters["min_price"] = found["min_price"]
        filters["in_stock"] = filters["in_stock"] or bool(found.get("in_stock"))
        timing.append({"title": "Understand the question", "ms": elapsed(step), "where": "app"})
    meaning = found["meaning"] if found else question
    text_query = search.to_text_query(" ".join(found["keywords"]) if found else question)
    if not meaning or (mode in ("text", "hybrid", "graph") and not text_query):
        raise BadInput("Add at least one product word, for example: coat under 50 dollars.")

    orders = has_orders(user) if mode == "auto" and user is not None else None
    candidates, event, vector, decision, decided_by = [], None, None, None, "Rules"
    if found or mode != "text":
        step = time.perf_counter()
        facts = known.get()
        if found:
            words = found.get("product_types")
            filters["categories"] = knowledge.categories(
                facts, re.findall(r"\w+", meaning) if words is None else words)
        about = (found or {}).get("occasion") or knowledge.without_types(facts, meaning)
        vector, about_vector = embedder.embed([meaning, about])
        if found or mode == "event":
            candidates = knowledge.closest(facts, about_vector)
            event = knowledge.match(candidates)
        timing.append({"title": "Find the event and product type", "ms": elapsed(step), "where": "app"})
        decider = body.get("decider", "unsure")
        if mode in ("auto", "event") and event_question(decider, candidates):
            step = time.perf_counter()
            try:
                decision = decide.ask(meaning, candidates, bool(orders))
                if decision.event_probability >= decide.MIN_PROBABILITY:
                    event = facts.events.get(decision.event_id)
                    decided_by = f"Gemini, {decision.event_probability:.0%} sure"
                else:
                    decided_by = "Rules, because Gemini was not sure"
            except decide.DecisionError as e:
                decided_by = f"Rules. {e}"
            timing.append({"title": "Ask the decision model", "ms": elapsed(step), "where": "gemini"})
    if mode == "event" and not event:
        names = [e.name for e in known.get().events.values()][:10]
        if not names and known.error:
            raise known.error if isinstance(known.error, SpannerError) else SpannerError(
                500, f"The events could not be read. {type(known.error).__name__}: {known.error}")
        raise BadInput(f"No event found in your question. Examples: {', '.join(names)}." if names
                       else "No events are loaded. Run load_knowledge.py.")
    reason = None
    if mode == "auto":
        step = time.perf_counter()
        mode, reason = search.choose(event and event.name, bool(filters["categories"]), orders, weight,
                                     decision and decision.personal)
        timing.append({"title": "Decide if the graph is needed", "ms": elapsed(step), "where": "app"})
        if mode != "event" and not text_query:
            raise BadInput("Add at least one product word, for example: coat under 50 dollars.")

    exact, used_event, google = bool(body.get("exact")), None, None
    if mode == "event":
        needs = [n for n in event.needs if not filters["department"]
                 or n.category.startswith(filters["department"] + " > ")]
        used_event = event.name
    if mode == "event" or engine == "commerce":
        filters["categories"] = []  # The event or AI Commerce Search decides the categories.
    if engine == "commerce":
        # AI Commerce Search finds the products. Spanner adds the details and does the graph part.
        step = time.perf_counter()
        if mode == "event":
            requests, answers = commerce.ask_needs(needs, filters, body.get("visitor"), search.NEED_CANDIDATES)
            google = {"request": requests, "total": sum(a["total"] for a in answers), "corrected": None,
                      "expanded": False}
            query = search.build_commerce_event([a["ids"] for a in answers], user)
        else:
            # The graph can move products up, so it gets more than the page shows.
            size = search.CANDIDATES if mode == "graph" else commerce.RESULTS
            google = {"request": commerce.build(mode, meaning, filters, body.get("visitor"), size)}
            google |= commerce.ask(google["request"])
            query = (search.build_commerce(mode, google["ids"], user, weight) if mode == "graph"
                     else (commerce.DETAILS, {"ids": google["ids"]}, commerce.DETAILS_TYPES))
        timing.append({"title": "Search with AI Commerce Search", "ms": elapsed(step), "where": "commerce"})
    elif mode == "event":
        step = time.perf_counter()
        small = () if exact else small_categories([n.category for n in needs])
        timing.append({"title": "Choose index or direct reading", "ms": elapsed(step), "where": "app"})
        query = search.build_event([(n.category, mix(n.vector, vector, 0.3)) for n in needs],
                                   filters, user, exact, small)
    else:
        if event and vector is not None and mode != "text":
            # "Jacket for skiing": only jackets, but closer to what the event needs.
            need = next((n for n in event.needs if n.category.split(" > ")[1] in filters["categories"]
                         and n.category.startswith(filters["department"] or "")), None)
            if need:
                vector, used_event = mix(vector, need.vector, 0.7), event.name
                if text_query:  # Also look for the words of the need, such as waterproof and snow.
                    text_query = search.to_text_query(" ".join([*text_query.split(" OR "), need.text]))
        query = search.build(mode, text_query, None if mode == "text" else [float(x) for x in vector],
                             filters, user, weight, exact)
    result = run(mode, *query, details=bool(body.get("details")), google=bool(google))
    if mode == "event":
        result["rows"] = group(result["rows"], needs, 4 if filters["department"] else 2)
    understood = {"reader": claude.MODELS.get(reader, "Rules") if found else None, "note": note,
                  "meaning": meaning, "words": text_query.split(" OR ") if mode not in ("vector", "event") and not google else [],
                  "filters": filters, "mode": search.MODES[mode], "reason": reason, "event": used_event,
                  "decided_by": decided_by if reason else None, "engine": engine, "google": google}
    return finish(result | {"understood": understood}, start, timing)


def event_question(decider, candidates):
    """decider: rules, unsure (ask Gemini only for unclear questions) or always."""
    return (decide.available() and bool(candidates) and decider != "rules"
            and (decider == "always" or decide.unsure(candidates)))


def group(rows, needs, size):
    """Keeps the best products of each need, and adds the name of the need."""
    kept, count = [], {}
    for r in rows:
        i = int(r.pop("NeedIndex"))
        count[i] = count.get(i, 0) + 1
        if count[i] <= size:
            kept.append(r | {"Need": needs[i].title})
    return kept


@app.post("/api/also-ordered")
def api_also_ordered():
    start = time.perf_counter()
    product = number(request.get_json().get("product"), "Product ID", int, 1, 2**62)
    if product is None:
        raise BadInput("Product ID is missing.")
    return finish(run("related", search.ALSO_ORDERED, {"product": str(product)},
                      {"product": {"code": "INT64"}}, bool(request.get_json().get("details"))), start)


@app.post("/api/explain")
def api_explain():
    body = request.get_json()
    return jsonify(text=claude.explain(str(body.get("sql"))[:20000],
                                       str(body.get("plan_text"))[:60000], body.get("model")))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8080)), threaded=True)
