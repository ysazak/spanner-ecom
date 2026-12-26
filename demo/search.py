"""Builds the search SQL for each mode. All user input goes in as query parameters."""
import re

MODES = {"text": "Text", "vector": "Vector", "hybrid": "Hybrid", "graph": "Hybrid + graph",
         "event": "Shop by event"}
CANDIDATES = 100
NEED_CANDIDATES = 12  # Per need. More than shown, because owned products are removed later.
RESULTS = 20
IDS = {"code": "ARRAY", "arrayElementType": {"code": "INT64"}}
STOPWORDS = set("a an and any are at by can do for from i in is it me my need of on or some that "
                "the to under want with something looking find show women men".split())


def choose(event, has_product_type, orders, weight=1.0, personal=None):
    """Auto mode. Returns (mode, reason). Two separate decisions: event groups, personal order.

    personal: probability from the decision model that the shopper's taste matters, if it was asked.
    """
    if event and not has_product_type:
        return "event", f"The question is about an event ({event}) and names no product type."
    if orders is None:
        return "hybrid", "No shopper is given, so the graph has nothing personal to add."
    if not orders:
        return "hybrid", "This shopper has no orders, so the graph has nothing personal to add."
    if not weight:
        return "hybrid", "The graph weight is 0."
    if personal is not None and personal < 0.4:
        return "hybrid", "The request is exact, so the shopper's taste would not help."
    return "graph", "This shopper has past orders, so the graph can personalise the order."


def to_text_query(text):
    """Turns free text into 'word OR word', so a product can match without having every word."""
    words = [w for w in re.findall(r"\w+", text.lower().replace("'s", "")) if w not in STOPWORDS]
    return " OR ".join(dict.fromkeys(words))


def _filters(f, params, types):
    out = []
    if f.get("in_stock"):
        out.append("AvailableQuantity > 0")
    if f.get("department") in ("Women", "Men"):
        params["department"], types["department"] = f["department"] + " > ", {"code": "STRING"}
        out.append("STARTS_WITH(CategoryId, @department)")
    if f.get("categories"):
        params["categories"] = [f"{d} > {c}" for d in ("Women", "Men") for c in f["categories"]]
        types["categories"] = {"code": "ARRAY", "arrayElementType": {"code": "STRING"}}
        out.append("CategoryId IN UNNEST(@categories)")
    for key, op in (("min_price", ">="), ("max_price", "<=")):
        if f.get(key) is not None:
            params[key], types[key] = str(f[key]), {"code": "NUMERIC"}
            out.append(f"RetailPrice {op} @{key}")
    return "".join(f"\n        AND {c}" for c in out)


def _nearest(vector, exact):
    if exact:
        return "Products", f"COSINE_DISTANCE(Embedding, {vector})"
    return ("Products@{FORCE_INDEX=ProductEmbeddingIndex}",
            f"APPROX_COSINE_DISTANCE(Embedding, {vector},\n"
            "        options => JSON '{\"num_leaves_to_search\": 20}')")


def build(mode, text_query, vector, filters, user_id=None, weight=1.0, exact=False):
    params, types, branches = {}, {}, []
    where = _filters(filters, params, types)

    if mode != "vector":
        params["text"], types["text"] = text_query, {"code": "STRING"}
        branches.append(f"""    -- Text search: products whose name has the words
    SELECT ProductId, Pos + 1 AS TextPos, CAST(NULL AS INT64) AS VectorPos
    FROM UNNEST(ARRAY(
      SELECT ProductId FROM Products
      WHERE SEARCH(Name_Tokens, @text){where}
      ORDER BY SCORE(Name_Tokens, @text) DESC
      LIMIT {CANDIDATES})) AS ProductId WITH OFFSET AS Pos""")
    if mode != "text":
        params["vector"] = vector
        types["vector"] = {"code": "ARRAY", "arrayElementType": {"code": "FLOAT32"}}
        table, order = _nearest("@vector", exact)
        branches.append(f"""    -- Vector search: products with a similar meaning
    SELECT ProductId, CAST(NULL AS INT64) AS TextPos, Pos + 1 AS VectorPos
    FROM UNNEST(ARRAY(
      SELECT ProductId FROM {table}
      WHERE Embedding IS NOT NULL{where}
      ORDER BY {order}
      LIMIT {CANDIDATES})) AS ProductId WITH OFFSET AS Pos""")

    union = "\n    UNION ALL\n".join(branches)
    sql = f"""WITH candidates AS (
  -- Each list gives 1 / (60 + position). Products in both lists get both scores.
  SELECT ProductId, MAX(TextPos) AS TextPos, MAX(VectorPos) AS VectorPos,
         SUM(IFNULL(1 / (60 + TextPos), 0) + IFNULL(1 / (60 + VectorPos), 0)) AS SearchScore
  FROM (
{union}
  )
  GROUP BY ProductId
)"""
    return _ranked(sql, mode, params, types, user_id, weight)


def build_commerce(mode, ids, user_id=None, weight=1.0):
    """The same ranking for products that AI Commerce Search found, in its order."""
    params, types = {"ids": ids}, {"ids": IDS}
    # 2 / (60 + position), because the best product of a hybrid search also gets two scores.
    # So the graph weight means the same with both engines.
    sql = """WITH candidates AS (
  -- Products from AI Commerce Search
  SELECT id AS ProductId, CAST(NULL AS INT64) AS TextPos, CAST(NULL AS INT64) AS VectorPos,
         Pos + 1 AS CommercePos, 2 / (61 + Pos) AS SearchScore
  FROM UNNEST(@ids) AS id WITH OFFSET AS Pos
)"""
    return _ranked(sql, mode, params, types, user_id, weight, ", c.CommercePos")


def _ranked(sql, mode, params, types, user_id, weight, more_columns=""):
    columns = """p.ProductId, p.Name, b.Name AS Brand, p.CategoryId AS Category,
       p.RetailPrice AS Price, p.AvailableQuantity AS Stock,
       c.TextPos, c.VectorPos, c.SearchScore""" + more_columns
    joins = """FROM candidates c
JOIN Products p ON p.ProductId = c.ProductId
LEFT JOIN Brands b ON b.BrandId = p.BrandId"""
    if mode != "graph":
        return f"{sql}\nSELECT {columns}, c.SearchScore AS Score\n{joins}\n" \
               f"ORDER BY Score DESC, p.ProductId\nLIMIT {RESULTS}", params, types

    params["weight"], types["weight"] = weight, {"code": "FLOAT64"}
    params["user"] = None if user_id is None else str(user_id)
    types["user"] = {"code": "INT64"}
    return f"""{sql},
-- Graph: products this shopper ordered, read once. Brand and category are on the product.
history AS (
  SELECT * FROM GRAPH_TABLE(TheLookGraph
    MATCH (:User {{UserId: @user}})-[:Placed]->(:PurchaseOrder)-[:ContainsItem]->(p:Product)
    RETURN p.BrandId AS BrandId, p.CategoryId AS CategoryId)
),
shopper_brands AS (SELECT BrandId, COUNT(*) AS Items FROM history GROUP BY BrandId),
shopper_categories AS (SELECT CategoryId, COUNT(*) AS Items FROM history GROUP BY CategoryId)
SELECT {columns},
       IFNULL(sb.Items, 0) AS BrandItems, IFNULL(sc.Items, 0) AS CategoryItems,
       IFNULL(p.Buyers, 0) AS Buyers,
       c.SearchScore + @weight * (
         IF(sb.Items IS NULL, 0, 0.010) + IF(sc.Items IS NULL, 0, 0.005)
         + 0.0003 * LEAST(IFNULL(p.Buyers, 0), 10)) AS Score
{joins}
LEFT JOIN shopper_brands sb ON sb.BrandId = p.BrandId
LEFT JOIN shopper_categories sc ON sc.CategoryId = p.CategoryId
ORDER BY Score DESC, p.ProductId
LIMIT {RESULTS}""", params, types


# Up to this many products, reading a category directly is as fast as the vector index, and it
# misses nothing. Measured on Spanner: 826 products 21 ms (index 25), 2,363 products 54 ms (index 36).
SMALL_CATEGORY = 1000
# Reads at most SMALL_CATEGORY + 1 index rows per category, however large the category is.
SMALL_CATEGORIES = f"""SELECT c AS CategoryId, (SELECT COUNT(*) FROM (
    SELECT 1 FROM Products WHERE CategoryId = c LIMIT {SMALL_CATEGORY + 1})) <= {SMALL_CATEGORY} AS Small
FROM UNNEST(@categories) AS c"""


def build_event(needs, filters, user_id=None, exact=False, small=()):
    """One small vector search per need, so the time does not grow with the size of a category.

    needs: list of (category, vector). The result has the position of the need in this list.
    small: categories to read directly, without the vector index.
    """
    params, types, branches = {}, {}, []
    where = _filters({**filters, "department": None, "categories": None}, params, types)
    for i, (category, vector) in enumerate(needs):
        params |= {f"category{i}": category, f"vector{i}": vector}
        types |= {f"category{i}": {"code": "STRING"},
                  f"vector{i}": {"code": "ARRAY", "arrayElementType": {"code": "FLOAT32"}}}
        table, order = _nearest(f"@vector{i}", exact or category in small)
        branches.append(f"""  SELECT {i} AS NeedIndex, ProductId, Pos
  FROM UNNEST(ARRAY(
      SELECT ProductId FROM {table}
      WHERE Embedding IS NOT NULL
        AND CategoryId = @category{i}{where}
      ORDER BY {order}
      LIMIT {NEED_CANDIDATES})) AS ProductId WITH OFFSET AS Pos""")
    union = "\n  UNION ALL\n".join(branches)
    return _grouped(f"  -- One vector search for each need of the event\n{union}", params, types, user_id)


def build_commerce_event(ids_per_need, user_id=None):
    """The same grouping for products that AI Commerce Search found. One list of IDs per need."""
    params = {"ids": [i for ids in ids_per_need for i in ids],
              "needs": [str(n) for n, ids in enumerate(ids_per_need) for _ in ids]}
    return _grouped("""  -- Products from AI Commerce Search, one search for each need
  SELECT @needs[OFFSET(Pos)] AS NeedIndex, id AS ProductId, Pos
  FROM UNNEST(@ids) AS id WITH OFFSET AS Pos""", params, {"ids": IDS, "needs": IDS}, user_id)


def _grouped(candidates, params, types, user_id):
    params["user"], types["user"] = None if user_id is None else str(user_id), {"code": "INT64"}
    return f"""WITH candidates AS (
{candidates}
),
-- Graph: what this shopper already ordered
owned AS (
  SELECT * FROM GRAPH_TABLE(TheLookGraph
    MATCH (:User {{UserId: @user}})-[:Placed]->(:PurchaseOrder)-[:ContainsItem]->(p:Product)
    RETURN p.ProductId AS ProductId, COUNT(*) AS Items GROUP BY ProductId)
)
SELECT c.NeedIndex, p.ProductId, p.Name, b.Name AS Brand, p.CategoryId AS Category,
       p.RetailPrice AS Price, p.AvailableQuantity AS Stock, IFNULL(p.Buyers, 0) AS Buyers
FROM candidates c
JOIN Products p ON p.ProductId = c.ProductId
LEFT JOIN Brands b ON b.BrandId = p.BrandId
LEFT JOIN owned o ON o.ProductId = c.ProductId
WHERE o.ProductId IS NULL
ORDER BY c.NeedIndex, c.Pos""", params, types


ALSO_ORDERED = """SELECT * FROM GRAPH_TABLE(TheLookGraph
  MATCH (a:Product {ProductId: @product})<-[:ContainsItem]-(:PurchaseOrder)<-[:Placed]-(u:User)
        -[:Placed]->(:PurchaseOrder)-[:ContainsItem]->(x:Product)
  WHERE x.ProductId <> a.ProductId
  RETURN x.ProductId AS ProductId, x.Name AS Name, x.CategoryId AS Category,
         x.RetailPrice AS Price, COUNT(DISTINCT u.UserId) AS SharedShoppers
  GROUP BY ProductId, Name, Category, Price
)
ORDER BY SharedShoppers DESC, ProductId
LIMIT 20"""
