-- The pgRouting image initializes without PostGIS or PostGIS Raster; enable both before
-- Honua runs initial migrations on an empty journal so raster migrations apply on first boot.
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS postgis_raster;
