-- Add optional diagram/chart image path or URL to public.questions.
ALTER TABLE public.questions
ADD COLUMN IF NOT EXISTS image_url TEXT;
