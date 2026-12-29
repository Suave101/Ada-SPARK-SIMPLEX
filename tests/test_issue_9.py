import pytest

from src.aadl_agree_wrapper.ProcessEngine import _render_expression as render


@pytest.mark.parametrize(
    "expr,text",
    [
        ({"op": "-", "args": ["x"]}, "(-x)"),
        ({"op": "pre", "args": ["x"]}, "pre(x)"),
        ({"op": "gte", "args": ["x", 0]}, "(x >= 0)"),
        ({"op": "-", "args": ["x", -1]}, "(x - (-1))"),
        ({"op": "and", "args": ["a or b", {"op": "not", "args": ["c"]}]}, "((a or b) and (not c))"),
        ({"op": "implies", "args": [{"var": "s.roll"}, True]}, "(s.roll => true)"),
        ({"op": "if", "args": ["c", 1.0, 2.0]}, "(if c then 1.0 else 2.0)"),
        ("a > 0 -- note\nand b > 0", "a > 0 and b > 0"),
        ('name = "a--b"', 'name = "a--b"'),
        ("  a   >  0 ", "a > 0"),
    ],
)
def test_rendering(expr, text):
    assert render(expr) == text


@pytest.mark.parametrize(
    "expr",
    [
        {"foo": 1},
        {"op": "frobnicate", "args": ["x", "y"]},
        {"op": "gte", "args": ["x"]},
        {"op": "not", "args": ["x", "y"]},
        {"op": "and", "args": []},
        {"op": "and"},
        {"var": "x; guarantee"},
        "-- only a comment",
    ],
)
def test_invalid_expressions_raise(expr):
    with pytest.raises(ValueError):
        render(expr)
