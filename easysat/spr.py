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


def is_spr_correct(raw: str, accepted_answers: list[str], tol: float | None = None) -> bool:
    """Return True if raw is a valid SPR answer matching any accepted answer."""
    parsed = parse_spr(raw)
    if not parsed.valid or parsed.value is None:
        return False

    is_long_decimal = (
        tol is None
        and "." in parsed.normalized
        and "/" not in parsed.normalized
        and (len(parsed.normalized.split(".", 1)[1]) >= 3 or len(parsed.normalized) >= 5)
    )
    eff_tol = tol
    if eff_tol is None:
        if is_long_decimal:
            frac_digits = len(parsed.normalized.split(".", 1)[1])
            eff_tol = max(1e-4, 10.0 ** (-frac_digits))
        else:
            eff_tol = 1e-4

    for ans in accepted_answers:
        acc = _parse_spr_internal(ans, enforce_length=False)
        if not acc.valid or acc.value is None:
            continue
        if tol is None and acc.value != 0.0 and parsed.value == 0.0:
            continue
        if abs(parsed.value - acc.value) <= eff_tol:
            return True
    return False
