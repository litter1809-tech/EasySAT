import pytest

from easysat.spr import SPRParseResult, is_spr_correct, parse_spr


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("3/4", 0.75),
        ("0.75", 0.75),
        (".75", 0.75),
        ("-.75", -0.75),
        ("-1.5", -1.5),
        ("-12345", -12345.0),
        ("12345", 12345.0),
        (".6667", 0.6667),
        ("-12.34", -12.34),
        ("12/34", 12 / 34),
        (" 42 ", 42.0),
        ("6/8", 0.75),
        ("-6/8", -0.75),
        ("0", 0.0),
    ],
)
def test_parse_spr_valid_inputs(raw, expected):
    res = parse_spr(raw)
    assert isinstance(res, SPRParseResult)
    assert res.valid is True
    assert res.value == pytest.approx(expected)
    assert res.normalized == raw.strip()
    assert res.error is None


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "1/0",
        "0/0",
        "1 1/2",
        "+5",
        "0.333333",
        "-123456",
        "abc",
        "1/2/3",
        "--2",
        "1/-2",
        "1e2",
        "1_000",
        ".",
        "-.",
        "-",
        "1.2/3",
    ],
)
def test_parse_spr_rejects_malformed_and_overlength_inputs(raw):
    res = parse_spr(raw)
    assert res.valid is False
    assert res.value is None
    assert res.error is not None and len(res.error) > 0


def test_spr_equivalence_matching():
    assert is_spr_correct("3/4", ["0.75"]) is True
    assert is_spr_correct(".6667", ["2/3"]) is True
    assert is_spr_correct(".6667", ["0.666667"]) is True
    assert is_spr_correct("-6/8", ["-0.75", "-3/4"]) is True
    assert is_spr_correct("1/0", ["0"]) is False
    assert is_spr_correct("0.333333", ["1/3"]) is False
    assert is_spr_correct("0.74", ["0.75"]) is False
    assert is_spr_correct("0.74", ["0.75"], tol=0.02) is True


def test_spr_band7_rounded_decimals_and_zero_rejection():
    assert is_spr_correct("1.667", ["1.666667"]) is True
    assert is_spr_correct(".048", ["0.0481"]) is True
    assert is_spr_correct("0", ["0.0001"]) is False
    assert is_spr_correct("0", ["0"]) is True
