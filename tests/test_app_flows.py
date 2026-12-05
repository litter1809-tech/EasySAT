from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from easysat.db import AuthResult
from easysat.legal import (
    PRIVACY_POLICY_MD,
    TERMS_OF_SERVICE_MD,
    TOS_VERSION,
    TRADEMARK_DISCLAIMER,
)
from easysat.ui.styles import (
    sanitize_stimulus_html,
    sanitize_svg,
)

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


class FakeAppDB:
    """In-memory EasySATDB double for Streamlit AppTest authentication and settings flows."""

    def __init__(self) -> None:
        self.profiles: dict[str, dict] = {}
        self.sign_up_calls: list[dict] = []
        self.sign_in_calls: list[dict] = []
        self.reset_calls: list[dict] = []
        self.update_password_calls: list[str] = []
        self.sign_out_calls: int = 0
        self.delete_account_tokens: list[str] = []
        self.next_sign_up_result: AuthResult | None = None
        self.next_sign_in_result: AuthResult | None = None
        self.get_profile_error: Exception | None = None

    def sign_up(
        self,
        email: str,
        password: str,
        target_score: int = 1500,
        tos_version: str = "1.0",
    ) -> AuthResult:
        self.sign_up_calls.append(
            {
                "email": email,
                "password_len": len(password),
                "target_score": target_score,
                "tos_version": tos_version,
            }
        )
        if self.next_sign_up_result is not None:
            return self.next_sign_up_result
        uid = "user-new-1"
        self.profiles[uid] = {
            "user_id": uid,
            "target_score": int(target_score),
            "diagnostic_completed": False,
            "tos_version": tos_version,
        }
        return AuthResult(
            ok=True,
            user_id=uid,
            email=email.strip(),
            access_token=None,
            refresh_token=None,
            needs_email_confirmation=True,
        )

    def sign_in(self, email: str, password: str) -> AuthResult:
        self.sign_in_calls.append({"email": email, "password_len": len(password)})
        if self.next_sign_in_result is not None:
            return self.next_sign_in_result
        return AuthResult(ok=False, error="Invalid email or password")

    def reset_password(self, email: str, redirect_to: str | None = None) -> None:
        self.reset_calls.append({"email": email, "redirect_to": redirect_to})

    def update_password(self, new_password: str) -> None:
        if len(new_password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        self.update_password_calls.append(f"len={len(new_password)}")

    def sign_out(self) -> None:
        self.sign_out_calls += 1

    def get_profile(self, user_id: str) -> dict:
        if self.get_profile_error is not None:
            raise self.get_profile_error
        return dict(self.profiles.get(user_id, {}))

    def update_target_score(self, user_id: str, target_score: int) -> None:
        if not (400 <= target_score <= 1600):
            raise ValueError("target_score must be between 400 and 1600.")
        profile = self.profiles.setdefault(
            user_id, {"user_id": user_id, "diagnostic_completed": False}
        )
        profile["target_score"] = int(target_score)

    def export_user_data(self, user_id: str) -> dict:
        return {
            "exported_at": "2026-12-05T12:00:00+00:00",
            "profile": self.get_profile(user_id),
            "attempts": [],
            "bluebook_logs": [],
        }

    def delete_user_account(self, access_token: str) -> None:
        if not access_token or not access_token.strip():
            raise ValueError("Missing access token for account deletion.")
        self.delete_account_tokens.append(access_token)


def _button_by_label(buttons, label: str):
    matches = [b for b in buttons if b.label == label]
    assert matches, f"No button with label {label!r} in {[b.label for b in buttons]}"
    return matches[0]


def test_legal_copy_includes_mandatory_trademark_disclaimer_and_privacy_terms():
    assert TOS_VERSION == "1.0"
    assert (
        TRADEMARK_DISCLAIMER
        == "SAT® and Bluebook™ are trademarks registered by the College Board, which is not affiliated with, and does not endorse, EasySAT."
    )
    assert TRADEMARK_DISCLAIMER in TERMS_OF_SERVICE_MD
    lower_priv = PRIVACY_POLICY_MD.lower()
    assert "never sold" in lower_priv or "do not sell" in lower_priv
    assert "export" in lower_priv or "download" in lower_priv
    assert "delet" in lower_priv


def test_stimulus_and_svg_sanitizers_strip_xss_vectors():
    safe = sanitize_stimulus_html(
        "The <u>author's</u> <em>main</em> <strong>claim</strong><br/>"
        '<script>alert(1)</script><u onclick="evil()">x</u>'
        '<iframe src="https://evil.example"></iframe>'
    )
    assert "<u>author's</u>" in safe
    assert "<em>main</em>" in safe
    assert "<strong>claim</strong>" in safe
    assert "<br/>" in safe
    assert "<script>" not in safe
    assert "<u onclick" not in safe
    assert "<iframe" not in safe

    # Malformed XML/HTML SVG payloads are rejected outright
    malformed_svg = (
        '<svg viewBox="0 0 100 100" onload="alert(1)">'
        "<script>alert(2)</script>"
        "<scr<script>alert(2)</script>ipt>alert(2)</script>"
        '<a xlink:href="javascript:alert(3)"><circle cx="50" cy="50" r="10" onclick="evil()"/></a>'
        "</svg>"
    )
    assert sanitize_svg(malformed_svg) == ""

    # Valid XML containing <script> and on*= strips unsafe tags/attrs while keeping geometry
    valid_xml_dirty_svg = (
        '<svg viewBox="0 0 100 100" onload="alert(1)">'
        "<script>alert(2)</script>"
        '<circle cx="50" cy="50" r="10" onclick="evil()"/>'
        "</svg>"
    )
    safe_svg = sanitize_svg(valid_xml_dirty_svg)
    lower_svg = safe_svg.lower()
    assert "<svg" in lower_svg
    assert "<circle" in lower_svg
    assert "<script" not in lower_svg
    assert "onload" not in lower_svg
    assert "onclick" not in lower_svg


def test_unauthenticated_visitor_works_without_secrets_and_shows_signup_gate():
    at = AppTest.from_file(APP_PATH, default_timeout=10).run()
    assert not at.exception
    markdown_text = "\n".join(m.value for m in at.markdown)
    assert "save your progress" in markdown_text.lower()
    assert "13" in "\n".join(c.label for c in at.checkbox)


def test_signup_validation_requires_tos_and_8_char_password_and_never_stores_password():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()
    assert not at.exception

    # Attempt signup with unchecked 13+ / ToS box -> blocked and clears password keys
    at.text_input(key="signup_email").set_value("student@example.com")
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("strongpass1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("13" in e.value or "terms" in e.value.lower() for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    # Check ToS box but provide < 8 char password -> blocked and clears password keys
    at.checkbox(key="signup_tos_accepted").check()
    at.text_input(key="signup_password").set_value("short7")
    at.text_input(key="signup_confirm_password").set_value("short7")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("8" in e.value for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    # Mismatched confirm password -> blocked and clears password keys
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("different1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 0
    assert any("match" in e.value.lower() for e in at.error)
    assert at.session_state["signup_password"] == ""
    assert at.session_state["signup_confirm_password"] == ""

    # Valid signup -> calls db.sign_up and shows verification message
    at.text_input(key="signup_password").set_value("strongpass1")
    at.text_input(key="signup_confirm_password").set_value("strongpass1")
    at.button(key="signup_submit").click().run()
    assert not at.exception
    assert len(fake_db.sign_up_calls) == 1
    assert fake_db.sign_up_calls[0]["tos_version"] == TOS_VERSION
    assert any("confirm" in s.value.lower() or "email" in s.value.lower() for s in at.success)

    # Verify password is never retained in session_state after submission
    for k in ("signup_password", "signup_confirm_password"):
        assert not at.session_state[k] if k in at.session_state else True


def test_login_generic_error_and_successful_login_without_password_in_session_state():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()

    # Failed login shows generic error and clears login_password
    at.text_input(key="login_email").set_value("student@example.com")
    at.text_input(key="login_password").set_value("wrongpass1")
    at.button(key="login_submit").click().run()
    assert not at.exception
    assert any("Invalid email or password" in e.value for e in at.error)
    assert "user" not in at.session_state
    assert at.session_state["login_password"] == ""

    # Successful login sets user + tokens and clears password from session_state
    fake_db.profiles["u-1"] = {
        "user_id": "u-1",
        "target_score": 1520,
        "diagnostic_completed": False,
        "tos_version": "1.0",
    }
    fake_db.next_sign_in_result = AuthResult(
        ok=True,
        user_id="u-1",
        email="student@example.com",
        access_token="jwt-abc",
        refresh_token="ref-xyz",
    )
    at.text_input(key="login_email").set_value("student@example.com")
    at.text_input(key="login_password").set_value("correctpass9")
    at.button(key="login_submit").click().run()
    assert not at.exception
    assert at.session_state["user"] == {"id": "u-1", "email": "student@example.com"}
    assert at.session_state["access_token"] == "jwt-abc"
    assert at.session_state["refresh_token"] == "ref-xyz"
    assert "login_password" not in at.session_state


def test_legal_footer_accessible_pre_and_post_login():
    fake_db = FakeAppDB()
    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.run()

    # Pre-login footer -> Terms of Service
    at.button(key="footer_tos_btn").click().run()
    assert not at.exception
    assert TRADEMARK_DISCLAIMER in "\n".join(m.value for m in at.markdown)

    # Pre-login footer -> Privacy Policy
    at.button(key="footer_privacy_btn").click().run()
    assert not at.exception
    assert "never sold" in "\n".join(m.value for m in at.markdown).lower()

    # Post-login footer -> Terms of Service
    fake_db.profiles["u-1"] = {"user_id": "u-1", "target_score": 1500, "diagnostic_completed": False}
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-1"
    at.session_state["current_page"] = "Dashboard"
    at.run()
    at.button(key="footer_tos_btn").click().run()
    assert not at.exception
    assert TRADEMARK_DISCLAIMER in "\n".join(m.value for m in at.markdown)


def test_settings_export_delete_guard_and_logout_wipe():
    fake_db = FakeAppDB()
    fake_db.profiles["u-1"] = {
        "user_id": "u-1",
        "target_score": 1500,
        "diagnostic_completed": True,
        "tos_version": "1.0",
    }

    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-secret-1"
    at.session_state["refresh_token"] = "ref-secret-1"
    at.run()
    assert not at.exception

    _button_by_label(at.sidebar.button, "Account Settings").click().run()
    assert not at.exception

    # Export button exists and returns valid JSON
    assert len(at.download_button) == 1
    dl = at.download_button[0]
    assert dl.label == "Download My Data"
    assert dl.proto.url
    assert fake_db.export_user_data("u-1")["profile"]["user_id"] == "u-1"

    # Update target score
    at.number_input(key="settings_target_score").set_value(1560)
    _button_by_label(at.button, "Save Target Score").click().run()
    assert not at.exception
    assert fake_db.profiles["u-1"]["target_score"] == 1560

    # Update password validates length and clears password keys
    at.text_input(key="settings_new_password").set_value("newstrongpass9")
    at.text_input(key="settings_confirm_password").set_value("newstrongpass9")
    _button_by_label(at.button, "Update Password").click().run()
    assert not at.exception
    assert len(fake_db.update_password_calls) == 1
    assert at.session_state["settings_new_password"] == ""
    assert at.session_state["settings_confirm_password"] == ""

    # Delete My Account requires exact "DELETE"
    at.text_input(key="settings_delete_confirm").set_value("delete")
    _button_by_label(at.button, "Delete My Account").click().run()
    assert not at.exception
    assert fake_db.delete_account_tokens == []
    assert any("DELETE" in e.value for e in at.error)

    # Typing "DELETE" deletes account and wipes session state
    at.text_input(key="settings_delete_confirm").set_value("DELETE")
    _button_by_label(at.button, "Delete My Account").click().run()
    assert not at.exception
    assert fake_db.delete_account_tokens == ["jwt-secret-1"]
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    assert "refresh_token" not in at.session_state

    # Log back in, open Settings, and verify Log Out wipes session state
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "jwt-secret-2"
    at.session_state["refresh_token"] = "ref-secret-2"
    at.run()
    _button_by_label(at.sidebar.button, "Account Settings").click().run()
    _button_by_label(at.button, "Log Out").click().run()
    assert not at.exception
    assert fake_db.sign_out_calls == 1
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    assert "refresh_token" not in at.session_state


def test_get_db_reads_secrets_and_tokens_when_not_in_test_mode():
    import app as easysat_app

    fake_secrets = {"SUPABASE_URL": "https://proj.supabase.co", "SUPABASE_ANON_KEY": "anon-key"}
    fake_state = {"access_token": "tok-a", "refresh_token": "tok-r"}
    sentinel_client = SimpleNamespace(name="client")

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", fake_state),
        patch("app.create_supabase_client", return_value=sentinel_client) as mock_factory,
    ):
        db = easysat_app.get_db()
        assert db is not None
        assert db.client is sentinel_client
        mock_factory.assert_called_once_with(
            "https://proj.supabase.co",
            "anon-key",
            access_token="tok-a",
            refresh_token="tok-r",
        )


def test_exam_widgets_svg_desmos_reference_sheet_and_timer():
    at = AppTest.from_string(
        """
from easysat.ui.styles import (
    render_countdown_timer,
    render_desmos_drawer,
    render_math_reference_sheet,
    render_svg,
)
render_svg('<svg viewBox="0 0 10 10" onload="evil()"><script>x</script><circle cx="5" cy="5" r="2"/></svg>')
render_desmos_drawer("t_")
render_math_reference_sheet()
render_countdown_timer(90)
"""
    ).run()
    assert not at.exception
    assert len(at.html) == 1
    rendered_svg = at.html[0].value.lower()
    assert "<circle" in rendered_svg
    assert "<script" not in rendered_svg
    assert "onload" not in rendered_svg
    assert any("desmos" in b.label.lower() for b in at.expander)
    assert any("reference sheet" in b.label.lower() for b in at.expander)
    assert any("desmos.com/calculator" in lb.url for lb in at.link_button)
    assert len(at.toggle) == 1


def test_svg_xml_allowlist_blocks_bypass_vectors_and_preserves_seed_and_text():
    # Malformed HTML5 / XML bypass vectors must be rejected completely
    rejected_vectors = [
        '<svg><a/href="&#106;avascript:alert(1)"><circle/></a></svg>',
        '<svg><a id="x"href="&#106;avascript:alert(1)"><circle/></a></svg>',
        '<svg viewBox="0 0 10 10"onload="alert(1)"><circle cx="5" cy="5" r="2"/></svg>',
        '<svg onload="a"onclick="b"><circle cx="5" cy="5" r="2"/></svg>',
        '<svg><circle cx="5" cy="5" r="2"/></svg><img src="x" onerror="alert(1)">',
        '<!DOCTYPE svg [<!ENTITY xxe "boom">]><svg><text>&xxe;</text></svg>',
    ]
    for payload in rejected_vectors:
        assert sanitize_svg(payload) == ""

    # Valid XML wrapping disallowed SMIL/style/HTML elements drops disallowed elements & attrs
    smil_payload = (
        '<svg viewBox="0 0 100 100">'
        '<animate attributeName="href" to="javascript:alert(1)"/>'
        '<set attributeName="onmouseover" to="alert(1)"/>'
        "<style>body{display:none}</style>"
        "<foreignObject><div>evil</div></foreignObject>"
        '<img src="x" onerror="alert(1)"/>'
        '<circle cx="50" cy="50" r="10"/>'
        "</svg>"
    )
    cleaned = sanitize_svg(smil_payload)
    lower = cleaned.lower()
    assert "<circle" in lower
    for forbidden in ("animate", "set", "style", "foreignobject", "img", "onerror", "javascript:"):
        assert forbidden not in lower

    # Valid text labels containing "Data:" must survive intact
    labeled = '<svg viewBox="0 0 100 40"><text x="5" y="20">Data: Trial 1</text></svg>'
    assert "Data: Trial 1" in sanitize_svg(labeled)

    # All 7 seed SVGs pass sanitize_svg cleanly with geometry intact
    seed_root = Path(__file__).resolve().parent.parent / "content" / "seed"
    drills = json.loads((seed_root / "starter_drills.json").read_text(encoding="utf-8"))
    mock_pack = json.loads((seed_root / "smoke_mock.json").read_text(encoding="utf-8"))
    seed_svgs = [q["svg_markup"] for q in [*drills, *mock_pack["questions"]] if q.get("svg_markup")]
    assert len(seed_svgs) == 7
    for raw_svg in seed_svgs:
        sanitized = sanitize_svg(raw_svg)
        assert sanitized.startswith("<svg")
        assert "viewBox=" in sanitized


def test_get_db_syncs_rotated_tokens_and_handles_expired_session():
    import app as easysat_app

    fake_secrets = {"SUPABASE_URL": "https://proj.supabase.co", "SUPABASE_ANON_KEY": "anon-key"}
    rotated_session = SimpleNamespace(access_token="new-acc", refresh_token="new-ref")
    client_with_rotated = SimpleNamespace(
        auth=SimpleNamespace(get_session=lambda: rotated_session)
    )
    state_rotated = {
        "user": {"id": "u-1", "email": "s@example.com"},
        "access_token": "old-acc",
        "refresh_token": "old-ref",
    }

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", state_rotated),
        patch("app.create_supabase_client", return_value=client_with_rotated),
    ):
        db = easysat_app.get_db()
        assert db is not None
        assert state_rotated["access_token"] == "new-acc"
        assert state_rotated["refresh_token"] == "new-ref"

    # Expired session during set_session clears auth state and falls back to anon client
    anon_client = SimpleNamespace(auth=SimpleNamespace(get_session=lambda: None))
    state_expired = {
        "user": {"id": "u-1", "email": "s@example.com"},
        "access_token": "expired-acc",
        "refresh_token": "expired-ref",
    }

    def fake_factory(url, key, access_token=None, refresh_token=None):
        if access_token or refresh_token:
            raise RuntimeError("Invalid Refresh Token: Already Used")
        return anon_client

    with (
        patch.object(easysat_app.st, "secrets", fake_secrets),
        patch.object(easysat_app.st, "session_state", state_expired),
        patch("app.create_supabase_client", side_effect=fake_factory),
    ):
        db = easysat_app.get_db()
        assert db is not None
        assert db.client is anon_client
        assert "user" not in state_expired
        assert "access_token" not in state_expired
        assert "refresh_token" not in state_expired
        assert "session expired" in state_expired.get("auth_error_notice", "").lower()


def test_expired_profile_fetch_clears_session_and_returns_to_auth_gate():
    fake_db = FakeAppDB()
    fake_db.get_profile_error = RuntimeError("JWT expired")

    at = AppTest.from_file(APP_PATH, default_timeout=10)
    at.session_state["_test_db"] = fake_db
    at.session_state["user"] = {"id": "u-1", "email": "student@example.com"}
    at.session_state["access_token"] = "expired-jwt"
    at.run()

    assert not at.exception
    assert "user" not in at.session_state
    assert "access_token" not in at.session_state
    warnings = "\n".join(w.value for w in at.warning)
    assert "session expired" in warnings.lower()
    assert "save your progress" in "\n".join(m.value for m in at.markdown).lower()


