-- Local geocoder reference rows inside the seeded test_service extent.
CREATE TABLE IF NOT EXISTS public.honua_geocode_reference (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    display_name   text NOT NULL,
    search_text    text NOT NULL,
    address_number text,
    street_name    text,
    city           text,
    region         text,
    postal_code    text,
    country        text,
    neighborhood   text,
    address_type   text,
    geom           geometry(Point, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_honua_geocode_reference_geom
    ON public.honua_geocode_reference USING gist (geom);

TRUNCATE public.honua_geocode_reference;
INSERT INTO public.honua_geocode_reference
    (display_name, search_text, address_number, street_name, city, region, postal_code, country, address_type, geom)
VALUES
    ('100 Alpha Street, San Francisco, CA, 94112', '100 alpha street san francisco ca 94112',
     '100', 'Alpha Street', 'San Francisco', 'CA', '94112', 'USA', 'PointAddress',
     ST_SetSRID(ST_MakePoint(-122.49, 37.71), 4326)),
    ('200 Beta Avenue, San Francisco, CA, 94112', '200 beta avenue san francisco ca 94112',
     '200', 'Beta Avenue', 'San Francisco', 'CA', '94112', 'USA', 'PointAddress',
     ST_SetSRID(ST_MakePoint(-122.475, 37.72), 4326));
