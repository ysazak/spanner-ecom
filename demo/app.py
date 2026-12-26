"""Demo: text, vector, hybrid and graph search on Spanner, with the execution plan."""
import os
import time
from functools import lru_cache

from flask import Flask, jsonify, request

import claude
import events
import intent
import plan
import search
from embedder import Embedder
from spanner import Spanner, SpannerError

app = Flask(__name__, static_folder="static", static_url_path="")
db, embedder = Spanner(), Embedder()


class BadInput(Exception):
    pass


@app.errorhandler(BadInput)
def bad_input(e):
    return jsonify(error=str(e)), 400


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


@lru_cache(maxsize=10000)
def order_count(user):
    """Remembered while the app runs, because the demo orders do not change."""
    rows, _ = db.query("SELECT COUNT(*) AS n FROM Orders WHERE UserId = @user",
                       {"user": str(user)}, {"user": {"code": "INT64"}})
    return int(rows[0]["n"])


def run(mode, sql, params, types):
    start = time.perf_counter()
    rows, stats = db.query(sql, params, types, profile=True)
    request_ms = elapsed(start)
    shown = {k: f"[{len(v)} numbers: {v[0]:.4f}, {v[1]:.4f}, ...]" if k == "vector" else v
             for k, v in params.items()}
    tree = plan.build_tree(stats)
    if not tree:
        raise SpannerError(500, "Spanner returned no execution plan.")
    (steps, overlap), numbers = plan.steps(tree, stats, mode), plan.summary(stats)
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
    return jsonify(claude=claude.available(), models=list(claude.MODELS.items()))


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
        filters["categories"] = found["categories"]
        filters["in_stock"] = filters["in_stock"] or bool(found.get("in_stock"))
        timing.append({"title": "Understand the question", "ms": elapsed(step), "where": "app"})
    meaning = found["meaning"] if found else question
    text_query = search.to_text_query(" ".join(found["keywords"]) if found else question)
    if not meaning or (mode != "vector" and not text_query):
        raise BadInput("Add at least one product word, for example: coat under 50 dollars.")

    event = found["event"] if found else events.find(question)
    if mode == "event" and not event:
        names = ", ".join(name for name, _, _ in events.EVENTS.values())
        raise BadInput(f"Name an event in your question. The demo knows: {names}.")
    reason = None
    if mode == "auto":
        step = time.perf_counter()
        orders = None if user is None else order_count(user)
        mode, reason = search.choose(event, filters["categories"], orders, weight)
        timing.append({"title": "Decide if the graph is needed", "ms": elapsed(step), "where": "app"})

    vector = None
    if mode != "text":
        step = time.perf_counter()
        vector = [float(x) for x in embedder.embed([meaning])[0]]
        timing.append({"title": "Create the embedding", "ms": elapsed(step), "where": "app"})
    if mode == "event":
        filters["categories"] = []  # The graph chooses the categories.
        query = search.build_event(event, vector, filters, user)
    else:
        query = search.build(mode, text_query, vector, filters, user, weight, bool(body.get("exact")))
    result = run(mode, *query)
    understood = {"reader": claude.MODELS.get(reader, "Rules") if found else None, "note": note,
                  "meaning": meaning, "words": text_query.split(" OR ") if mode not in ("vector", "event") else [],
                  "filters": filters, "mode": search.MODES[mode], "reason": reason,
                  "event": events.EVENTS[event][0] if mode == "event" else None}
    return finish(result | {"understood": understood}, start, timing)


@app.post("/api/also-ordered")
def api_also_ordered():
    start = time.perf_counter()
    product = number(request.get_json().get("product"), "Product ID", int, 1, 2**62)
    if product is None:
        raise BadInput("Product ID is missing.")
    return finish(run("related", search.ALSO_ORDERED, {"product": str(product)},
                      {"product": {"code": "INT64"}}), start)


@app.post("/api/explain")
def api_explain():
    body = request.get_json()
    return jsonify(text=claude.explain(str(body.get("sql"))[:20000],
                                       str(body.get("plan_text"))[:60000], body.get("model")))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8080)), threaded=True)
