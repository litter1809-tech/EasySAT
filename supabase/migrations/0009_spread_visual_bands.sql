-- Spread the first 80 visual SAT diagram questions across Bands 3-5 so normal
-- adaptive drills naturally surface diagrams at every skill level (while keeping
-- all 200 sat2 diagram questions at Bands 6-7 / 8.5-10/10).
UPDATE public.questions
SET band = 3 + (abs(hashtext(id::text)) % 3)
WHERE image_url LIKE 'assets/diagrams/sat/%';
