import pytest

from bench.arithmetic import InvalidExpression, calculate, render


@pytest.mark.parametrize(
    "expression,expected",
    [
        ("1+2*3", "7"),
        ("-(2.5+1)", "-3.5"),
        (" 0.1 * 3 + .7 ", "1"),
        ("11/8", "1.375"),
        ("2/3", "approximately 0.666667"),
        ("3-5", "-2"),
        ("2 * (3-3)", "0"),
    ],
)
def test_math(expression, expected):
    assert calculate(expression) == expected


@pytest.mark.parametrize(
    "expression",
    [
        "1/0",
        "3//2",
        "4**9",
        "13,000",
        "ABC",
        "2(1+8)",
        "$9",
        "()",
        "0x1",
        "1e3",
        "4." * 85,
        "2+" * 44 + "3",
        "1/1000000000",
        "999999999999999999",
    ],
)
def test_rejects_unrecognized_or_unbounded_values(expression):
    with pytest.raises(InvalidExpression):
        calculate(expression)


def test_intact_phrases_and_incomplete_streams():
    assert render("Use [[6*3]] bags for [[12/3]] groups.") == "Use 18 bags for 4 groups."
    assert render("Ordinary text.") == "Ordinary text."
    for invalid in ["[[20+2", "9]]", "[] [[2]]", "[[[9]]]", "[[]]", "[[12]] " * 9]:
        with pytest.raises(InvalidExpression):
            render(invalid)
