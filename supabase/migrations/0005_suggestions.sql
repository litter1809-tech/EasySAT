CREATE TABLE IF NOT EXISTS public.suggestions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES auth.users(id) ON DELETE SET NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL CHECK (char_length(message) BETWEEN 1 AND 600),
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc', now())
);

ALTER TABLE public.suggestions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS suggestions_insert_authenticated ON public.suggestions;
CREATE POLICY suggestions_insert_authenticated
    ON public.suggestions
    FOR INSERT
    TO authenticated
    WITH CHECK (user_id IS NULL OR auth.uid() = user_id);

GRANT INSERT ON public.suggestions TO authenticated;
GRANT ALL ON public.suggestions TO service_role;
