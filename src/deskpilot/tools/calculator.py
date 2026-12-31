"""Safe math, unit, and currency calculator tool for DeskPilot-AI."""

from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass
from typing import Callable, Mapping

_CONVERT_RE = re.compile(
    r"^\s*([-+]?\d+(?:\.\d+)?)\s*([a-zA-Z°/]+)\s+(?:to|in)\s+([a-zA-Z°/]+)\s*$",
    re.IGNORECASE,
)


class CalcError(ValueError):
    """Raised for invalid expressions or unsupported conversions."""


@dataclass(frozen=True)
class CalcResult:
    """Normalized output of a calculator evaluation."""

    query: str
    value: float
    unit: str = ""
    formatted: str = ""


class SafeMathEvaluator:
    """Evaluate arithmetic expressions safely via Python's AST module."""

    _BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
    }
    _UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }
    _FUNCS: dict[str, Callable[..., float]] = {
        "abs": abs,
        "round": round,
        "sqrt": math.sqrt,
        "sin": math.sin,
        "cos": math.cos,
        "tan": math.tan,
        "log": math.log,
        "log10": math.log10,
        "exp": math.exp,
        "ceil": math.ceil,
        "floor": math.floor,
        "min": min,
        "max": max,
    }
    _CONSTANTS: dict[str, float] = {
        "pi": math.pi,
        "e": math.e,
        "tau": math.tau,
    }

    def evaluate(self, expression: str) -> float:
        """Parse and evaluate a restricted mathematical expression."""
        cleaned = expression.strip()
        if not cleaned:
            raise CalcError("Expression must not be empty.")
        try:
            tree = ast.parse(cleaned, mode="eval")
        except SyntaxError as exc:
            raise CalcError(f"Invalid math syntax: {exc.msg}") from exc
        return float(self._eval_node(tree.body))

    def _eval_node(self, node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in self._CONSTANTS:
            return self._CONSTANTS[node.id]
        if isinstance(node, ast.UnaryOp) and type(node.op) in self._UNARY_OPS:
            return self._UNARY_OPS[type(node.op)](self._eval_node(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in self._BIN_OPS:
            left = self._eval_node(node.left)
            right = self._eval_node(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise CalcError("Exponent magnitude exceeds safe limit (1000).")
            try:
                return float(self._BIN_OPS[type(node.op)](left, right))
            except ZeroDivisionError as exc:
                raise CalcError("Division by zero.") from exc
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            func = self._FUNCS.get(node.func.id)
            if func is None or node.keywords:
                raise CalcError(f"Unsupported function call: {node.func.id}")
            args = [self._eval_node(a) for a in node.args]
            return float(func(*args))
        raise CalcError(f"Unsupported expression element: {type(node).__name__}")


class UnitConverter:
    """Convert common physical and digital units."""

    _LINEAR_GROUPS: dict[str, dict[str, float]] = {
        "length": {
            "mm": 0.001,
            "cm": 0.01,
            "m": 1.0,
            "km": 1000.0,
            "in": 0.0254,
            "ft": 0.3048,
            "yd": 0.9144,
            "mi": 1609.344,
        },
        "mass": {
            "mg": 1e-6,
            "g": 0.001,
            "kg": 1.0,
            "oz": 0.028349523125,
            "lb": 0.45359237,
        },
        "volume": {
            "ml": 0.001,
            "l": 1.0,
            "cup": 0.236588,
            "pt": 0.473176,
            "gal": 3.78541,
        },
        "time": {
            "ms": 0.001,
            "s": 1.0,
            "min": 60.0,
            "hr": 3600.0,
            "h": 3600.0,
            "day": 86400.0,
        },
        "data": {
            "b": 1.0,
            "kb": 1024.0,
            "mb": 1024.0**2,
            "gb": 1024.0**3,
            "tb": 1024.0**4,
        },
    }
    _TEMP_ALIASES = {"c": "c", "°c": "c", "f": "f", "°f": "f", "k": "k"}

    def convert(self, value: float, source: str, target: str) -> float:
        """Convert value from source unit to target unit."""
        src = source.strip().lower()
        dst = target.strip().lower()
        if src in self._TEMP_ALIASES and dst in self._TEMP_ALIASES:
            return self._convert_temp(value, self._TEMP_ALIASES[src], self._TEMP_ALIASES[dst])
        for table in self._LINEAR_GROUPS.values():
            if src in table and dst in table:
                base = value * table[src]
                return base / table[dst]
        raise CalcError(f"Unsupported unit conversion: {source!r} -> {target!r}")

    def supports(self, source: str, target: str) -> bool:
        """Return True if the unit pair is supported."""
        src = source.strip().lower()
        dst = target.strip().lower()
        if src in self._TEMP_ALIASES and dst in self._TEMP_ALIASES:
            return True
        return any(src in t and dst in t for t in self._LINEAR_GROUPS.values())

    @staticmethod
    def _convert_temp(value: float, src: str, dst: str) -> float:
        if src == dst:
            return value
        if src == "c":
            kelvin = value + 273.15
        elif src == "f":
            kelvin = (value - 32.0) * 5.0 / 9.0 + 273.15
        else:
            kelvin = value
        if dst == "c":
            return kelvin - 273.15
        if dst == "f":
            return (kelvin - 273.15) * 9.0 / 5.0 + 32.0
        return kelvin


class CurrencyConverter:
    """Offline currency converter backed by configurable USD-relative rates."""

    DEFAULT_RATES: dict[str, float] = {
        "USD": 1.0,
        "EUR": 0.92,
        "GBP": 0.79,
        "JPY": 154.0,
        "CAD": 1.38,
        "AUD": 1.52,
        "CHF": 0.88,
        "INR": 83.5,
    }

    def __init__(self, rates: Mapping[str, float] | None = None) -> None:
        source = rates if rates is not None else self.DEFAULT_RATES
        self._rates = {k.upper(): float(v) for k, v in source.items()}
        if any(v <= 0 for v in self._rates.values()):
            raise CalcError("Currency exchange rates must be positive.")

    def set_rate(self, code: str, rate_per_usd: float) -> None:
        """Update or add a currency rate relative to USD."""
        if rate_per_usd <= 0:
            raise CalcError("Currency exchange rate must be positive.")
        self._rates[code.strip().upper()] = float(rate_per_usd)

    def convert(self, amount: float, source: str, target: str) -> float:
        """Convert amount from source currency code to target code."""
        src = source.strip().upper()
        dst = target.strip().upper()
        if src not in self._rates or dst not in self._rates:
            raise CalcError(f"Unsupported currency conversion: {src} -> {dst}")
        usd = amount / self._rates[src]
        return usd * self._rates[dst]

    def supports(self, source: str, target: str) -> bool:
        """Return True if both currency codes are configured."""
        return source.strip().upper() in self._rates and target.strip().upper() in self._rates


class Calculator:
    """Unified dispatcher for math expressions, unit conversions, and currency."""

    def __init__(
        self,
        math_eval: SafeMathEvaluator | None = None,
        units: UnitConverter | None = None,
        currency: CurrencyConverter | None = None,
    ) -> None:
        self.math = math_eval or SafeMathEvaluator()
        self.units = units or UnitConverter()
        self.currency = currency or CurrencyConverter()

    def evaluate(self, query: str) -> CalcResult:
        """Evaluate either a conversion query or a math expression."""
        match = _CONVERT_RE.match(query)
        if match:
            amount = float(match.group(1))
            src, dst = match.group(2), match.group(3)
            if self.units.supports(src, dst):
                value = self.units.convert(amount, src, dst)
                unit = dst.lower()
                return CalcResult(query=query, value=value, unit=unit, formatted=f"{value:.4g} {unit}")
            if self.currency.supports(src, dst):
                value = self.currency.convert(amount, src, dst)
                unit = dst.upper()
                return CalcResult(query=query, value=value, unit=unit, formatted=f"{value:.2f} {unit}")
            raise CalcError(f"Unknown conversion units: {src!r} to {dst!r}")
        value = self.math.evaluate(query)
        return CalcResult(query=query, value=value, formatted=f"{value:.10g}")
