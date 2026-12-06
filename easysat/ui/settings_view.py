"""Account Settings view: target score, password change, JSON export, logout, and deletion."""

from __future__ import annotations

import json

import streamlit as st

from easysat.db import EasySATDB
from easysat.legal import TOS_VERSION
from easysat.ui.auth_view import clear_auth_session_state


def render_settings(db: EasySATDB, user: dict, profile: dict) -> None:
    """Render account preferences, study data export, logout, and permanent deletion."""
    st.header("Account Settings")
    st.caption(
        f"Signed in as **{user.get('email', '')}** · "
        f"Terms v{profile.get('tos_version', TOS_VERSION)}"
    )

    st.subheader("Target Score")
    current_target = int(profile.get("target_score", 1500) or 1500)
    clamped_target = max(400, min(1600, current_target))
    with st.form("settings_target_form", border=False):
        new_target = st.number_input(
            "Target SAT Score",
            min_value=400,
            max_value=1600,
            value=clamped_target,
            step=10,
            key="settings_target_score",
        )
        if st.form_submit_button("Save Target Score", key="settings_save_target"):
            try:
                db.update_target_score(user["id"], int(new_target))
                profile["target_score"] = int(new_target)
                st.success("Target score updated.")
            except Exception:
                st.error("Unable to update target score. Please try again.")

    st.divider()

    st.subheader("Change Password")
    pw_notice = st.session_state.pop("settings_pw_notice", None)
    if pw_notice:
        kind, msg = pw_notice
        if kind == "success":
            st.success(msg)
        else:
            st.error(msg)

    def _handle_password_update() -> None:
        new_pw = str(st.session_state.get("settings_new_password", ""))
        confirm_pw = str(st.session_state.get("settings_confirm_password", ""))
        st.session_state["settings_new_password"] = ""
        st.session_state["settings_confirm_password"] = ""
        if len(new_pw) < 8:
            st.session_state["settings_pw_notice"] = (
                "error",
                "Password must be at least 8 characters.",
            )
            return
        if new_pw != confirm_pw:
            st.session_state["settings_pw_notice"] = ("error", "Passwords do not match.")
            return
        try:
            db.update_password(new_pw)
            st.session_state["settings_pw_notice"] = ("success", "Password updated.")
        except Exception:
            st.session_state["settings_pw_notice"] = (
                "error",
                "Unable to update password. Please sign in again and retry.",
            )

    with st.form("settings_password_form", border=False):
        st.text_input(
            "New Password (minimum 8 characters)",
            type="password",
            key="settings_new_password",
        )
        st.text_input(
            "Confirm New Password",
            type="password",
            key="settings_confirm_password",
        )
        st.form_submit_button(
            "Update Password",
            key="settings_update_pw",
            on_click=_handle_password_update,
        )

    st.divider()

    st.subheader("Export Study Data")
    st.write("Download a JSON copy of your profile, attempts, skill ratings, and Bluebook logs.")
    data_version = st.session_state.get("_data_version", 0)
    if st.session_state.get("settings_export_version") != data_version:
        st.session_state.pop("settings_export_json", None)
    if st.button("Prepare Export", key="settings_prepare_export"):
        try:
            export_payload = db.export_user_data(user["id"])
            st.session_state["settings_export_json"] = json.dumps(
                export_payload, indent=2, default=str
            )
            st.session_state["settings_export_version"] = data_version
        except Exception:
            st.error("Unable to prepare study data export right now.")
    export_json = st.session_state.get("settings_export_json")
    if isinstance(export_json, str):
        st.download_button(
            label="Download My Data",
            data=export_json,
            file_name="easysat-export.json",
            mime="application/json",
            key="settings_download_data",
        )

    st.divider()

    st.subheader("Session")
    if st.button("Log Out", key="settings_logout"):
        try:
            db.sign_out()
        except Exception:
            pass
        clear_auth_session_state()
        st.rerun()

    st.divider()

    st.subheader("Delete Account")
    st.warning(
        "Deleting your account permanently removes your email login and all study data. "
        "This action cannot be undone."
    )
    with st.form("settings_delete_form", border=False):
        confirm_delete = st.text_input(
            'Type "DELETE" to confirm account deletion',
            key="settings_delete_confirm",
        )
        if st.form_submit_button("Delete My Account", key="settings_delete_btn"):
            if confirm_delete.strip() != "DELETE":
                st.error('Please type "DELETE" exactly to confirm permanent account deletion.')
            else:
                token = str(st.session_state.get("access_token") or "")
                try:
                    db.delete_user_account(token)
                except ValueError:
                    st.error("Missing active session token. Please log in again before deleting.")
                except Exception:
                    st.error("Unable to delete account right now. Please try again.")
                else:
                    clear_auth_session_state()
                    st.rerun()
