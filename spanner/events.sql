-- Events (ski trip, wedding, ...) and what shoppers need for them.
-- Run after thelook_graph.sql and search_indexes.sql. Data: demo/load_events.py.

CREATE TABLE Events (
  EventId STRING(64) NOT NULL,
  Name STRING(MAX) NOT NULL,
) PRIMARY KEY (EventId);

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
