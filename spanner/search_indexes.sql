-- Text and vector search on Products. Run after thelook_graph.sql.
-- Create the vector index after loading the embeddings (demo/load_embeddings.py).

ALTER TABLE Products ADD COLUMN Name_Tokens TOKENLIST AS (TOKENIZE_FULLTEXT(Name)) HIDDEN;

ALTER TABLE Products ADD COLUMN Embedding ARRAY<FLOAT32>(vector_length=>384);

CREATE SEARCH INDEX ProductNameIndex ON Products(Name_Tokens);

CREATE VECTOR INDEX ProductEmbeddingIndex ON Products(Embedding)
  STORING (AvailableQuantity)
  WHERE Embedding IS NOT NULL
  OPTIONS (distance_type = 'COSINE', tree_depth = 2, num_leaves = 170);
