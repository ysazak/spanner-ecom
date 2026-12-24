"""Demo: text, vector, hybrid and graph search on Spanner, with the execution plan."""
import os
import time

from flask import Flask, jsonify, request

import claude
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


def run(sql, params, types):
    start = time.perf_counter()
    rows, stats = db.query(sql, params, types, profile=True)
    shown = {k: f"[{len(v)} numbers: {v[0]:.4f}, {v[1]:.4f}, ...]" if isinstance(v, list) else v
             for k, v in params.items()}
    tree = plan.build_tree(stats)
    return {"rows": rows, "sql": sql, "params": shown, "plan": tree, "reads": plan.reads(tree) if tree else [],
            "stats": plan.summary(stats),
            "plan_text": plan.as_text(tree) if tree else "",
            "request_ms": round((time.perf_counter() - start) * 1000)}


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/config")
def config():
    return jsonify(claude=claude.available(), models=list(claude.MODELS.items()))


@app.post("/api/search")
def api_search():
    body = request.get_json()
    question = str(body.get("q") or "").strip()[:500]
    mode = body.get("mode")
    if not question:
        raise BadInput("Type what you want to find.")
    if mode not in search.MODES:
        raise BadInput("Unknown search mode.")
    filters = {"in_stock": bool(body.get("in_stock")), "department": body.get("department"),
               "min_price": None, "max_price": number(body.get("max_price"), "Max price")}
    user = number(body.get("user"), "Shopper ID", int, 1, 2**62)
    weight = number(body.get("weight"), "Graph weight", float, 0, 5)
    meaning, text_query, intent, claude_ms = question, search.to_text_query(question), None, None

    if body.get("claude"):
        start = time.perf_counter()
        found = claude.understand(question, body.get("model"))
        claude_ms = round((time.perf_counter() - start) * 1000)
        intent = found.model_dump()
        meaning = found.meaning or meaning
        text_query = search.to_text_query(" ".join(found.keywords)) or text_query
        if not filters["department"] and found.department != "Any":
            filters["department"] = found.department
        if filters["max_price"] is None:
            filters["max_price"] = found.max_price
        filters["min_price"] = found.min_price

    if mode != "vector" and not text_query:
        raise BadInput("Type at least one product word.")
    start = time.perf_counter()
    vector = [float(x) for x in embedder.embed([meaning])[0]] if mode != "text" else None
    embed_ms = round((time.perf_counter() - start) * 1000, 1) if vector else None
    result = run(*search.build(mode, text_query, vector, filters, user,
                               1.0 if weight is None else weight, bool(body.get("exact"))))
    return jsonify(result | {"intent": intent, "claude_ms": claude_ms, "embed_ms": embed_ms})


@app.post("/api/also-ordered")
def api_also_ordered():
    product = number(request.get_json().get("product"), "Product ID", int, 1, 2**62)
    if product is None:
        raise BadInput("Product ID is missing.")
    return jsonify(run(search.ALSO_ORDERED, {"product": str(product)},
                       {"product": {"code": "INT64"}}))


@app.post("/api/explain")
def api_explain():
    body = request.get_json()
    return jsonify(text=claude.explain(str(body.get("sql"))[:20000],
                                       str(body.get("plan_text"))[:60000], body.get("model")))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8080)), threaded=True)
