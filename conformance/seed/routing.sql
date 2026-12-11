-- A four-vertex road square around the seeded alpha/beta points for the pgRouting engine.
TRUNCATE public.ways, public.ways_vertices_pgr;
INSERT INTO public.ways_vertices_pgr (id, the_geom) VALUES
    (1, ST_SetSRID(ST_MakePoint(-122.49, 37.71), 4326)),
    (2, ST_SetSRID(ST_MakePoint(-122.475, 37.71), 4326)),
    (3, ST_SetSRID(ST_MakePoint(-122.475, 37.72), 4326)),
    (4, ST_SetSRID(ST_MakePoint(-122.49, 37.72), 4326));
INSERT INTO public.ways (gid, source, target, name, cost, reverse_cost, the_geom)
SELECT edge.gid, edge.source, edge.target, edge.name, edge.cost, edge.cost,
       ST_MakeLine(a.the_geom, b.the_geom)
FROM (VALUES
    (1, 1, 2, 'South Road', 2.0),
    (2, 2, 3, 'East Road', 1.5),
    (3, 3, 4, 'North Road', 2.0),
    (4, 4, 1, 'West Road', 1.5)
) AS edge (gid, source, target, name, cost)
JOIN public.ways_vertices_pgr AS a ON a.id = edge.source
JOIN public.ways_vertices_pgr AS b ON b.id = edge.target;
