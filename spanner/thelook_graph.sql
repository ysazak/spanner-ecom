-- TheLook eCommerce property graph for Spanner (GoogleSQL, Enterprise edition).
-- Source: BigQuery dataset tlooker. Names, emails and street addresses are left out.

CREATE TABLE Users (
  UserId INT64 NOT NULL,
  Age INT64,
  Gender STRING(16),
  City STRING(MAX),
  State STRING(MAX),
  Country STRING(MAX),
  TrafficSource STRING(MAX),
  CreatedAt TIMESTAMP,
) PRIMARY KEY (UserId);

CREATE TABLE Brands (
  BrandId STRING(255) NOT NULL,
  Name STRING(MAX) NOT NULL,
) PRIMARY KEY (BrandId);

CREATE TABLE Categories (
  CategoryId STRING(255) NOT NULL,
  Department STRING(64) NOT NULL,
  Name STRING(MAX) NOT NULL,
) PRIMARY KEY (CategoryId);

CREATE TABLE DistributionCenters (
  DistributionCenterId INT64 NOT NULL,
  Name STRING(MAX) NOT NULL,
  Latitude FLOAT64,
  Longitude FLOAT64,
) PRIMARY KEY (DistributionCenterId);

CREATE TABLE Products (
  ProductId INT64 NOT NULL,
  Name STRING(MAX),
  Sku STRING(64),
  RetailPrice NUMERIC,
  Cost NUMERIC,
  AvailableQuantity INT64,
  BrandId STRING(255),
  CategoryId STRING(255) NOT NULL,
  DistributionCenterId INT64 NOT NULL,
  CONSTRAINT FK_Products_Brands FOREIGN KEY (BrandId) REFERENCES Brands (BrandId),
  CONSTRAINT FK_Products_Categories FOREIGN KEY (CategoryId) REFERENCES Categories (CategoryId),
  CONSTRAINT FK_Products_DistributionCenters FOREIGN KEY (DistributionCenterId) REFERENCES DistributionCenters (DistributionCenterId),
) PRIMARY KEY (ProductId);

CREATE TABLE Orders (
  OrderId INT64 NOT NULL,
  UserId INT64 NOT NULL,
  Status STRING(32),
  ItemCount INT64,
  CreatedAt TIMESTAMP,
  ShippedAt TIMESTAMP,
  DeliveredAt TIMESTAMP,
  ReturnedAt TIMESTAMP,
  CONSTRAINT FK_Orders_Users FOREIGN KEY (UserId) REFERENCES Users (UserId),
) PRIMARY KEY (OrderId);

-- One row per unit sold.
CREATE TABLE OrderItems (
  OrderId INT64 NOT NULL,
  OrderItemId INT64 NOT NULL,
  ProductId INT64 NOT NULL,
  SalePrice NUMERIC,
  Status STRING(32),
  CreatedAt TIMESTAMP,
  ReturnedAt TIMESTAMP,
  CONSTRAINT FK_OrderItems_Products FOREIGN KEY (ProductId) REFERENCES Products (ProductId),
) PRIMARY KEY (OrderId, OrderItemId),
  INTERLEAVE IN PARENT Orders ON DELETE CASCADE;

-- Product page views of known users, one row per user and product.
CREATE TABLE ProductViews (
  UserId INT64 NOT NULL,
  ProductId INT64 NOT NULL,
  ViewCount INT64 NOT NULL,
  FirstViewedAt TIMESTAMP,
  LastViewedAt TIMESTAMP,
  CONSTRAINT FK_ProductViews_Products FOREIGN KEY (ProductId) REFERENCES Products (ProductId),
) PRIMARY KEY (UserId, ProductId),
  INTERLEAVE IN PARENT Users ON DELETE CASCADE;

CREATE PROPERTY GRAPH TheLookGraph
  NODE TABLES (
    Users LABEL User,
    Products LABEL Product,
    Orders LABEL PurchaseOrder,
    Brands LABEL Brand,
    Categories LABEL Category,
    DistributionCenters LABEL DistributionCenter
  )
  EDGE TABLES (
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
