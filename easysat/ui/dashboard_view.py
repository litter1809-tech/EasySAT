"""Home Dashboard: estimated score, trend chart, domain mastery, and mock readiness."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pandas as pd
import streamlit as st

from easysat.db import EasySATDB
from easysat.mock_engine import evaluate_mock_readiness
from easysat.models import BluebookLog, ScoreEstimate, SkillState
from easysat.rating import estimate_scores
from easysat.taxonomy import DOMAINS, SUBSKILLS

_TRAP_LABELS: dict[str, str] = {
    "out_of_scope": "Out of Scope",
    "too_extreme": "Too Extreme",
    "half_true": "Half-True",
    "reverse_logic": "Reverse Logic",
    "wrong_punctuation": "Wrong Punctuation",
    "misread_prompt": "Misread Prompt",
}


def _parse_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
    if isinstance(value, str):
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(normalized)
        return (
            parsed.replace(tzinfo=timezone.utc)
            if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc)
        )
    return datetime.now(timezone.utc)


def _rating_to_band(rating: float) -> float:
    return round(max(1.0, min(7.0, 1.0 + (rating - 900.0) / 150.0)), 1)


def _build_trend_dataframe(
    snapshots: list[dict[str, Any]],
    bluebook_logs: list[BluebookLog],
) -> pd.DataFrame:
    entries: list[tuple[datetime, str, int]] = []
    for snap in snapshots:
        total = snap.get("total_score")
        if total is None:
            continue
        entries.append((_parse_utc(snap.get("created_at")), "EasySAT Estimate", int(total)))

    for log in bluebook_logs:
        entries.append(
            (_parse_utc(log.taken_at), "Official Bluebook", int(log.rw_score + log.math_score))
        )

    if not entries:
        return pd.DataFrame()

    entries.sort(key=lambda item: item[0])
    seen_labels: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for dt, series_name, score in entries:
        base_label = dt.strftime("%Y-%m-%d %H:%M")
        count = seen_labels.get(base_label, 0) + 1
        seen_labels[base_label] = count
        label = base_label if count == 1 else f"{base_label} ({count})"
        rows.append(
            {
                "Date": label,
                "EasySAT Estimate": score if series_name == "EasySAT Estimate" else None,
                "Official Bluebook": score if series_name == "Official Bluebook" else None,
            }
        )
    df = pd.DataFrame(rows)
    for col in ("EasySAT Estimate", "Official Bluebook"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def _render_score_section(
    estimate: ScoreEstimate,
    target_score: int,
    rw_count: int,
    math_count: int,
    diagnostic_completed: bool,
) -> None:
    if not diagnostic_completed and not estimate.unlocked:
        with st.container(border=True):
            st.subheader("Start With Your 16-Question Baseline Diagnostic")
            st.write(
                "Take the quick adaptive Baseline Diagnostic (8 Reading & Writing, 8 Math) "
                "to calibrate all 30 sub-skills and unlock your 400–1600 Estimated Score."
            )
            if st.button(
                "Start Baseline Diagnostic",
                type="primary",
                key="dash_start_diag_banner",
            ):
                st.session_state["current_page"] = "Baseline Diagnostic"
                st.rerun()

    if not estimate.unlocked:
        with st.container(border=True):
            st.subheader("Estimated Score Locked")
            st.write(
                "Estimated Score unlocks after at least **12 questions** "
                "(>= 6 Reading & Writing and >= 6 Math)."
            )
            cols = st.columns(2)
            cols[0].metric(
                "Reading & Writing Remaining",
                f"{estimate.remaining_rw_to_unlock}",
                delta=f"{rw_count}/6 completed",
                delta_color="off",
            )
            cols[1].metric(
                "Math Remaining",
                f"{estimate.remaining_math_to_unlock}",
                delta=f"{math_count}/6 completed",
                delta_color="off",
            )
        return

    with st.container(border=True):
        st.subheader("Estimated Digital SAT Score")
        cols = st.columns(3)
        cols[0].metric(
            "Total Score",
            f"{estimate.total_score} ± {estimate.total_uncertainty}",
            delta=f"Target: {target_score}",
            delta_color="off",
        )
        cols[1].metric(
            "Reading & Writing",
            f"{estimate.rw_score} ± {estimate.rw_uncertainty}",
        )
        cols[2].metric(
            "Math",
            f"{estimate.math_score} ± {estimate.math_uncertainty}",
        )

        total_score = int(estimate.total_score or 400)
        ratio = (
            1.0
            if target_score <= 400
            else max(0.0, min(1.0, (total_score - 400) / (target_score - 400)))
        )
        st.progress(
            ratio,
            text=f"Progress toward Target Score ({target_score}): {total_score} / {target_score}",
        )

        capped_sections = [
            label
            for flag, label in (
                (estimate.rw_capped, "Reading & Writing"),
                (estimate.math_capped, "Math"),
            )
            if flag
        ]
        if capped_sections:
            st.warning(
                f"Band 1–3 Reliability Cap active in {', '.join(capped_sections)}: "
                "accuracy below 75% on recent Band 1–3 foundational items caps this section's "
                "estimate near 650 until foundational mastery recovers."
            )


def _render_domain_breakdown(
    skills: dict[str, SkillState], perf: dict[str, Any] | None = None
) -> None:
    st.subheader("Domain & Sub-skill Mastery")
    domain_accuracy: dict[str, tuple[int, int]] = (perf or {}).get("domain_accuracy") or {}
    subskill_accuracy: dict[str, tuple[int, int]] = (perf or {}).get("subskill_accuracy") or {}
    rw_trap_counts: dict[str, int] = (perf or {}).get("rw_trap_counts") or {}
    rw_col, math_col = st.columns(2)

    for spec in DOMAINS.values():
        target_col = rw_col if spec.section == "rw" else math_col
        domain_subs = [s for s in SUBSKILLS.values() if s.domain == spec.slug]
        sub_states = [skills[s.slug] for s in domain_subs if s.slug in skills]
        attempted_states = [st_obj for st_obj in sub_states if st_obj.attempts_count > 0]

        total_attempts = sum(st_obj.attempts_count for st_obj in sub_states)
        mean_rating = (
            sum(st_obj.rating for st_obj in attempted_states) / len(attempted_states)
            if attempted_states
            else 1250.0
        )
        est_band = _rating_to_band(mean_rating)
        avg_speed = (
            sum(st_obj.avg_time_ratio for st_obj in attempted_states) / len(attempted_states)
            if attempted_states
            else None
        )
        dom_acc = domain_accuracy.get(spec.slug)
        if dom_acc and dom_acc[1] > 0:
            dom_pct = round(100 * dom_acc[0] / dom_acc[1])
            acc_text = f"{dom_pct}% ({dom_acc[0]}/{dom_acc[1]})"
        else:
            acc_text = "—"

        weak_subs = sorted(
            [
                s
                for s in domain_subs
                if s.slug in skills
                and skills[s.slug].attempts_count > 0
                and (skills[s.slug].rating < 1350.0 or skills[s.slug].recent_misses_streak >= 2)
            ],
            key=lambda s: (skills[s.slug].rating, -skills[s.slug].recent_misses_streak),
        )
        weakness_text = (
            ", ".join(s.label for s in weak_subs[:2]) if weak_subs else "None flagged yet"
        )
        speed_text = f"{avg_speed:.2f}x target" if avg_speed is not None else "—"
        band_text = f"Band {est_band:.1f}" if attempted_states else "Baseline (Band 3.3)"

        with target_col:
            with st.container(border=True):
                st.markdown(f"**{spec.label}**")
                st.caption(
                    f"{band_text} · Accuracy: {acc_text} · Attempts: {total_attempts} · "
                    f"Avg speed ratio: {speed_text} · Weaknesses: {weakness_text}"
                )
                with st.expander(f"Sub-skills ({len(domain_subs)})", expanded=False):
                    for sub in domain_subs:
                        st_obj = skills.get(sub.slug)
                        sub_acc = subskill_accuracy.get(sub.slug)
                        sub_acc_text = (
                            f"{round(100 * sub_acc[0] / sub_acc[1])}% ({sub_acc[0]}/{sub_acc[1]})"
                            if sub_acc and sub_acc[1] > 0
                            else None
                        )
                        if st_obj is None or st_obj.attempts_count == 0:
                            if sub_acc_text:
                                st.caption(f"- {sub.label}: Accuracy {sub_acc_text}")
                            else:
                                st.caption(f"- {sub.label}: 0 attempts")
                        else:
                            sub_band = _rating_to_band(st_obj.rating)
                            streak_note = (
                                f" · {st_obj.recent_misses_streak} miss streak"
                                if st_obj.recent_misses_streak > 0
                                else ""
                            )
                            acc_part = f"Accuracy {sub_acc_text}, " if sub_acc_text else ""
                            st.caption(
                                f"- {sub.label}: Band {sub_band:.1f}, {acc_part}"
                                f"{st_obj.attempts_count} attempts, "
                                f"{st_obj.avg_time_ratio:.2f}x speed{streak_note}"
                            )
                        if st.button(
                            f"Practice {sub.label}",
                            key=f"dash_drill_{sub.slug}",
                        ):
                            st.session_state["drill_preset_subskill"] = sub.slug
                            st.session_state["current_page"] = "Adaptive Drills"
                            st.rerun()

    if rw_trap_counts:
        with st.container(border=True):
            st.markdown("**Top R&W Trap Types Missed**")
            for trap, count in list(rw_trap_counts.items())[:5]:
                label = _TRAP_LABELS.get(trap, trap.replace("_", " ").title())
                noun = "miss" if count == 1 else "misses"
                st.markdown(f"- **{label}** (`{trap}`): {count} {noun}")


def render_dashboard(db: EasySATDB, user_id: str, profile: dict) -> None:
    """Render the Home Dashboard with score estimates, trends, mastery, and readiness."""
    st.header("Dashboard")

    skills = db.get_skill_states(user_id)
    recent_b13 = db.get_recent_band13_outcomes(user_id)
    rw_count, math_count = db.get_attempt_counts(user_id)
    estimate = estimate_scores(skills, recent_b13, rw_count, math_count)
    target_score = int(profile.get("target_score", 1500) or 1500)
    diagnostic_completed = bool(profile.get("diagnostic_completed", False))

    _render_score_section(
        estimate=estimate,
        target_score=target_score,
        rw_count=rw_count,
        math_count=math_count,
        diagnostic_completed=diagnostic_completed,
    )

    if st.button("Start Targeted Practice", type="primary", key="dash_start_practice"):
        st.session_state["current_page"] = "Adaptive Drills"
        st.rerun()

    snapshots = db.list_score_snapshots(user_id)
    bluebook_logs = db.list_bluebook_logs(user_id)
    trend_df = _build_trend_dataframe(snapshots, bluebook_logs)
    if not trend_df.empty:
        st.subheader("Score Trend")
        series_cols = [
            col
            for col in ("EasySAT Estimate", "Official Bluebook")
            if trend_df[col].notna().any()
        ]
        if series_cols:
            st.line_chart(trend_df, x="Date", y=series_cols)

    perf = db.get_performance_diagnostics(user_id)
    _render_domain_breakdown(skills, perf)

    mock_attempts = db.list_mock_attempts(user_id)
    completed_non_retake = [
        ma for ma in mock_attempts if ma.status == "completed" and not ma.is_retake
    ]
    total_drills = db.count_drill_attempts(user_id)
    if completed_non_retake:
        last_mock_dt = max(
            _parse_utc(ma.completed_at or ma.started_at) for ma in completed_non_retake
        )
        drills_since_last_mock = db.count_drill_attempts(user_id, since=last_mock_dt)
    else:
        drills_since_last_mock = total_drills
    # shortcut: subskills_improved_50_since_last_mock=0 relies on the 30-drill threshold in v1, upgrade when score_snapshots persists per-subskill baseline Elo at mock completion
    readiness = evaluate_mock_readiness(
        diagnostic_completed=diagnostic_completed,
        total_drills=total_drills,
        completed_non_retake_mocks=len(completed_non_retake),
        drills_since_last_mock=drills_since_last_mock,
        subskills_improved_50_since_last_mock=0,
    )
    with st.container(border=True):
        st.subheader("Mock Exam Readiness")
        st.write(readiness.reason)
        if st.button("Open Timed Mocks", key="dash_open_mocks"):
            st.session_state["current_page"] = "Timed Mocks"
            st.rerun()
