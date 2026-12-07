-- Add study_prefs_json column to profiles for test date and daily goal
ALTER TABLE public.profiles
    ADD COLUMN IF NOT EXISTS study_prefs_json JSONB;
