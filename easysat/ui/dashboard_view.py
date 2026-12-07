"""Home Dashboard: estimated score, trend chart, domain mastery, and mock readiness."""

from __future__ import annotations

import concurrent.futures
from datetime import date, datetime, timezone
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from easysat.db import EasySATDB
from easysat.models import BluebookLog, ScoreEstimate, SkillState, parse_utc
from easysat.rating import estimate_scores
from easysat.taxonomy import DOMAINS, SUBSKILLS, format_label
from easysat.ui.styles import get_logo_data_uri


def _rating_to_difficulty(rating: float) -> float:
    return round(max(1.0, min(10.0, 1.0 + (rating - 900.0) / 100.0)), 1)


def _build_trend_dataframe(
    snapshots: list[dict[str, Any]],
    bluebook_logs: list[BluebookLog],
) -> pd.DataFrame:
    entries: list[tuple[datetime, str, int]] = []
    for snap in snapshots:
        total = snap.get("total_score")
        if total is None:
            continue
        entries.append((parse_utc(snap.get("created_at")), "EasySAT Estimate", int(total)))

    for log in bluebook_logs:
        entries.append(
            (parse_utc(log.taken_at), "Official Bluebook", int(log.rw_score + log.math_score))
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
        st.caption("Predicted Score")
        st.metric(
            "Estimated Digital SAT Score",
            f"{estimate.total_score} ± {estimate.total_uncertainty}",
        )
        st.caption(f"Target: {target_score}")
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

    with st.container(border=True):
        st.metric(
            "Reading & Writing",
            f"{estimate.rw_score} ± {estimate.rw_uncertainty}",
        )
    with st.container(border=True):
        st.metric(
            "Math",
            f"{estimate.math_score} ± {estimate.math_uncertainty}",
        )


def _render_domain_breakdown(
    skills: dict[str, SkillState], perf: dict[str, Any] | None = None
) -> None:
    st.subheader("Domain & Sub-skill Mastery")
    domain_accuracy: dict[str, tuple[int, int]] = (perf or {}).get("domain_accuracy") or {}
    subskill_accuracy: dict[str, tuple[int, int]] = (perf or {}).get("subskill_accuracy") or {}
    rw_trap_counts: dict[str, int] = (perf or {}).get("rw_trap_counts") or {}
    sec_rw = st.expander("Reading & Writing", expanded=False)
    sec_math = st.expander("Math", expanded=False)

    for spec in DOMAINS.values():
        target_section = sec_rw if spec.section == "rw" else sec_math
        domain_subs = [s for s in SUBSKILLS.values() if s.domain == spec.slug]
        sub_states = [skills[s.slug] for s in domain_subs if s.slug in skills]
        attempted_states = [st_obj for st_obj in sub_states if st_obj.attempts_count > 0]

        total_attempts = sum(st_obj.attempts_count for st_obj in sub_states)
        mean_rating = (
            sum(st_obj.rating for st_obj in attempted_states) / len(attempted_states)
            if attempted_states
            else 1250.0
        )
        est_diff = _rating_to_difficulty(mean_rating)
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
        diff_text = f"Difficulty {est_diff:.1f}/10" if attempted_states else "Baseline (4.5/10)"

        with target_section:
            with st.container(border=True):
                st.markdown(f"**{spec.label}**")
                st.caption(
                    f"{diff_text} · Accuracy: {acc_text} · Attempts: {total_attempts} · "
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
                            sub_diff = _rating_to_difficulty(st_obj.rating)
                            streak_note = (
                                f" · {st_obj.recent_misses_streak} miss streak"
                                if st_obj.recent_misses_streak > 0
                                else ""
                            )
                            acc_part = f"Accuracy {sub_acc_text}, " if sub_acc_text else ""
                            st.caption(
                                f"- {sub.label}: {sub_diff:.1f}/10, {acc_part}"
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
        with sec_rw:
            with st.container(border=True):
                st.markdown("**Top R&W Trap Types Missed**")
                for trap, count in list(rw_trap_counts.items())[:5]:
                    label = format_label(trap)
                    noun = "miss" if count == 1 else "misses"
                    col_trap, col_btn = st.columns(
                        [0.75, 0.25], vertical_alignment="center", gap="small"
                    )
                    with col_trap:
                        st.markdown(f"**{label}** · {count} {noun}")
                    with col_btn:
                        if st.button(
                            "Try Similar",
                            key=f"dash_try_trap_{trap}",
                            type="secondary",
                            use_container_width=True,
                        ):
                            st.session_state["drill_preset_trap"] = trap
                            st.session_state["current_page"] = "Adaptive Drills"
                            st.rerun()


def _render_bluebook_card(bluebook_logs: list[BluebookLog]) -> None:
    with st.container(border=True):
        st.markdown("**Official Bluebook Companion**")
        if bluebook_logs:
            latest = bluebook_logs[0]
            latest_total = int(latest.rw_score) + int(latest.math_score)
            st.caption(
                f"Logged {len(bluebook_logs)} official Bluebook test(s). Latest: {latest.test_name} ({latest_total})."
            )
        else:
            st.caption(
                "Take official practice tests in College Board's Bluebook app and log your scores here."
            )
        if st.button("Open Bluebook Tracker", key="dash_open_bluebook"):
            st.session_state["current_page"] = "Bluebook Tracker"
            st.rerun()


def _format_sprint_best(entry: dict | None) -> str:
    if not isinstance(entry, dict) or entry.get("correct") is None:
        return "—"
    correct = int(entry["correct"])
    weighted = entry.get("weighted_score")
    avg_diff = entry.get("avg_difficulty")
    details: list[str] = []
    if weighted is not None:
        details.append(f"{float(weighted):g} pts")
    if avg_diff is not None:
        details.append(f"avg {float(avg_diff):.1f}/10")
    suffix = f" ({', '.join(details)})" if details else ""
    return f"{correct} correct{suffix}"


def _render_sprint_bests_card(profile: dict) -> None:
    bests = st.session_state.get("sprint_bests") or profile.get("sprint_bests_json") or {}
    math_text = _format_sprint_best(bests.get("math"))
    rw_text = _format_sprint_best(bests.get("rw"))
    with st.container(border=True):
        st.markdown("**5-Minute Sprint Bests**")
        st.caption(f"Math Best: {math_text} · R&W Best: {rw_text}")


def _render_study_goal_card(
    profile: dict,
    today_count: int,
) -> None:
    prefs = profile.get("study_prefs_json") or {}
    daily_goal = max(5, min(100, int(prefs.get("daily_goal", 15) or 15)))
    ratio = min(1.0, max(0.0, today_count / max(1, daily_goal)))
    raw_date = prefs.get("test_date")
    countdown_text = "No test date set (configure in Account Settings)."
    if isinstance(raw_date, str) and raw_date.strip():
        try:
            target_date = date.fromisoformat(raw_date.strip()[:10])
            days_left = (target_date - datetime.now(timezone.utc).date()).days
            if days_left > 0:
                countdown_text = f"{days_left} days until SAT ({target_date.isoformat()})"
            elif days_left == 0:
                countdown_text = "SAT test day is today!"
            else:
                countdown_text = f"SAT date passed ({target_date.isoformat()})"
        except ValueError:
            pass
    with st.container(border=True):
        st.markdown("**Daily Goal & Countdown**")
        st.caption(countdown_text)
        st.progress(ratio, text=f"Today: {today_count} / {daily_goal} questions")


def _render_recommended_next_step(skills: dict[str, SkillState]) -> None:
    attempted = [
        st_obj
        for st_obj in skills.values()
        if st_obj.attempts_count > 0 and st_obj.sub_skill in SUBSKILLS
    ]
    with st.container(border=True):
        st.markdown("**Recommended Next Step**")
        if attempted:
            weakest = min(
                attempted,
                key=lambda s: (s.rating, -s.recent_misses_streak, s.sub_skill),
            )
            sub_slug = weakest.sub_skill
            sub_label = SUBSKILLS[sub_slug].label
            st.caption(f"Strengthen **{sub_label}** with a quick lesson or timed blitz.")
            c1, c2 = st.columns(2, gap="small")
            with c1:
                if st.button("Open Course Lesson", key="dash_rec_course", use_container_width=True):
                    st.session_state["courses_preset_subskill"] = sub_slug
                    st.session_state["current_page"] = "Courses"
                    st.rerun()
            with c2:
                if st.button("5-Minute Blitz", key="dash_rec_blitz", use_container_width=True):
                    st.session_state["drill_preset_blitz_subskill"] = sub_slug
                    st.session_state["current_page"] = "Adaptive Drills"
                    st.rerun()
        else:
            st.caption("Start with **Desmos Mastery: Equations & Systems** to build speed.")
            if st.button("Open Desmos Mastery", key="dash_rec_desmos", use_container_width=True):
                st.session_state["courses_preset_desmos"] = "equations_systems"
                st.session_state["current_page"] = "Courses"
                st.rerun()


def _render_start_practice_button() -> None:
    if st.button(
        "Start Targeted Practice",
        type="primary",
        key="dash_start_practice",
        use_container_width=True,
    ):
        st.session_state["current_page"] = "Adaptive Drills"
        st.rerun()


def _set_dashboard_page(page_name: str) -> None:
    st.session_state["current_page"] = page_name


def _render_dashboard_nav(diagnostic_completed: bool) -> None:
    pages: list[str] = []
    if not diagnostic_completed:
        pages.append("Baseline Diagnostic")
    pages.extend(
        [
            "Adaptive Drills",
            "Courses",
            "Bluebook Tracker",
            "Suggestions",
            "Account Settings",
        ]
    )
    cols = st.columns(len(pages), gap="small")
    for col, page_name in zip(cols, pages):
        with col:
            st.button(
                page_name,
                key=f"nav_{page_name}",
                use_container_width=True,
                on_click=_set_dashboard_page,
                args=(page_name,),
            )


def render_dashboard(db: EasySATDB, user_id: str, profile: dict) -> None:
    """Render the Home Dashboard with score estimates, trends, mastery, and readiness."""
    logo_uri = get_logo_data_uri()
    if logo_uri:
        st.markdown(
            f'<div class="easysat-brand-row">'
            f'<img class="easysat-logo-inline" src="{logo_uri}" alt="EasySAT logo" />'
            f'<h2 style="margin: 0; font-size: 1.85rem; font-weight: 700; color: #0F172A;">Dashboard</h2>'
            f'</div>',
            unsafe_allow_html=True,
        )
    else:
        st.header("Dashboard")

    diagnostic_completed = bool(profile.get("diagnostic_completed", False))
    _render_dashboard_nav(diagnostic_completed)

    data_version = st.session_state.get("_data_version", 0)
    use_cache = st.session_state.get("_test_db") is None
    cache = st.session_state.get("_dashboard_cache")
    if (
        use_cache
        and isinstance(cache, dict)
        and cache.get("key") == (user_id, data_version)
    ):
        skills = cache["skills"]
        recent_b13 = cache["recent_b13"]
        rw_count, math_count = cache["counts"]
        snapshots = cache["snapshots"]
        bluebook_logs = cache["bluebook_logs"]
        perf = cache["perf"]
        today_count = cache.get("today_count", 0)
    else:
        if use_cache:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                f_skills = pool.submit(db.get_skill_states, user_id)
                f_b13 = pool.submit(db.get_recent_band13_outcomes, user_id)
                f_snaps = pool.submit(db.list_score_snapshots, user_id)
                f_bb = pool.submit(db.list_bluebook_logs, user_id)
                f_perf = pool.submit(db.get_performance_diagnostics, user_id)
                perf = f_perf.result()
                if "rw_count" in perf and "math_count" in perf:
                    rw_count = int(perf["rw_count"])
                    math_count = int(perf["math_count"])
                else:
                    rw_count, math_count = pool.submit(db.get_attempt_counts, user_id).result()
                if "today_count" in perf:
                    today_count = int(perf["today_count"])
                elif callable(getattr(db, "count_attempts_today", None)):
                    today_count = pool.submit(db.count_attempts_today, user_id).result()
                else:
                    today_count = 0
                skills = f_skills.result()
                recent_b13 = f_b13.result()
                snapshots = f_snaps.result()
                bluebook_logs = f_bb.result()
            st.session_state["_dashboard_cache"] = {
                "key": (user_id, data_version),
                "skills": skills,
                "recent_b13": recent_b13,
                "counts": (rw_count, math_count),
                "snapshots": snapshots,
                "bluebook_logs": bluebook_logs,
                "perf": perf,
                "today_count": today_count,
            }
        else:
            skills = db.get_skill_states(user_id)
            recent_b13 = db.get_recent_band13_outcomes(user_id)
            rw_count, math_count = db.get_attempt_counts(user_id)
            snapshots = db.list_score_snapshots(user_id)
            bluebook_logs = db.list_bluebook_logs(user_id)
            perf = db.get_performance_diagnostics(user_id)
            today_count = (
                db.count_attempts_today(user_id)
                if callable(getattr(db, "count_attempts_today", None))
                else 0
            )

    estimate = estimate_scores(skills, recent_b13, rw_count, math_count)
    target_score = int(profile.get("target_score", 1500) or 1500)
    diagnostic_completed = bool(profile.get("diagnostic_completed", False))
    trend_df = _build_trend_dataframe(snapshots, bluebook_logs)
    series_cols = [
        col
        for col in ("EasySAT Estimate", "Official Bluebook")
        if not trend_df.empty and trend_df[col].notna().any()
    ]

    if estimate.unlocked or series_cols:
        col_scores, col_chart = st.columns([1, 1.5], gap="large")
        with col_scores:
            _render_score_section(
                estimate=estimate,
                target_score=target_score,
                rw_count=rw_count,
                math_count=math_count,
                diagnostic_completed=diagnostic_completed,
            )
            _render_start_practice_button()
            _render_study_goal_card(profile, today_count)
        with col_chart:
            with st.container(border=True):
                st.subheader("Score Trend")
                if series_cols:
                    melted = trend_df.melt(
                        id_vars=["Date"],
                        value_vars=series_cols,
                        var_name="Series",
                        value_name="Score",
                    ).dropna(subset=["Score"])
                    chart = (
                        alt.Chart(melted)
                        .mark_line(point=True)
                        .encode(
                            x=alt.X("Date:N", sort=None, title="Date"),
                            y=alt.Y(
                                "Score:Q",
                                scale=alt.Scale(domain=[400, 1600], clamp=True),
                                title="Score (400–1600)",
                            ),
                            color=alt.Color("Series:N", title=""),
                        )
                        .properties(height=300)
                    )
                    st.altair_chart(chart, use_container_width=True)
                else:
                    st.caption(
                        "Your score progression graph will appear here after your first diagnostic snapshot or Bluebook log."
                    )
            _render_bluebook_card(bluebook_logs)
            _render_sprint_bests_card(profile)
            _render_recommended_next_step(skills)
    else:
        _render_score_section(
            estimate=estimate,
            target_score=target_score,
            rw_count=rw_count,
            math_count=math_count,
            diagnostic_completed=diagnostic_completed,
        )
        _render_start_practice_button()
        _render_study_goal_card(profile, today_count)
        _render_bluebook_card(bluebook_logs)
        _render_sprint_bests_card(profile)
        _render_recommended_next_step(skills)

    _render_domain_breakdown(skills, perf)
