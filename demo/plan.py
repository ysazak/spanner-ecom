"""Turns Spanner's execution plan into a simple tree."""

GRAPH_TABLES = ("Orders", "OrderItems")
# Steps shown by default, next to every read of a real table or index.
MAIN_STEPS = ("Hash Join", "Merge Join", "Push Broadcast Hash Join", "Aggregate", "Sort",
              "Sort Limit", "Union All", "TVF", "Distributed Cross Apply")


def _ms(stat):
    if not stat or "total" not in stat:
        return None
    factor = {"secs": 1000, "msecs": 1, "usecs": 0.001}.get(stat.get("unit"), 1)
    return round(float(stat["total"]) * factor, 2)


def _kind(target):
    if target == "ProductNameIndex":
        return "text"
    if target.startswith("ProductEmbeddingIndex"):
        return "vector"
    if any(target == t or target.startswith(f"IDX_{t}_") for t in GRAPH_TABLES):
        return "graph"
    return "table"


def build_tree(stats):
    nodes = stats.get("queryPlan", {}).get("planNodes", [])
    if not nodes:
        return None

    def children(i):
        found = []
        for link in nodes[i].get("childLinks", []):
            j = link.get("childIndex", 0)
            if nodes[j].get("kind") == "RELATIONAL":
                found.append((link.get("type", ""), j))
            else:
                found += children(j)  # Subqueries sit below scalar nodes.
        return found

    def conditions(i):
        return [f"{link['type']}: {text}" for link in nodes[i].get("childLinks", [])
                if link.get("type", "").endswith(("Condition", "Predicate"))
                and (text := nodes[link["childIndex"]].get("shortRepresentation", {})
                     .get("description"))]

    visited = set()  # A plan can link to the same step more than once. Count it once.

    def visit(i, link):
        visited.add(i)
        n = nodes[i]
        meta, run = n.get("metadata", {}), n.get("executionStats", {})
        target = meta.get("scan_target", "")
        real_scan = bool(target) and not target.startswith("$")
        rows = run.get("rows", {}).get("total")
        return {
            "name": n["displayName"], "link": link, "target": target if real_scan else "",
            "kind": _kind(target) if real_scan else "",
            "detail": ", ".join(str(meta[k]) for k in ("call_type", "iterator_type", "join_type",
                                                       "scan_type", "spool_name") if k in meta),
            "conditions": conditions(i),
            "rows": None if rows is None else int(rows),
            "ms": _ms(run.get("latency")), "cpu_ms": _ms(run.get("cpu_time")),
            "runs": int(run.get("execution_summary", {}).get("num_executions", 0)) or None,
            "main": real_scan or (bool(run) and n["displayName"] in MAIN_STEPS),
            "children": [visit(j, t) for t, j in children(i) if j not in visited],
        }

    return visit(0, "")


def reads(tree):
    """All reads of real tables and indexes, added up per table or index."""
    found = {}

    def walk(n):
        if n["target"]:
            r = found.setdefault(n["target"], {"target": n["target"], "kind": n["kind"],
                                               "rows": 0, "runs": 0, "ms": 0})
            for k in ("rows", "runs", "ms"):
                r[k] = round(r[k] + (n[k] or 0), 2)
        for c in n["children"]:
            walk(c)

    walk(tree)
    return sorted(found.values(), key=lambda r: -r["ms"])


def steps(tree, stats, mode, commerce=False):
    """Returns the query as a few plain steps, and how many ms ran at the same time.

    Sum of the steps - overlap = run time of the query.
    """
    ms, seen, out_rows = {}, {}, {}

    def kinds(n):
        return ({n["kind"]} - {""}).union(*(kinds(c) for c in n["children"]))

    def has_unnest(n):
        return n["name"] == "Array Unnest" or any(has_unnest(c) for c in n["children"])

    def add(key, n):
        ms[key] = ms.get(key, 0) + (n["ms"] or 0)
        seen.setdefault(key, []).extend(reads(n))
        out_rows[key] = out_rows.get(key, 0) + (n["rows"] or 0)

    def walk(n):
        if n["name"] == "TVF":
            add("words", n)
        elif n["name"] == "Array Unnest" and not commerce:  # Each search is one ordered array in the SQL.
            add("text" if "text" in kinds(n) else "vector", n)
        elif n["name"] == "Aggregate" and "graph" in kinds(n) and not has_unnest(n):
            add("graph", n)
        else:
            if n["name"] == "Aggregate" and has_unnest(n) and "merge" not in out_rows:
                out_rows["merge"], ms["merge"] = n["rows"], n["ms"] or 0
            for c in n["children"]:
                walk(c)

    walk(tree)
    if "merge" in ms:
        ms["merge"] = max(0, ms["merge"] - ms.get("text", 0) - ms.get("vector", 0))
    run_ms = tree["ms"] or sum(c["ms"] or 0 for c in tree["children"])
    rest = run_ms - sum(ms.values())
    ms["rank"], overlap = max(0, rest), max(0, -rest)
    taken = {r["target"] for key in ("text", "vector", "graph") for r in seen.get(key, [])}
    seen["rank"] = [r for r in reads(tree) if r["target"] not in taken or
                    (r["kind"] == "table" and "graph" in kinds(tree))]
    out_rows["rank"] = int(stats.get("queryStats", {}).get("rows_returned") or 0)
    related = mode == "related"
    texts = {
        "words": ("Prepare the search words", "Spanner converts your words for the text index."),
        "text": ("Text search", "Finds products with your words in the name and keeps the best 100."),
        "vector": ("Vector search", "Finds products with a similar meaning and keeps the best 100."),
        "merge": ("Combine the results", "Puts the lists together. A product in both lists gets both scores."),
        "graph": ("Graph lookup", "Follows links from the product to its shoppers, and to their other orders."
                  if related else "Follows links to find what this shopper ordered before."),
        "rank": ("Sort the results" if related else "Rank and add details",
                 "Sorts by shared shoppers." if related
                 else "Calculates the final score, adds brand and price, and keeps the best 20."),
    }
    if mode == "event":
        texts["vector"] = ("Vector search for each need", "Finds the closest products for every need of the event.")
        texts["rank"] = ("Group and add details", "Removes products the shopper has, and adds brand and price.")
    if commerce and mode not in ("graph", "event"):
        texts["rank"] = ("Read the product details", "AI Commerce Search returns only product IDs. Spanner adds name, brand and price.")
    if mode in ("text", "vector"):
        texts["merge"] = ("Score the results", "Gives each product a score from its position.")
    result = [{"key": k, "title": t, "text": d, "ms": round(ms[k], 2), "rows_out": out_rows.get(k),
             "targets": [{"name": n, "kind": _kind(n)}
                         for n in dict.fromkeys(r["target"] for r in seen.get(k, []))],
             "rows_read": sum(r["rows"] for r in seen.get(k, [])) if k in ("text", "vector", "graph") else None}
            for k, (t, d) in texts.items() if k in ms]
    return result, round(overlap, 2)


def to_ms(value):
    """'12.3 msecs' -> 12.3"""
    if not value or " " not in str(value):
        return 0.0
    number, unit = str(value).split()
    return _ms({"total": number, "unit": unit})


def summary(stats):
    q = stats.get("queryStats", {})
    return {k: q.get(k) for k in ("elapsed_time", "cpu_time", "rows_scanned", "rows_returned",
                                  "query_plan_creation_time", "optimizer_version")}


def as_text(tree):
    """Short text version of the plan, for Claude."""
    lines = []

    def walk(n, depth):
        if n["main"]:
            target = f" [{n['target']}]" if n["target"] else ""
            lines.append(f"{'  ' * depth}{n['name']}{target} {n['detail']} "
                         f"rows={n['rows']} ms={n['ms']} runs={n['runs']}")
            depth += 1
        for c in n["children"]:
            walk(c, depth)

    walk(tree, 0)
    return "\n".join(lines)
