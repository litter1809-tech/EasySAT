ALTER TABLE public.profiles
    ADD COLUMN IF NOT EXISTS sprint_bests_json JSONB;
