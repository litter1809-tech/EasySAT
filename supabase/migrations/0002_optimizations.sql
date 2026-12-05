ALTER TABLE public.profiles
    ADD COLUMN IF NOT EXISTS diagnostic_state_json JSONB;

CREATE INDEX IF NOT EXISTS idx_attempts_user_mode_created
    ON public.attempts (user_id, mode, created_at DESC);

CREATE OR REPLACE FUNCTION public.get_performance_diagnostics()
RETURNS JSONB
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public
AS $$
WITH filtered AS (
    SELECT
        a.selected_answer,
        a.is_correct,
        q.section,
        q.domain,
        q.sub_skill,
        q.choices_json
    FROM public.attempts a
    JOIN public.questions q ON q.id = a.question_id
    WHERE a.user_id = auth.uid()
),
sub_agg AS (
    SELECT
        sub_skill,
        COUNT(*) FILTER (WHERE is_correct) AS correct_cnt,
        COUNT(*) AS total_cnt
    FROM filtered
    GROUP BY sub_skill
),
dom_agg AS (
    SELECT
        domain,
        COUNT(*) FILTER (WHERE is_correct) AS correct_cnt,
        COUNT(*) AS total_cnt
    FROM filtered
    GROUP BY domain
),
trap_agg AS (
    SELECT
        BTRIM(c->>'trap_type') AS trap_type,
        COUNT(*) AS trap_cnt
    FROM filtered f
    CROSS JOIN LATERAL jsonb_array_elements(COALESCE(f.choices_json, '[]'::jsonb)) AS c
    WHERE f.section = 'rw'
      AND NOT f.is_correct
      AND c->>'key' = f.selected_answer
      AND NULLIF(BTRIM(c->>'trap_type'), '') IS NOT NULL
    GROUP BY BTRIM(c->>'trap_type')
)
SELECT jsonb_build_object(
    'subskill_accuracy', COALESCE(
        (SELECT jsonb_object_agg(sub_skill, jsonb_build_array(correct_cnt, total_cnt)) FROM sub_agg),
        '{}'::jsonb
    ),
    'domain_accuracy', COALESCE(
        (SELECT jsonb_object_agg(domain, jsonb_build_array(correct_cnt, total_cnt)) FROM dom_agg),
        '{}'::jsonb
    ),
    'rw_trap_counts', COALESCE(
        (SELECT jsonb_object_agg(trap_type, trap_cnt) FROM trap_agg),
        '{}'::jsonb
    )
);
$$;
