"""User Suggestions view backed by Supabase `suggestions` table (INSERT-only RLS).

Run this SQL in the Supabase SQL Editor if migration `0005_suggestions.sql` has not been applied:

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
"""

from __future__ import annotations

import logging
import math
import time

import streamlit as st

from easysat.db import EasySATDB

_LOG = logging.getLogger(__name__)

_CATEGORIES: tuple[str, ...] = (
    "Drills & Practice",
    "Courses & Desmos",
    "Dashboard & UI",
    "5-Minute Blitz",
    "Other",
)
_MAX_CHARS = 600
_COOLDOWN_SECONDS = 20


def render_suggestions(db: EasySATDB | None, user_id: str | None) -> None:
    """Render lightweight feedback form with cooldown and graceful DB error handling."""
    st.header("Suggestions")
    st.caption("Share ideas, topic requests, or issues to help improve EasySAT.")

    with st.form("suggestions_form", clear_on_submit=True, border=True):
        category = st.selectbox(
            "Category",
            list(_CATEGORIES),
            key="sugg_category",
            accept_new_options=False,
        )
        message = st.text_area(
            f"Your Suggestion (max {_MAX_CHARS} characters)",
            max_chars=_MAX_CHARS,
            height=140,
            placeholder="Share a feature idea, bug report, or topic request...",
            key="sugg_message",
        )
        submitted = st.form_submit_button(
            "Submit Suggestion",
            type="primary",
            key="sugg_submit",
        )

    if not submitted:
        return

    clean_msg = str(message or "").strip()
    if not clean_msg:
        st.warning("Please enter a suggestion before submitting.")
        return

    now_mono = time.monotonic()
    last_mono = st.session_state.get("suggestion_last_submitted_at")
    if isinstance(last_mono, (int, float)):
        elapsed = now_mono - last_mono
        if elapsed < _COOLDOWN_SECONDS:
            remaining = max(1, math.ceil(_COOLDOWN_SECONDS - elapsed))
            st.warning(f"Please wait {remaining}s before submitting another suggestion.")
            return

    if db is None:
        st.error("Feedback service is unavailable right now. Please try again later.")
        return

    try:
        db.submit_suggestion(user_id, str(category), clean_msg)
    except Exception as exc:
        _LOG.warning("submit_suggestion failed: %s", exc)
        st.error("Unable to save your suggestion right now. Please try again later.")
        return

    st.session_state["suggestion_last_submitted_at"] = now_mono
    st.success("Thank you! Your suggestion has been submitted.")
