"""Screen inline arithmetic for spoken generation. No Python execution of user data."""

import ast
import operator
import re
from decimal import Decimal, localcontext
from fractions import Fraction

GUIDE = """
You can use an inline calculator. For an arithmetic result, put just the expression in double square brackets with its unit outside. The listener will hear the calculated number in place of the brackets. Use numerals, parentheses and + - * / only. Use each quantity the correct number of times. Never include a second guess at the result. If a fee or permission is unclear, ask or state what is unknown."""
EXPR = re.compile(r"\[\[([^\[\]]+)\]\]")
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


class InvalidExpression(ValueError):
    pass


def calculate(expression):
    """Parse a small fixed arithmetic grammar with rational, bounded intermediates."""
    value = expression.strip()
    if not re.fullmatch(r"[0-9.+*/() -]{1,96}", value):
        raise InvalidExpression("Expected arithmetic")
    try:
        tree = ast.parse(value, mode="eval")
    except (ValueError, SyntaxError):
        raise InvalidExpression("Malformed arithmetic") from None
    if len(list(ast.walk(tree))) > 64:
        raise InvalidExpression("Too many operations")

    def solve(node):
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            a, b = solve(node.left), solve(node.right)
            if isinstance(node.op, ast.Div) and not b:
                raise InvalidExpression("Division by zero")
            n = OPS[type(node.op)](a, b)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            n = solve(node.operand)
            if isinstance(node.op, ast.USub):
                n = -n
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float):
            n = Fraction(ast.get_source_segment(value, node))
        else:
            raise InvalidExpression("Unsupported syntax")
        if abs(n) > 10**14 or n.denominator > 10**14:
            raise InvalidExpression("Out of range")
        return n

    n = solve(tree.body)
    if n.denominator == 1:
        return str(n.numerator)
    with localcontext() as ctx:
        ctx.prec = 32
        decimal = Decimal(n.numerator) / Decimal(n.denominator)
        rounded = decimal.quantize(Decimal("0.000001"))
    if rounded == 0:
        raise InvalidExpression("Below resolution")
    qualifier = "approximately " if Fraction(rounded) != n else ""
    return qualifier + format(rounded, "f").rstrip("0").rstrip(".")


def render(text):
    if not ("[[" in text or "]]" in text):
        return text
    if text.count("[[") > 6:
        raise InvalidExpression("Excess expressions")
    result = EXPR.sub(lambda m: calculate(m[1]), text)
    if "[" in result or "]" in result:
        raise InvalidExpression("Unmatched expression")
    return result
