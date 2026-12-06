"""Exact arithmetic, unit conversion and currency conversion.

`calculate` evaluates one arithmetic expression by walking its syntax tree: only numbers,
operators, a fixed set of math functions and constants are allowed, so there is nothing to
escape from. Results that would be enormous (huge powers, factorials) are refused up front.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from collections.abc import Callable
from functools import cache
from typing import Any

import pint

from nexus_core.common import SourceError, get_json

MAX_DIGITS = 10_000  # refuse integer results longer than this
MAX_COMBINATORIC = 5_000  # factorial / comb / perm arguments

_CONSTANTS: dict[str, float] = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf}
_MATH = [
    "sqrt",
    "exp",
    "log",
    "log10",
    "log2",
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "atan2",
    "sinh",
    "cosh",
    "tanh",
    "floor",
    "ceil",
    "factorial",
    "comb",
    "perm",
    "gcd",
    "lcm",
    "hypot",
    "radians",
    "degrees",
    "isqrt",
    "trunc",
]
_FUNCTIONS: dict[str, Callable[..., Any]] = {n: getattr(math, n) for n in _MATH} | {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": sum,
}
_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


class CalcError(Exception):
    pass


def calculate(expression: str) -> dict[str, Any]:
    text = expression.strip().replace("\u00d7", "*").replace("\u00f7", "/").replace("\u2212", "-")
    # Calculators write 2^10 for a power. Python's ^ is XOR and binds looser than +, so it is
    # rewritten before parsing to get the power's precedence.
    text = text.replace("^", "**")
    if len(text) > 2000:
        raise CalcError("expression is too long (2000 characters at most)")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise CalcError(f"not a valid expression: {exc.msg}") from exc
    value = _eval(tree.body)
    if isinstance(value, tuple):
        raise CalcError(
            "the expression has a comma: write numbers without thousands separators "
            "(2500, not 2,500)"
        )
    if isinstance(value, float) and not math.isfinite(value):
        raise CalcError("the result is not a finite number")
    return {"expression": expression, "result": value, "result_text": _format(value)}


def _format(value: int | float) -> str:
    if isinstance(value, bool | int):
        return f"{value:,}" if abs(value) < 10**30 else str(value)
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.12g}" if 1e-4 <= abs(value) < 1e15 else f"{value:.12g}"


def _eval(node: ast.expr) -> Any:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise CalcError(f"unknown name {node.id!r}; allowed constants: {', '.join(_CONSTANTS)}")
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow):
            _check_power(left, right)
        try:
            return _BINARY[type(node.op)](left, right)
        except ZeroDivisionError as exc:
            raise CalcError("division by zero") from exc
        except (OverflowError, ValueError, TypeError) as exc:
            raise CalcError(str(exc)) from exc
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Tuple | ast.List):
        return tuple(_eval(e) for e in node.elts)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        fn = _FUNCTIONS.get(node.func.id)
        if fn is None:
            raise CalcError(
                f"unknown function {node.func.id!r}; allowed: {', '.join(sorted(_FUNCTIONS))}"
            )
        args = [_eval(a) for a in node.args]
        if node.func.id in ("factorial", "comb", "perm") and any(
            abs(a) > MAX_COMBINATORIC for a in args if isinstance(a, int | float)
        ):
            raise CalcError(f"{node.func.id} arguments are limited to {MAX_COMBINATORIC}")
        if node.func.id in ("min", "max", "sum") and len(args) == 1:
            args = list(args[0]) if isinstance(args[0], tuple) else args
            return fn(args)
        try:
            return fn(*args)
        except (ValueError, TypeError, OverflowError) as exc:
            raise CalcError(f"{node.func.id}: {exc}") from exc
    raise CalcError(
        "only numbers, + - * / // % ** (or ^), parentheses, math functions and constants "
        "are allowed"
    )


def _check_power(base: Any, exp: Any) -> None:
    if isinstance(base, int | float) and isinstance(exp, int | float) and abs(base) > 1:
        digits = abs(exp) * math.log10(abs(base))
        if digits > MAX_DIGITS:
            raise CalcError(f"the result would have more than {MAX_DIGITS} digits")


# --------------------------------------------------------------------------- units
_ALIASES = {
    "c": "degC",
    "°c": "degC",
    "celsius": "degC",
    "degrees celsius": "degC",
    "f": "degF",
    "°f": "degF",
    "fahrenheit": "degF",
    "degrees fahrenheit": "degF",
    "k": "kelvin",
    "kph": "km/h",
    "kmh": "km/h",
}


@cache
def _registry() -> pint.UnitRegistry:
    return pint.UnitRegistry(autoconvert_offset_to_baseunit=True)


def _unit(name: str) -> str:
    return _ALIASES.get(name.strip().lower(), name.strip())


def convert_units(value: float, from_unit: str, to_unit: str) -> dict[str, Any]:
    ureg = _registry()
    try:
        quantity = ureg.Quantity(value, _unit(from_unit)).to(_unit(to_unit))
    except pint.UndefinedUnitError as exc:
        raise CalcError(f"unknown unit: {exc}") from exc
    except pint.DimensionalityError as exc:
        raise CalcError(
            f"cannot convert {from_unit} to {to_unit}: different kinds of unit"
        ) from exc
    except (pint.PintError, ValueError, TypeError) as exc:
        raise CalcError(str(exc)) from exc
    result = float(quantity.magnitude)
    return {
        "value": value,
        "from_unit": from_unit,
        "to_unit": to_unit,
        "result": result,
        "result_text": f"{_format(result)} {quantity.units:~P}",
    }


# --------------------------------------------------------------------------- currency
FRANKFURTER = "https://api.frankfurter.dev/v1"
_CODE = re.compile(r"^[A-Za-z]{3}$")


async def convert_currency(
    amount: float, from_currency: str, to_currency: str, date: str | None = None
) -> dict[str, Any]:
    src, dst = from_currency.strip().upper(), to_currency.strip().upper()
    for code in (src, dst):
        if not _CODE.match(code):
            raise CalcError(f"{code!r} is not a 3-letter currency code such as USD, EUR or INR")
    if date is not None and not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise CalcError("date must be YYYY-MM-DD")
    if src == dst:
        rate, rate_date = 1.0, date or "today"
    else:
        try:
            data = await get_json(
                f"{FRANKFURTER}/{date or 'latest'}", {"base": src, "symbols": dst}
            )
        except SourceError as exc:
            if "HTTP 404" in str(exc) or "HTTP 422" in str(exc):
                raise CalcError(
                    f"no exchange rate for {src} to {dst}: the European Central Bank publishes "
                    "rates for about 30 major currencies"
                ) from exc
            raise
        if dst not in data.get("rates", {}):
            raise CalcError(f"no exchange rate for {src} to {dst}")
        rate, rate_date = float(data["rates"][dst]), str(data.get("date"))
    result = round(amount * rate, 4)
    return {
        "amount": amount,
        "from_currency": src,
        "to_currency": dst,
        "rate": rate,
        "result": result,
        "result_text": f"{amount:,.2f} {src} = {result:,.2f} {dst}",
        "rate_date": rate_date,
        "source": "European Central Bank reference rates (frankfurter.dev)",
    }
