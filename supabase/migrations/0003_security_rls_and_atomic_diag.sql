DROP POLICY IF EXISTS questions_select_authenticated ON public.questions;
CREATE POLICY questions_select_authenticated
    ON public.questions
    FOR SELECT
    TO authenticated
    USING (status = 'active');

CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_target_score INTEGER := 1500;
    v_tos_version TEXT := '1.0';
    v_tos_accepted_at TIMESTAMPTZ := timezone('utc', now());
    v_raw_target TEXT;
    v_raw_tos_at TEXT;
BEGIN
    v_raw_target := NEW.raw_user_meta_data ->> 'target_score';
    IF v_raw_target IS NOT NULL AND v_raw_target ~ '^\d+$' THEN
        BEGIN
            v_target_score := LEAST(1600, GREATEST(400, v_raw_target::INTEGER));
        EXCEPTION WHEN others THEN
            v_target_score := 1500;
        END;
    END IF;

    IF NULLIF(NEW.raw_user_meta_data ->> 'tos_version', '') IS NOT NULL THEN
        v_tos_version := NEW.raw_user_meta_data ->> 'tos_version';
    END IF;

    v_raw_tos_at := NEW.raw_user_meta_data ->> 'tos_accepted_at';
    IF v_raw_tos_at IS NOT NULL THEN
        BEGIN
            v_tos_accepted_at := v_raw_tos_at::TIMESTAMPTZ;
        EXCEPTION WHEN others THEN
            v_tos_accepted_at := timezone('utc', now());
        END;
    END IF;

    INSERT INTO public.profiles (user_id, target_score, diagnostic_completed, tos_version, tos_accepted_at)
    VALUES (NEW.id, v_target_score, FALSE, v_tos_version, v_tos_accepted_at)
    ON CONFLICT (user_id) DO NOTHING;

    RETURN NEW;
END;
$$;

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
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE
            WHEN jsonb_typeof(f.choices_json) = 'array' THEN f.choices_json
            ELSE '[]'::jsonb
        END
    ) AS c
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

CREATE OR REPLACE FUNCTION public.complete_baseline_diagnostic(
    p_attempts JSONB,
    p_skill_states JSONB,
    p_review_items JSONB,
    p_snapshot JSONB DEFAULT NULL
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
    v_uid UUID := auth.uid();
BEGIN
    IF v_uid IS NULL THEN
        RAISE EXCEPTION 'Not authenticated';
    END IF;

    IF jsonb_typeof(p_attempts) = 'array' AND jsonb_array_length(p_attempts) > 0 THEN
        INSERT INTO public.attempts (
            id,
            user_id,
            question_id,
            mode,
            mock_attempt_id,
            selected_answer,
            is_correct,
            elapsed_seconds,
            created_at
        )
        SELECT
            (r->>'id')::UUID,
            v_uid,
            (r->>'question_id')::UUID,
            COALESCE(r->>'mode', 'diagnostic'),
            NULLIF(r->>'mock_attempt_id', '')::UUID,
            r->>'selected_answer',
            (r->>'is_correct')::BOOLEAN,
            (r->>'elapsed_seconds')::INTEGER,
            (r->>'created_at')::TIMESTAMPTZ
        FROM jsonb_array_elements(p_attempts) AS r;
    END IF;

    IF jsonb_typeof(p_skill_states) = 'array' AND jsonb_array_length(p_skill_states) > 0 THEN
        INSERT INTO public.user_skill_state (
            user_id,
            sub_skill,
            rating,
            rd,
            attempts_count,
            recent_misses_streak,
            avg_time_ratio,
            updated_at
        )
        SELECT
            v_uid,
            r->>'sub_skill',
            (r->>'rating')::DOUBLE PRECISION,
            (r->>'rd')::DOUBLE PRECISION,
            (r->>'attempts_count')::INTEGER,
            (r->>'recent_misses_streak')::INTEGER,
            COALESCE((r->>'avg_time_ratio')::DOUBLE PRECISION, 1.0),
            (r->>'updated_at')::TIMESTAMPTZ
        FROM jsonb_array_elements(p_skill_states) AS r
        ON CONFLICT (user_id, sub_skill) DO UPDATE SET
            rating = EXCLUDED.rating,
            rd = EXCLUDED.rd,
            attempts_count = EXCLUDED.attempts_count,
            recent_misses_streak = EXCLUDED.recent_misses_streak,
            avg_time_ratio = EXCLUDED.avg_time_ratio,
            updated_at = EXCLUDED.updated_at;
    END IF;

    IF jsonb_typeof(p_review_items) = 'array' AND jsonb_array_length(p_review_items) > 0 THEN
        INSERT INTO public.review_queue (
            id,
            user_id,
            question_id,
            sub_skill,
            band,
            due_at,
            interval_days,
            repetitions,
            status
        )
        SELECT
            (r->>'id')::UUID,
            v_uid,
            (r->>'question_id')::UUID,
            r->>'sub_skill',
            COALESCE((r->>'band')::INTEGER, 4),
            (r->>'due_at')::TIMESTAMPTZ,
            (r->>'interval_days')::INTEGER,
            (r->>'repetitions')::INTEGER,
            r->>'status'
        FROM jsonb_array_elements(p_review_items) AS r
        ON CONFLICT (user_id, question_id) DO UPDATE SET
            band = EXCLUDED.band,
            due_at = EXCLUDED.due_at,
            interval_days = EXCLUDED.interval_days,
            repetitions = EXCLUDED.repetitions,
            status = EXCLUDED.status;
    END IF;

    UPDATE public.profiles
    SET diagnostic_completed = TRUE,
        diagnostic_state_json = NULL
    WHERE user_id = v_uid;

    IF p_snapshot IS NOT NULL AND jsonb_typeof(p_snapshot) = 'object' THEN
        INSERT INTO public.score_snapshots (
            id,
            user_id,
            source,
            rw_score,
            math_score,
            total_score,
            uncertainty,
            created_at
        )
        VALUES (
            (p_snapshot->>'id')::UUID,
            v_uid,
            COALESCE(p_snapshot->>'source', 'diagnostic'),
            (p_snapshot->>'rw_score')::INTEGER,
            (p_snapshot->>'math_score')::INTEGER,
            (p_snapshot->>'total_score')::INTEGER,
            (p_snapshot->>'uncertainty')::INTEGER,
            (p_snapshot->>'created_at')::TIMESTAMPTZ
        );
    END IF;
END;
$$;
