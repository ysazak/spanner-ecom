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

    def visit(i, link):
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
            "children": [visit(j, t) for t, j in children(i)],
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
