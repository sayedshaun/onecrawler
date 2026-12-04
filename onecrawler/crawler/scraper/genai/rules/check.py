"""Whether learned rules can be trusted, as plain-language problems the model can fix.

A wrong rule does not fail loudly: it reads a shortened title, the wrong element, or
nothing, and the result still looks like data. So rules are trusted only when every rule
finds something on the page they were learned from, and what they read matches what the
model extracted from that page directly.
"""

import re
import unicodedata
from typing import Any, Optional
from urllib.parse import unquote, urljoin

from pydantic import BaseModel

from .rules import Applied
from .schema import SchemaPlan

# Share of the values the model extracted directly that the rules must also read.
AGREEMENT = 0.8
_EXAMPLES = 2


def structural_problems(plan: SchemaPlan, applied: Applied) -> list[str]:
    """Lists rules that found nothing, and required fields no rule fills."""
    problems = []
    for field in plan.fields:
        if field.required and not applied.fields.get(field.name):
            problems.append(f"field '{field.name}' is required but read nothing")

    for list_field in plan.lists:
        results = [r for r in applied.layouts if r.list_name == list_field.name]
        if not results:
            problems.append(f"list '{list_field.name}' has no layouts")
        for result in results:
            where = (
                f"list '{list_field.name}', layout '{result.layout.description}' "
                f"(item_xpath {result.layout.item_xpath})"
            )
            if result.items == 0:
                problems.append(f"{where}: item_xpath matched no items")
                continue
            for name in result.empty_fields:
                problems.append(
                    f"{where}: field '{name}' read nothing in any of its "
                    f"{result.items} items"
                )
            covered = {r.name for r in result.layout.fields if r.xpath.strip()}
            for field in list_field.fields:
                if field.required and field.name not in covered:
                    problems.append(
                        f"{where}: required field '{field.name}' has no rule"
                    )
    return problems


def disagreements(
    plan: SchemaPlan, from_rules: BaseModel, expected: BaseModel, url: str
) -> list[str]:
    """Lists fields where the rules read other values than direct extraction did.

    Links are compared after resolving them against ``url``.
    """
    rules_data = from_rules.model_dump(mode="json")
    expected_data = expected.model_dump(mode="json")
    problems = []

    for field in plan.fields:
        problem = _compare(
            f"field '{field.name}'",
            _values(expected_data.get(field.name)),
            _values(rules_data.get(field.name)),
            url,
        )
        if problem:
            problems.append(problem)

    for list_field in plan.lists:
        expected_items = expected_data.get(list_field.name) or []
        rules_items = rules_data.get(list_field.name) or []
        for field in list_field.fields:
            problem = _compare(
                f"list '{list_field.name}', field '{field.name}'",
                [v for item in expected_items for v in _values(item.get(field.name))],
                [v for item in rules_items for v in _values(item.get(field.name))],
                url,
            )
            if problem:
                problems.append(problem)
    return problems


def _compare(
    where: str, expected: list[str], read: list[str], url: str
) -> Optional[str]:
    # Nothing extracted directly leaves nothing to compare against.
    if not expected:
        return None
    if _reformatted_dates(expected, read):
        return None

    read_set = {_normal(v, url) for v in read}
    missing = [v for v in expected if _normal(v, url) not in read_set]
    if len(missing) <= (1 - AGREEMENT) * len(expected):
        return None

    expected_set = {_normal(v, url) for v in expected}
    unexpected = [v for v in read if _normal(v, url) not in expected_set]
    problem = (
        f"{where}: the page shows values like {_quote(missing)}, but the rules read "
    )
    return problem + (_quote(unexpected) if unexpected else "nothing for them")


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _reformatted_dates(expected: list[str], read: list[str]) -> bool:
    # The model writes dates as ISO 8601; rules copy them as the page writes them
    # ("3 December", "০৩ ডিসেম্বর"), so the two cannot match. Rules that read a date
    # at all are taken to read the right one.
    return (
        all(_ISO_DATE.match(v) for v in expected)
        and bool(read)
        and all(any(c.isdecimal() for c in v) for v in read)
    )


def _values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if v is not None]
    return [str(value)]


def _normal(value: str, url: str) -> str:
    # A link may come back relative or absolute, percent-encoded or not; quote marks
    # around a quotation, case and spacing are presentation a model changes freely.
    if value.startswith(("/", "http://", "https://")):
        value = unquote(urljoin(url, value)).rstrip("/")
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(value.split()).strip(" \"'“”‘’«»")


def _quote(values: list[str]) -> str:
    return ", ".join(repr(v[:80]) for v in values[:_EXAMPLES])
