-- What the search knows about events and product words, stored as data so that it can grow
-- without code changes. Run after thelook_graph.sql and search_indexes.sql.
-- Data: demo/data/*.json, loaded by demo/load_knowledge.py.

CREATE TABLE Events (
  EventId STRING(64) NOT NULL,
  Name STRING(MAX) NOT NULL,
) PRIMARY KEY (EventId);

-- Example phrases. A question is matched to an event by meaning, not by exact words.
CREATE TABLE EventPhrases (
  EventId STRING(64) NOT NULL,
  Phrase STRING(255) NOT NULL,
  Embedding ARRAY<FLOAT32>(vector_length=>384) NOT NULL,
) PRIMARY KEY (EventId, Phrase),
  INTERLEAVE IN PARENT Events ON DELETE CASCADE;

-- One row per event, need and category. Embedding describes the ideal product for the need.
CREATE TABLE EventNeeds (
  EventId STRING(64) NOT NULL,
  Position INT64 NOT NULL,
  CategoryId STRING(255) NOT NULL,
  Need STRING(MAX) NOT NULL,
  SearchText STRING(MAX) NOT NULL,
  Embedding ARRAY<FLOAT32>(vector_length=>384) NOT NULL,
  CONSTRAINT FK_EventNeeds_Categories FOREIGN KEY (CategoryId) REFERENCES Categories (CategoryId),
) PRIMARY KEY (EventId, Position, CategoryId),
  INTERLEAVE IN PARENT Events ON DELETE CASCADE;

-- Product words and their category names (without the department), such as parka -> Outerwear & Coats.
CREATE TABLE ProductTypes (
  Word STRING(64) NOT NULL,
  CategoryNames ARRAY<STRING(255)> NOT NULL,
) PRIMARY KEY (Word);

-- Shoppers who bought and kept the product. Calculated in advance by demo/load_popularity.py,
-- because counting orders during a search gets slower as the shop grows.
ALTER TABLE Products ADD COLUMN Buyers INT64;

-- Lets the vector index apply the category and price filters without reading Products.
ALTER VECTOR INDEX ProductEmbeddingIndex ADD STORED COLUMN CategoryId;

ALTER VECTOR INDEX ProductEmbeddingIndex ADD STORED COLUMN RetailPrice;

-- The same graph as in thelook_graph.sql, plus Event nodes and Needs links.
CREATE OR REPLACE PROPERTY GRAPH TheLookGraph
  NODE TABLES (
    Users LABEL User,
    Products LABEL Product PROPERTIES ARE ALL COLUMNS EXCEPT (Name_Tokens, Embedding),
    Orders LABEL PurchaseOrder,
    Brands LABEL Brand,
    Categories LABEL Category,
    DistributionCenters LABEL DistributionCenter,
    Events LABEL Event
  )
  EDGE TABLES (
    EventNeeds
      KEY (EventId, Position, CategoryId)
      SOURCE KEY (EventId) REFERENCES Events (EventId)
      DESTINATION KEY (CategoryId) REFERENCES Categories (CategoryId)
      LABEL Needs,
    Orders AS UserPlacedOrder
      KEY (OrderId)
      SOURCE KEY (UserId) REFERENCES Users (UserId)
      DESTINATION KEY (OrderId) REFERENCES Orders (OrderId)
      LABEL Placed NO PROPERTIES,
    OrderItems
      KEY (OrderId, OrderItemId)
      SOURCE KEY (OrderId) REFERENCES Orders (OrderId)
      DESTINATION KEY (ProductId) REFERENCES Products (ProductId)
      LABEL ContainsItem,
    ProductViews
      KEY (UserId, ProductId)
      SOURCE KEY (UserId) REFERENCES Users (UserId)
      DESTINATION KEY (ProductId) REFERENCES Products (ProductId)
      LABEL Viewed,
    Products AS ProductMadeByBrand
      KEY (ProductId)
      SOURCE KEY (ProductId) REFERENCES Products (ProductId)
      DESTINATION KEY (BrandId) REFERENCES Brands (BrandId)
      LABEL MadeBy NO PROPERTIES,
    Products AS ProductInCategory
      KEY (ProductId)
      SOURCE KEY (ProductId) REFERENCES Products (ProductId)
      DESTINATION KEY (CategoryId) REFERENCES Categories (CategoryId)
      LABEL InCategory NO PROPERTIES,
    Products AS ProductStockedAt
      KEY (ProductId)
      SOURCE KEY (ProductId) REFERENCES Products (ProductId)
      DESTINATION KEY (DistributionCenterId) REFERENCES DistributionCenters (DistributionCenterId)
      LABEL StockedAt NO PROPERTIES
  );
