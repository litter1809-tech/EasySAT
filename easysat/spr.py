"""Digital SAT Student-Produced Response (SPR) parser and equivalence checker."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import re

_FRACTION_RE = re.compile(r"^-?\d+/\d+$")
_DECIMAL_RE = re.compile(r"^-?(?:\d+(?:\.\d+)?|\.\d+)$")


@dataclass(frozen=True)
class SPRParseResult:
    """Result of parsing and validating a Digital SAT SPR response."""

    valid: bool
    value: float | None = None
    normalized: str | None = None
    error: str | None = None


def _parse_spr_internal(raw: str, *, enforce_length: bool) -> SPRParseResult:
    s = raw.strip()
    if not s:
        return SPRParseResult(valid=False, error="Response cannot be empty.")
    if s.startswith("+"):
        return SPRParseResult(valid=False, error="Leading '+' is not allowed.")
    if any(ch.isspace() for ch in s):
        return SPRParseResult(valid=False, error="Spaces are not allowed inside an SPR answer.")

    if enforce_length:
        max_len = 6 if s.startswith("-") else 5
        if len(s) > max_len:
            return SPRParseResult(
                valid=False,
                error=f"Exceeds DSAT {max_len}-character limit.",
            )

    if _FRACTION_RE.match(s):
        num_str, den_str = s.split("/", 1)
        den = int(den_str)
        if den == 0:
            return SPRParseResult(valid=False, error="Division by zero is not allowed.")
        return SPRParseResult(
            valid=True,
            value=float(Fraction(int(num_str), den)),
            normalized=s,
        )

    if _DECIMAL_RE.match(s):
        return SPRParseResult(valid=True, value=float(s), normalized=s)

    return SPRParseResult(valid=False, error="Invalid SPR numeric format.")


def parse_spr(raw: str) -> SPRParseResult:
    """Parse and validate a student-entered DSAT SPR string."""
    return _parse_spr_internal(raw, enforce_length=True)


def is_spr_correct(raw: str, accepted_answers: list[str], tol: float = 1e-4) -> bool:
    """Return True if raw is a valid SPR answer matching any accepted answer within tol."""
    parsed = parse_spr(raw)
    if not parsed.valid or parsed.value is None:
        return False

    for ans in accepted_answers:
        acc = _parse_spr_internal(ans, enforce_length=False)
        if acc.valid and acc.value is not None and abs(parsed.value - acc.value) <= tol:
            return True
    return False
