-- The pgRouting image initializes without PostGIS; the raster init script needs it first.
CREATE EXTENSION IF NOT EXISTS postgis;
