"""Google AI Commerce Search (Retail API). An alternative to Spanner for the searches without a graph.

It returns product IDs in Google's order. The app reads the names and prices from Spanner.
"""
import json
import os
import random
import re
import time
import uuid

import requests

import google_login

CONFIG = os.environ.get("COMMERCE_SERVING_CONFIG") or (
    "projects/{}/locations/global/catalogs/default_catalog/servingConfigs/default_search".format(
        os.environ.get("SPANNER_PROJECT", "project-573dc2c3-5486-4226-928")))  # Or: off.
API = os.environ.get("COMMERCE_API", "https://retail.googleapis.com/v2/")
MODES = ("text", "vector", "hybrid")
GENDERS = {"Women": "female", "Men": "male"}
RESULTS, TIMEOUT = 20, 5
_http = requests.Session()
_http.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=64))

# Reads at most 20 products by key, in Google's order.
DETAILS = """SELECT p.ProductId, p.Name, b.Name AS Brand, p.CategoryId AS Category,
       p.RetailPrice AS Price, p.AvailableQuantity AS Stock, Pos + 1 AS CommercePos
FROM UNNEST(@ids) AS id WITH OFFSET AS Pos
JOIN Products p ON p.ProductId = id
LEFT JOIN Brands b ON b.BrandId = p.BrandId
ORDER BY Pos"""
DETAILS_TYPES = {"ids": {"code": "ARRAY", "arrayElementType": {"code": "INT64"}}}


class CommerceError(Exception):
    pass


def available():
    return CONFIG != "off"


def build(mode, question, filters, visitor=None):
    """The search request. Google finds the product type itself, so categories are not sent."""
    parts = []
    if filters.get("department") in GENDERS:
        parts.append(f"genders: ANY({json.dumps(GENDERS[filters['department']])})")
    low, high = filters.get("min_price"), filters.get("max_price")
    if low is not None or high is not None:  # i means: this price is included.
        parts.append(f"price: IN({'*' if low is None else f'{low:.2f}i'}, {'*' if high is None else f'{high:.2f}i'})")
    if filters.get("in_stock"):
        parts.append('availability: ANY("IN_STOCK")')
    if not re.fullmatch(r"[\w-]{8,64}", str(visitor or "")):
        visitor = uuid.uuid4().hex
    # There is no text-only or vector-only search. Expansion also finds related products.
    expansion = {"condition": "DISABLED"} if mode == "text" else {"condition": "AUTO", "pinUnexpandedResults": True}
    return {"query": question, "filter": " AND ".join(parts), "pageSize": RESULTS,
            "visitorId": visitor, "queryExpansionSpec": expansion}


def ask(body):
    for attempt in range(2):
        try:
            r = _http.post(f"{API}{CONFIG}:search", json=body, timeout=TIMEOUT,
                           headers=google_login.headers(name_project=True))
        except requests.Timeout:
            raise CommerceError("AI Commerce Search was too slow. Try again.")
        except requests.RequestException:
            raise CommerceError("AI Commerce Search could not be reached.")
        if r.status_code not in (429, 503) or attempt:
            break
        time.sleep(random.uniform(0.2, 0.5))
    if not r.ok:
        try:
            message = r.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = r.text[:300]
        hint = {401: " Your Google login may have expired.",
                403: " The app needs the role roles/retail.viewer."}.get(r.status_code, "")
        raise CommerceError(f"AI Commerce Search error ({r.status_code}): {message}{hint}")
    d = r.json()
    return {"ids": [x["id"] for x in d.get("results", []) if x["id"].isdigit()],
            "total": int(d.get("totalSize") or 0), "corrected": d.get("correctedQuery"),
            "expanded": bool(d.get("queryExpansionInfo", {}).get("expandedQuery"))}
