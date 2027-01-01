"""The checks that a Python twin of a wire makes of any JSON value, and how it says what is wrong.

A twin raises its own `WireInvalid` and binds the checks to it: `_CHECKS = Checks(LessonInvalid)`. Each check takes the place it
looks at first, so that a refusal names the same place as the zod schema of that wire does. What a wire adds to one, such as
the characters a text may have, stays with that wire.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from typing import Any

from tldrack.findings import utf8_bytes

if sys.version_info >= (3, 11):
    from typing import NotRequired as NotRequired
else:
    from typing_extensions import NotRequired as NotRequired

#: What the wires call blank.
_BLANK = " \t\r\n"


class WireInvalid(ValueError):
    """Not what a wire takes. `at` is the place, such as `answer.lesson.cue`. The message adds the rule, and never quotes the
    value: it is text that a run, a model or someone else wrote."""

    def __init__(self, at: str, rule: str) -> None:
        super().__init__(f"{at} {rule}")
        self.at = at


class Checks:
    """The checks of one wire: each gives back what it checked, or raises that wire's `WireInvalid`."""

    def __init__(self, invalid: type[WireInvalid]) -> None:
        self.invalid = invalid

    def mapping(self, at: str, value: object) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise self.invalid(at, "is an object")
        return value

    def fields(self, at: str, value: object, shape: type, optional: tuple[str, ...] = ()) -> dict[str, Any]:
        """`value` as an object with exactly the fields of `shape`, a TypedDict, those of `optional` present or not."""
        return self.only(at, value, tuple(shape.__annotations__), optional)

    def only(self, at: str, value: object, names: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
        """The same, of the fields `names`."""
        said = self.mapping(at, value)
        for name in names:
            if name not in said and name not in optional:
                raise self.invalid(f"{at}.{name}", "is missing")
        if not said.keys() <= set(names):
            raise self.invalid(at, f"has no field but {', '.join(names)}")
        return said

    def items(self, at: str, value: object, *, least: int = 0, most: int | None = None) -> list[tuple[str, Any]]:
        """A list's items, each with its place."""
        if not isinstance(value, list) or len(value) < least or (most is not None and len(value) > most):
            raise self.invalid(at, f"is a list of {least} or more" if most is None else f"is a list of {least} to {most}")
        return [(f"{at}.{place}", item) for place, item in enumerate(value)]

    def distinct(self, at: str, values: Iterable[str]) -> None:
        seen = list(values)
        if len(set(seen)) != len(seen):
            raise self.invalid(at, "names something twice")

    def match(self, at: str, value: object, shape: re.Pattern[str]) -> None:
        if not isinstance(value, str) or not shape.fullmatch(value):
            raise self.invalid(at, "is malformed")

    def whole(self, at: str, value: object, low: int, high: int) -> None:
        if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
            raise self.invalid(at, f"is a whole number from {low} to {high}")

    def boolean(self, at: str, value: object) -> None:
        if not isinstance(value, bool):
            raise self.invalid(at, "is true or false")

    def one_of(self, at: str, value: object, allowed: tuple[str, ...]) -> str:
        if not isinstance(value, str) or value not in allowed:
            raise self.invalid(at, f"is one of {', '.join(allowed)}")
        return value

    def text(self, at: str, value: object, most: int) -> str:
        """Text of at most `most` characters that says something."""
        if not isinstance(value, str) or not value.strip(_BLANK):
            raise self.invalid(at, "is text, and not blank")
        if len(value) > most:
            raise self.invalid(at, f"is at most {most} characters")
        try:
            utf8_bytes(value)
        except UnicodeEncodeError:
            raise self.invalid(at, "is valid Unicode (no lone surrogates)") from None
        return value
