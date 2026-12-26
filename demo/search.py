"""Builds the search SQL for each mode. All user input goes in as query parameters."""
import re

MODES = {"text": "Text", "vector": "Vector", "hybrid": "Hybrid", "graph": "Hybrid + graph",
         "event": "Shop by event"}
CANDIDATES = 100
RESULTS = 20
STOPWORDS = set("a an and any are at by can do for from i in is it me my need of on or some that "
                "the to under want with something looking find show".split())


def choose(event, categories, orders, weight=1.0):
    """Auto mode: decides if the graph is worth its time. Returns (mode, reason)."""
    if event and not categories:
        return "event", "The question names an event, not one product type. The graph knows what the event needs."
    why = "The question names one product type, so this is a normal search. " if event else ""
    if orders is None:
        return "hybrid", why + "No shopper is given, so the graph has nothing personal to add."
    if not orders:
        return "hybrid", why + "This shopper has no orders, so the graph has nothing personal to add."
    if not weight:
        return "hybrid", why + "The graph weight is 0."
    return "graph", why + f"This shopper has {orders} past order{'s' if orders > 1 else ''}, so the graph can personalise the order."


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
        if exact:
            table, order = "Products", "COSINE_DISTANCE(Embedding, @vector)"
        else:
            table = "Products@{FORCE_INDEX=ProductEmbeddingIndex}"
            order = ("APPROX_COSINE_DISTANCE(Embedding, @vector,\n"
                     "        options => JSON '{\"num_leaves_to_search\": 20}')")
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
    columns = """p.ProductId, p.Name, b.Name AS Brand, p.CategoryId AS Category,
       p.RetailPrice AS Price, p.AvailableQuantity AS Stock,
       c.TextPos, c.VectorPos, c.SearchScore"""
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
-- Graph: brands this shopper ordered
shopper_brands AS (
  SELECT * FROM GRAPH_TABLE(TheLookGraph
    MATCH (:User {{UserId: @user}})-[:Placed]->(:PurchaseOrder)
          -[:ContainsItem]->(:Product)-[:MadeBy]->(b:Brand)
    RETURN b.BrandId AS BrandId, COUNT(*) AS Items GROUP BY BrandId)
),
-- Graph: categories this shopper ordered
shopper_categories AS (
  SELECT * FROM GRAPH_TABLE(TheLookGraph
    MATCH (:User {{UserId: @user}})-[:Placed]->(:PurchaseOrder)
          -[:ContainsItem]->(:Product)-[:InCategory]->(k:Category)
    RETURN k.CategoryId AS CategoryId, COUNT(*) AS Items GROUP BY CategoryId)
),
-- Graph: how many shoppers bought and kept each candidate
popularity AS (
  SELECT g.ProductId, COUNT(DISTINCT g.Buyer) AS Buyers
  FROM candidates c
  JOIN GRAPH_TABLE(TheLookGraph
    MATCH (p:Product)<-[:ContainsItem]-(o:PurchaseOrder)<-[:Placed]-(u:User)
    WHERE o.Status NOT IN ('Cancelled', 'Returned')
    RETURN p.ProductId AS ProductId, u.UserId AS Buyer) g ON g.ProductId = c.ProductId
  GROUP BY g.ProductId
)
SELECT {columns},
       IFNULL(sb.Items, 0) AS BrandItems, IFNULL(sc.Items, 0) AS CategoryItems,
       IFNULL(pop.Buyers, 0) AS Buyers,
       c.SearchScore + @weight * (
         IF(sb.Items IS NULL, 0, 0.010) + IF(sc.Items IS NULL, 0, 0.005)
         + 0.0003 * LEAST(IFNULL(pop.Buyers, 0), 10)) AS Score
{joins}
LEFT JOIN shopper_brands sb ON sb.BrandId = p.BrandId
LEFT JOIN shopper_categories sc ON sc.CategoryId = p.CategoryId
LEFT JOIN popularity pop ON pop.ProductId = p.ProductId
ORDER BY Score DESC, p.ProductId
LIMIT {RESULTS}""", params, types


def build_event(event, vector, filters, user_id=None):
    params, types = {}, {}
    where = _filters(filters, params, types)
    params |= {"event": event, "vector": vector, "user": None if user_id is None else str(user_id),
               "per_need": "4" if "department" in params else "2"}
    types |= {"event": {"code": "STRING"}, "user": {"code": "INT64"}, "per_need": {"code": "INT64"},
              "vector": {"code": "ARRAY", "arrayElementType": {"code": "FLOAT32"}}}
    department = "\n    WHERE STARTS_WITH(k.CategoryId, @department)" if "department" in params else ""
    return f"""WITH needs AS (
  -- Graph: what the event needs
  SELECT * FROM GRAPH_TABLE(TheLookGraph
    MATCH (:Event {{EventId: @event}})-[n:Needs]->(k:Category){department}
    RETURN n.Position AS Position, n.Need AS Need, n.Embedding AS NeedVector,
           k.CategoryId AS NeedCategory)
),
-- Graph: what this shopper already ordered
owned AS (
  SELECT * FROM GRAPH_TABLE(TheLookGraph
    MATCH (:User {{UserId: @user}})-[:Placed]->(:PurchaseOrder)-[:ContainsItem]->(p:Product)
    RETURN DISTINCT p.ProductId AS ProductId)
)
SELECT n.Need, p.ProductId, p.Name, b.Name AS Brand, n.NeedCategory AS Category,
       p.RetailPrice AS Price, p.AvailableQuantity AS Stock, 1 - p.Distance / 1.3 AS Score
FROM needs n
CROSS JOIN UNNEST(ARRAY(
  -- Vector search in one category: mostly the need, and a little the question
  SELECT AS STRUCT ProductId, Name, BrandId, RetailPrice, AvailableQuantity,
         COSINE_DISTANCE(Embedding, n.NeedVector)
         + 0.3 * COSINE_DISTANCE(Embedding, @vector) AS Distance
  FROM Products
  WHERE CategoryId = n.NeedCategory AND Embedding IS NOT NULL
        AND ProductId NOT IN (SELECT ProductId FROM owned){where}
  ORDER BY Distance, ProductId
  LIMIT @per_need)) AS p
LEFT JOIN Brands b ON b.BrandId = p.BrandId
ORDER BY n.Position, n.NeedCategory DESC, p.Distance, p.ProductId""", params, types


ALSO_ORDERED = """GRAPH TheLookGraph
MATCH (a:Product {ProductId: @product})<-[:ContainsItem]-(:PurchaseOrder)<-[:Placed]-(u:User)
      -[:Placed]->(:PurchaseOrder)-[:ContainsItem]->(x:Product)-[:InCategory]->(k:Category)
WHERE x.ProductId <> a.ProductId
RETURN x.ProductId AS ProductId, x.Name AS Name, k.CategoryId AS Category,
       x.RetailPrice AS Price, COUNT(DISTINCT u.UserId) AS SharedShoppers
GROUP BY ProductId, Name, Category, Price
ORDER BY SharedShoppers DESC, ProductId
LIMIT 20"""
