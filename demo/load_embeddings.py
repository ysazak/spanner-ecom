"""Creates an embedding for every product that has none. Safe to run again."""
from concurrent.futures import ThreadPoolExecutor

from embedder import Embedder
from spanner import Spanner

BATCH = 256

db, embedder = Spanner(), Embedder()
rows, _ = db.query("""
    SELECT p.ProductId, IFNULL(p.Name, '') AS Name, IFNULL(b.Name, '') AS Brand,
           c.Department, c.Name AS Category
    FROM Products p
    JOIN Categories c ON c.CategoryId = p.CategoryId
    LEFT JOIN Brands b ON b.BrandId = p.BrandId
    WHERE p.Embedding IS NULL""")
print(len(rows), "products to embed", flush=True)
rows.sort(key=lambda r: len(r["Name"]))  # Similar lengths together: less padding, faster.


def run(i):
    batch = rows[i:i + BATCH]
    vectors = embedder.embed(
        [f"{r['Name']}. {r['Brand']}. {r['Department']}'s {r['Category']}" for r in batch])
    db.update("Products", ["ProductId", "Embedding"],
              [[r["ProductId"], [round(float(x), 6) for x in v]] for r, v in zip(batch, vectors)])
    return len(batch)


done = 0
with ThreadPoolExecutor(4) as pool:
    for n in pool.map(run, range(0, len(rows), BATCH)):
        done += n
        print(f"{done}/{len(rows)}", flush=True)
