"""Small shared checks for numeric values at pipeline boundaries."""

import math
from typing import Any


def finite_seconds(value: Any, name: str, *, positive: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(number) or (number <= 0 if positive else number < 0):
        bound = "greater than zero" if positive else "non-negative"
        raise ValueError(f"{name} must be finite and {bound}")
    return number


def midi_integer(value: Any, name: str) -> int:
    number = finite_seconds(value, name)
    if not number.is_integer() or number > 127:
        raise ValueError(f"{name} must be an integer between 0 and 127")
    return int(number)


def positive_integer(value: Any, name: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
