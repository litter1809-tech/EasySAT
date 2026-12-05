-- EasySAT optimizations: diagnostic persistence, concurrency guards, indexes, and atomic RPCs.

-- 1. Persist unfinished Baseline Diagnostic progress across page reloads.
ALTER TABLE public.profiles
    ADD COLUMN IF NOT EXISTS diagnostic_state_json JSONB;

-- 2. Prevent duplicate in-progress mock attempts per user on double-click / race.
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_mock_per_user
    ON public.mock_attempts (user_id)
    WHERE status = 'in_progress';

-- 3. Speed up count_drill_attempts(user_id, since) queries.
CREATE INDEX IF NOT EXISTS idx_attempts_user_mode_created
    ON public.attempts (user_id, mode, created_at DESC);

-- 4. Atomic mock completion: claims in_progress -> completed, inserts attempts,
--    upserts user_skill_state, and inserts score_snapshots in one transaction.
CREATE OR REPLACE FUNCTION public.complete_mock_atomic(
    p_attempt_id UUID,
    p_rw_route TEXT,
    p_math_route TEXT,
    p_rw_score INTEGER,
    p_math_score INTEGER,
    p_total_score INTEGER,
    p_completed_at TIMESTAMPTZ,
    p_attempt_rows JSONB DEFAULT '[]'::jsonb,
    p_skill_rows JSONB DEFAULT '[]'::jsonb,
    p_snapshot_row JSONB DEFAULT NULL
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
    v_uid UUID := auth.uid();
    v_claimed UUID;
BEGIN
    UPDATE public.mock_attempts
       SET status = 'completed',
           current_stage = 'done',
           rw_route = p_rw_route,
           math_route = p_math_route,
           rw_score = p_rw_score,
           math_score = p_math_score,
           total_score = p_total_score,
           completed_at = p_completed_at
     WHERE id = p_attempt_id
       AND user_id = v_uid
       AND status = 'in_progress'
    RETURNING id INTO v_claimed;

    IF v_claimed IS NULL THEN
        RETURN FALSE;
    END IF;

    IF jsonb_array_length(p_attempt_rows) > 0 THEN
        INSERT INTO public.attempts (
            id, user_id, question_id, mode, mock_attempt_id,
            selected_answer, is_correct, elapsed_seconds, created_at
        )
        SELECT
            (r->>'id')::UUID,
            v_uid,
            (r->>'question_id')::UUID,
            r->>'mode',
            (r->>'mock_attempt_id')::UUID,
            r->>'selected_answer',
            (r->>'is_correct')::BOOLEAN,
            (r->>'elapsed_seconds')::INTEGER,
            (r->>'created_at')::TIMESTAMPTZ
        FROM jsonb_array_elements(p_attempt_rows) AS r;
    END IF;

    IF jsonb_array_length(p_skill_rows) > 0 THEN
        INSERT INTO public.user_skill_state (
            user_id, sub_skill, rating, rd,
            attempts_count, recent_misses_streak, avg_time_ratio, updated_at
        )
        SELECT
            v_uid,
            r->>'sub_skill',
            (r->>'rating')::DOUBLE PRECISION,
            (r->>'rd')::DOUBLE PRECISION,
            (r->>'attempts_count')::INTEGER,
            (r->>'recent_misses_streak')::INTEGER,
            (r->>'avg_time_ratio')::DOUBLE PRECISION,
            (r->>'updated_at')::TIMESTAMPTZ
        FROM jsonb_array_elements(p_skill_rows) AS r
        ON CONFLICT (user_id, sub_skill) DO UPDATE SET
            rating = EXCLUDED.rating,
            rd = EXCLUDED.rd,
            attempts_count = EXCLUDED.attempts_count,
            recent_misses_streak = EXCLUDED.recent_misses_streak,
            avg_time_ratio = EXCLUDED.avg_time_ratio,
            updated_at = EXCLUDED.updated_at;
    END IF;

    IF p_snapshot_row IS NOT NULL THEN
        INSERT INTO public.score_snapshots (
            id, user_id, source, rw_score, math_score, total_score, uncertainty, created_at
        )
        VALUES (
            (p_snapshot_row->>'id')::UUID,
            v_uid,
            p_snapshot_row->>'source',
            (p_snapshot_row->>'rw_score')::INTEGER,
            (p_snapshot_row->>'math_score')::INTEGER,
            (p_snapshot_row->>'total_score')::INTEGER,
            (p_snapshot_row->>'uncertainty')::INTEGER,
            (p_snapshot_row->>'created_at')::TIMESTAMPTZ
        );
    END IF;

    RETURN TRUE;
END;
$$;

-- 5. Aggregate domain/sub-skill accuracy and R&W trap counts in Postgres.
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
    LEFT JOIN public.mock_attempts ma ON ma.id = a.mock_attempt_id
    WHERE a.user_id = auth.uid()
      AND (ma.id IS NULL OR ma.is_retake = FALSE)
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
