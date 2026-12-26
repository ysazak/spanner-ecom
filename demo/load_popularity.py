"""Saves the number of buyers per product in Products.Buyers. Run it regularly, such as daily."""
from spanner import Spanner

BATCH = 5000


def refresh(db):
    rows, _ = db.query("""
        SELECT p.ProductId, IFNULL(b.Buyers, 0) AS Buyers
        FROM Products p
        LEFT JOIN (
          SELECT i.ProductId, COUNT(DISTINCT o.UserId) AS Buyers
          FROM OrderItems i JOIN Orders o ON o.OrderId = i.OrderId
          WHERE o.Status NOT IN ('Cancelled', 'Returned')
          GROUP BY i.ProductId) b ON b.ProductId = p.ProductId
        WHERE p.Buyers IS NULL OR p.Buyers <> IFNULL(b.Buyers, 0)""", timeout=300)
    for i in range(0, len(rows), BATCH):
        db.update("Products", ["ProductId", "Buyers"],
                  [[r["ProductId"], r["Buyers"]] for r in rows[i:i + BATCH]])
    return len(rows)


if __name__ == "__main__":
    print(refresh(Spanner()), "products updated")
