from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tools.content_pipeline import __main__ as cli
from tools.content_pipeline.prompts import (
    build_author_prompt,
    build_blind_verifier_prompt,
)
from tools.content_pipeline.publisher import (
    create_admin_client,
    publish_drill_pack,
    publish_micro_lessons,
    publish_mock_pack,
    publish_seed_directory,
)
from tools.content_pipeline.validator import (
    ValidationReport,
    normalize_question_text,
    validate_draft_batch,
)

SAMPLE_MCQ = {
    "id": "11111111-1111-4111-8111-111111111111",
    "pool": "drill",
    "section": "math",
    "domain": "algebra",
    "sub_skill": "linear_eq_one_var",
    "band": 4,
    "format": "mcq",
    "stimulus_md": "",
    "svg_markup": None,
    "prompt_md": "If $3x + 2 = 11$, what is $2x$?",
    "choices": [
        {
            "key": "A",
            "text": "3",
            "trap_type": "solved_wrong_target",
            "why_wrong": "Gives x instead of 2x.",
        },
        {"key": "B", "text": "6", "trap_type": None, "why_wrong": None},
        {
            "key": "C",
            "text": "9",
            "trap_type": "arithmetic",
            "why_wrong": "Multiplied by 3 instead of 2.",
        },
        {
            "key": "D",
            "text": "11",
            "trap_type": "copied_constant",
            "why_wrong": "Copied the right-hand side constant.",
        },
    ],
    "correct_answer": "B",
    "accepted_spr_answers": None,
    "explanation_core": "Solve for x first, then double it.",
    "explanation_steps": "1. $3x = 9$ so $x = 3$.\n2. $2x = 6$.",
    "desmos_tip": "Graph y=3x+2 and y=11, intersect at x=3.",
    "target_seconds": 50,
    "blueprint_tag": "alg-lin-b4",
    "status": "active",
}

SAMPLE_SPR = {
    "id": "22222222-2222-4222-8222-222222222222",
    "pool": "drill",
    "section": "math",
    "domain": "algebra",
    "sub_skill": "linear_eq_one_var",
    "band": 5,
    "format": "spr",
    "stimulus_md": "A line passes through $(0, 1)$ and $(3, 3)$.",
    "svg_markup": None,
    "prompt_md": "What is the slope of the line?",
    "choices": None,
    "correct_answer": "2/3",
    "accepted_spr_answers": ["2/3", ".6667"],
    "explanation_core": "Use slope formula (y2 - y1) / (x2 - x1).",
    "explanation_steps": "1. $(3 - 1) / (3 - 0) = 2/3$.",
    "desmos_tip": None,
    "target_seconds": 45,
    "blueprint_tag": "alg-slope-b5",
    "status": "active",
}


class _FakeTableQuery:
    def __init__(self, store: dict[str, list[dict]], table: str) -> None:
        self._store = store
        self._table = table
        self._rows: list[dict] = []
        self._on_conflict: str | None = None

    def upsert(self, rows: list[dict] | dict, on_conflict: str | None = None) -> _FakeTableQuery:
        self._rows = [rows] if isinstance(rows, dict) else list(rows)
        self._on_conflict = on_conflict
        return self

    def execute(self) -> SimpleNamespace:
        existing = self._store.setdefault(self._table, [])
        conflict_cols = [c.strip() for c in (self._on_conflict or "id").split(",")]
        for row in self._rows:
            key = tuple(row.get(c) for c in conflict_cols)
            replaced = False
            for idx, cur in enumerate(existing):
                if tuple(cur.get(c) for c in conflict_cols) == key:
                    existing[idx] = dict(row)
                    replaced = True
                    break
            if not replaced:
                existing.append(dict(row))
        return SimpleNamespace(data=list(self._rows))


class _FakeAdminClient:
    def __init__(self) -> None:
        self.store: dict[str, list[dict]] = {}
        self.calls: list[tuple[str, str | None, int]] = []

    def table(self, name: str) -> _FakeTableQuery:
        query = _FakeTableQuery(self.store, name)
        orig_upsert = query.upsert

        def tracked_upsert(rows, on_conflict=None):
            res = orig_upsert(rows, on_conflict=on_conflict)
            count = 1 if isinstance(rows, dict) else len(rows)
            self.calls.append((name, on_conflict, count))
            return res

        query.upsert = tracked_upsert  # type: ignore[method-assign]
        return query


def test_zero_paid_llm_sdk_and_streamlit_imports():
    forbidden = {"openai", "anthropic", "google", "google.genai", "litellm", "cohere", "streamlit"}
    pkg_dir = Path("tools/content_pipeline")
    for py_file in pkg_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, (
                        f"Forbidden SDK import {alias.name} in {py_file}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, (
                    f"Forbidden SDK import {node.module} in {py_file}"
                )


def test_blind_verifier_prompt_strips_all_answer_and_explanation_fields():
    prompt = build_blind_verifier_prompt([SAMPLE_MCQ, SAMPLE_SPR])
    forbidden_tokens = [
        "correct_answer",
        "accepted_spr_answers",
        "explanation_core",
        "explanation_steps",
        "desmos_tip",
        "why_wrong",
        "trap_type",
        "Gives x instead of 2x",
        "Multiplied by 3 instead of 2",
        "Copied the right-hand side constant",
        "Solve for x first, then double it.",
        "Graph y=3x+2 and y=11",
        "solved_wrong_target",
        "copied_constant",
        "Use slope formula",
        ".6667",
        "2/3",
    ]
    for token in forbidden_tokens:
        assert token not in prompt

    assert SAMPLE_MCQ["id"] in prompt
    assert SAMPLE_MCQ["prompt_md"] in prompt
    assert SAMPLE_SPR["id"] in prompt
    assert SAMPLE_SPR["prompt_md"] in prompt
    assert '"key": "A"' in prompt
    assert '"text": "6"' in prompt


def test_author_prompt_includes_schema_and_copyright_rule():
    text = build_author_prompt(
        "drill", "rw", "craft_and_structure", "words_in_context", 6, "mcq", 5
    )
    lower = text.lower()
    assert "original" in lower
    assert "never copy" in lower
    assert "words_in_context" in text
    assert "craft_and_structure" in text
    assert "explanation_core" in text
    assert "280" in text
    assert "trap_type" in text

    with pytest.raises(ValueError):
        build_author_prompt("drill", "rw", "algebra", "linear_eq_one_var", 4, "mcq", 2)
    with pytest.raises(ValueError):
        build_author_prompt("drill", "rw", "craft_and_structure", "words_in_context", 4, "spr", 2)


def test_validate_draft_batch_passes_and_rejects_blind_ambiguity_and_duplicates():
    rep_ok = validate_draft_batch(
        [SAMPLE_MCQ, SAMPLE_SPR],
        blind_answers={
            SAMPLE_MCQ["id"]: {"answer": "B", "ambiguous": False},
            SAMPLE_SPR["id"]: {"answer": ".6667", "ambiguous": False},
        },
    )
    assert isinstance(rep_ok, ValidationReport)
    assert len(rep_ok.passed) == 2
    assert len(rep_ok.rejected) == 0

    rep_mismatch = validate_draft_batch(
        [SAMPLE_MCQ],
        blind_answers={SAMPLE_MCQ["id"]: {"answer": "A", "ambiguous": False}},
    )
    assert len(rep_mismatch.passed) == 0
    assert len(rep_mismatch.rejected) == 1

    rep_missing_blind = validate_draft_batch([SAMPLE_MCQ], blind_answers={})
    assert len(rep_missing_blind.passed) == 0
    assert len(rep_missing_blind.rejected) == 1

    rep_ambig = validate_draft_batch(
        [SAMPLE_MCQ],
        blind_answers={SAMPLE_MCQ["id"]: {"answer": "B", "ambiguous": True}},
    )
    assert len(rep_ambig.passed) == 0
    assert len(rep_ambig.rejected) == 1

    # Duplicate within batch (even with different ID and whitespace variance)
    dup_item = {
        **SAMPLE_MCQ,
        "id": "33333333-3333-4333-8333-333333333333",
        "prompt_md": "  if   $3x + 2 = 11$,  what is $2x$? ",
    }
    rep_dup = validate_draft_batch([SAMPLE_MCQ, dup_item])
    assert len(rep_dup.passed) == 1
    assert len(rep_dup.rejected) == 1

    # Duplicate against existing_prompts
    existing = {normalize_question_text(SAMPLE_MCQ["stimulus_md"], SAMPLE_MCQ["prompt_md"])}
    rep_existing_dup = validate_draft_batch([SAMPLE_MCQ], existing_prompts=existing)
    assert len(rep_existing_dup.passed) == 0
    assert len(rep_existing_dup.rejected) == 1


def test_validate_draft_batch_enforces_explanation_cap_and_spr_rules():
    exactly_280 = {**SAMPLE_MCQ, "explanation_core": "x" * 280}
    assert len(validate_draft_batch([exactly_280]).passed) == 1

    too_long = {**SAMPLE_MCQ, "explanation_core": "x" * 281}
    rep_long = validate_draft_batch([too_long])
    assert len(rep_long.passed) == 0
    assert len(rep_long.rejected) == 1

    bad_spr_zero_div = {
        **SAMPLE_SPR,
        "correct_answer": "1/0",
        "accepted_spr_answers": ["1/0"],
    }
    assert len(validate_draft_batch([bad_spr_zero_div]).rejected) == 1

    bad_spr_alpha = {
        **SAMPLE_SPR,
        "correct_answer": "2/3",
        "accepted_spr_answers": ["2/3", "abc"],
    }
    assert len(validate_draft_batch([bad_spr_alpha]).rejected) == 1

    bad_spr_overlength = {
        **SAMPLE_SPR,
        "correct_answer": "0.666667",
        "accepted_spr_answers": ["0.666667"],
    }
    assert len(validate_draft_batch([bad_spr_overlength]).rejected) == 1

    spr_blind_wrong = validate_draft_batch(
        [SAMPLE_SPR],
        blind_answers={SAMPLE_SPR["id"]: {"answer": "0.5", "ambiguous": False}},
    )
    assert len(spr_blind_wrong.rejected) == 1


def test_publisher_maps_choices_json_and_upserts_idempotently(tmp_path: Path):
    client = _FakeAdminClient()

    drills_path = tmp_path / "starter_drills.json"
    drills_path.write_text(json.dumps([SAMPLE_MCQ, SAMPLE_SPR]), encoding="utf-8")

    count1 = publish_drill_pack(client, drills_path)
    count2 = publish_drill_pack(client, drills_path)
    assert count1 == 2
    assert count2 == 2
    assert len(client.store["questions"]) == 2
    mcq_row = client.store["questions"][0]
    assert "choices_json" in mcq_row
    assert "choices" not in mcq_row
    assert "created_at" not in mcq_row
    assert len(mcq_row["choices_json"]) == 4

    lessons_path = tmp_path / "micro_lessons.json"
    lessons_path.write_text(
        json.dumps(
            [
                {
                    "sub_skill": "linear_eq_one_var",
                    "title": "Linear Equations",
                    "rule_summary_md": "Isolate x.",
                    "worked_example_md": "2x = 6 -> x = 3.",
                    "common_trap_md": "Sign flip.",
                }
            ]
        ),
        encoding="utf-8",
    )
    assert publish_micro_lessons(client, lessons_path) == 1
    assert len(client.store["micro_lessons"]) == 1

    mock_q = {**SAMPLE_MCQ, "id": "44444444-4444-4444-8444-444444444444", "pool": "mock"}
    mock_path = tmp_path / "smoke_mock.json"
    mock_path.write_text(
        json.dumps(
            {
                "mock_exam": {
                    "id": "55555555-5555-4555-8555-555555555555",
                    "slug": "smoke-1",
                    "title": "Smoke 1",
                },
                "questions": [mock_q],
                "items": [
                    {
                        "mock_exam_id": "55555555-5555-4555-8555-555555555555",
                        "section": "math",
                        "module_key": "m1",
                        "position": 1,
                        "question_id": mock_q["id"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    mock_counts = publish_mock_pack(client, mock_path)
    assert mock_counts == {"mock_exams": 1, "questions": 1, "mock_exam_items": 1}

    # Seed directory publishes all three idempotently
    client2 = _FakeAdminClient()
    summary = publish_seed_directory(client2, tmp_path)
    assert summary["micro_lessons"] == 1
    assert summary["questions"] == 3
    assert summary["mock_exams"] == 1
    assert summary["mock_exam_items"] == 1


def test_create_admin_client_reads_env_vars(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sr-secret-key")
    with patch("tools.content_pipeline.publisher.load_dotenv"):
        with patch("tools.content_pipeline.publisher.create_client") as mock_create:
            mock_create.return_value = "ADMIN_CLIENT"
            client = create_admin_client()
            assert client == "ADMIN_CLIENT"
            mock_create.assert_called_once_with("https://example.supabase.co", "sr-secret-key")

    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    with patch("tools.content_pipeline.publisher.load_dotenv"):
        with pytest.raises(RuntimeError):
            create_admin_client()


def test_cli_subcommands_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    # prompt-author
    rc = cli.main(
        [
            "prompt-author",
            "--pool",
            "drill",
            "--section",
            "math",
            "--domain",
            "algebra",
            "--sub-skill",
            "linear_eq_one_var",
            "--band",
            "4",
            "--format",
            "mcq",
            "--count",
            "2",
        ]
    )
    assert rc == 0
    assert "never copy" in capsys.readouterr().out.lower()

    draft_path = tmp_path / "draft.json"
    draft_path.write_text(json.dumps([SAMPLE_MCQ]), encoding="utf-8")

    # prompt-verify
    rc = cli.main(["prompt-verify", str(draft_path)])
    assert rc == 0
    verify_out = capsys.readouterr().out
    assert "correct_answer" not in verify_out
    assert SAMPLE_MCQ["prompt_md"] in verify_out

    # validate pass & reject
    blind_ok = tmp_path / "blind_ok.json"
    blind_ok.write_text(
        json.dumps({SAMPLE_MCQ["id"]: {"answer": "B", "ambiguous": False}}),
        encoding="utf-8",
    )
    staged_path = tmp_path / "staged.json"
    rc = cli.main(
        [
            "validate",
            str(draft_path),
            "--blind-answers",
            str(blind_ok),
            "--out",
            str(staged_path),
        ]
    )
    assert rc == 0
    assert len(json.loads(staged_path.read_text(encoding="utf-8"))) == 1
    capsys.readouterr()

    blind_bad = tmp_path / "blind_bad.json"
    blind_bad.write_text(
        json.dumps({SAMPLE_MCQ["id"]: {"answer": "A", "ambiguous": False}}),
        encoding="utf-8",
    )
    rc = cli.main(["validate", str(draft_path), "--blind-answers", str(blind_bad)])
    assert rc == 1
    capsys.readouterr()

    # publish & seed via mocked admin client
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    (seed_dir / "starter_drills.json").write_text(json.dumps([SAMPLE_MCQ]), encoding="utf-8")

    fake_client = _FakeAdminClient()
    with patch("tools.content_pipeline.__main__.create_admin_client", return_value=fake_client):
        rc_pub = cli.main(["publish", str(seed_dir / "starter_drills.json")])
        assert rc_pub == 0
        assert json.loads(capsys.readouterr().out) == {"questions": 1}

        rc_seed = cli.main(["seed", "--dir", str(seed_dir)])
        assert rc_seed == 0
        assert json.loads(capsys.readouterr().out)["questions"] == 1
