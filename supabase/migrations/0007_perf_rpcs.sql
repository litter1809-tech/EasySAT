CREATE OR REPLACE FUNCTION public.get_missed_question_ids()
RETURNS TABLE(question_id UUID)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public
AS $$
WITH latest AS (
    SELECT DISTINCT ON (a.question_id)
        a.question_id,
        a.is_correct,
        a.created_at
    FROM public.attempts a
    WHERE a.user_id = auth.uid()
    ORDER BY a.question_id, a.created_at DESC, a.id DESC
)
SELECT l.question_id
FROM latest l
WHERE NOT l.is_correct
ORDER BY l.created_at ASC, l.question_id ASC;
$$;

GRANT EXECUTE ON FUNCTION public.get_missed_question_ids() TO authenticated;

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
        a.created_at,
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
    ),
    'rw_count', (SELECT COUNT(*) FROM filtered WHERE section = 'rw'),
    'math_count', (SELECT COUNT(*) FROM filtered WHERE section = 'math'),
    'today_count', (
        SELECT COUNT(*)
        FROM filtered
        WHERE created_at >= date_trunc('day', timezone('utc', now()))
    )
);
$$;
