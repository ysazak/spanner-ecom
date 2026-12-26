# Project context

## Google Cloud setup

Project ID: `project-573dc2c3-5486-4226-928`

- **BigQuery**
  - Dataset `tlooker` (`EU`): 7 tables copied from the public dataset `bigquery-public-data.thelook_ecommerce`
  - Table `tlooker.retail_products` (`EU`): 29,118 products in AI Commerce Search format
- **Spanner** (instance `ecom-contextual-layer`)
  - Database: `thelook`
  - Graph: `TheLookGraph` (schema: `spanner/thelook_graph.sql`)
  - Search: text index `ProductNameIndex`, vector index `ProductEmbeddingIndex` (384 dimensions, all-MiniLM-L6-v2; see `spanner/search_indexes.sql`)
- **AI Commerce Search**: details not added yet
- **GitHub**: `ysazak/spanner-ecom`
- **Demo app**: `demo/` (Flask; see `demo/README.md`). Deploy to Cloud Run with `demo/deploy.sh` (service `thelook-search`, `europe-west4`)
