# Project context

## Main rule: built for large scale from day one

- Assume millions of products, shoppers and orders, and many searches at the same time.
- Searches use indexes and fixed limits. No full table scans, and no counting of orders during a search.
- Knowledge (events, product words) is data in Spanner, not lists in code.
- The app keeps no state of its own, so any number of copies can run.
- Every change is tested on the Spanner emulator (see `demo/README.md`).

## Google Cloud setup

Project ID: `project-573dc2c3-5486-4226-928`

- **BigQuery**
  - Dataset `tlooker` (`EU`): 7 tables copied from the public dataset `bigquery-public-data.thelook_ecommerce`
  - Table `tlooker.retail_products` (`EU`): 29,118 products in AI Commerce Search format
- **Spanner** (instance `ecom-contextual-layer`)
  - Database: `thelook`
  - Graph: `TheLookGraph` (schema: `spanner/thelook_graph.sql`)
  - Search: text index `ProductNameIndex`, vector index `ProductEmbeddingIndex` (384 dimensions, all-MiniLM-L6-v2; see `spanner/search_indexes.sql`)
  - Events and product words: `spanner/search_knowledge.sql`
- **AI Commerce Search**: catalog `default_catalog`, branch `0`, serving config `default_search`; 29,118 products imported from `tlooker.retail_products`. In the demo it can find the products instead of Spanner, in every mode; the graph part always runs in Spanner (`demo/commerce.py`)
- **GitHub**: `ysazak/spanner-ecom`
- **Decision model**: `gemini-decision-2` (preview) on Google Cloud, location `eu`; asked only when the rules are unsure (`demo/decide.py`)
- **Demo app**: `demo/` (Flask; see `demo/README.md`). Deploy to Cloud Run with `demo/deploy.sh` (service `thelook-search`, `europe-west4`)
