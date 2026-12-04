"""Which parts of an output schema rules can fill, and turning the text they read into
values for it.

Rules read text out of HTML, so they can fill a field whose value is one piece of text:
a string, a number, a URL, a date. A schema made of those, plus lists of objects made of
those, is the shape of a listing page (stories, products, results) or a record page (an
article, a product), which covers what rules are worth using for. Anything deeper is
left to per-page extraction.
"""

import datetime
import re
import types
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal, Optional, Type, Union, get_args, get_origin

from pydantic import AnyUrl, BaseModel, ValidationError
from pydantic.fields import FieldInfo

_SCALAR_TYPES = (str, int, float, bool, datetime.date, datetime.time, AnyUrl)


class UnsupportedSchema(ValueError):
    """The output schema has a shape rules cannot fill."""


@dataclass(frozen=True)
class Field:
    """A field holding one value, or with ``many`` a list of values.

    ``none_if_missing`` marks an ``Optional`` field without a default: pydantic still
    requires it, so a value the rules did not find is passed as None.
    """

    name: str
    kind: type
    many: bool
    required: bool
    none_if_missing: bool = False


@dataclass(frozen=True)
class ListField:
    """A field holding a list of objects, one per repeated item on the page."""

    name: str
    model: Type[BaseModel]
    fields: tuple[Field, ...]
    required: bool


@dataclass(frozen=True)
class SchemaPlan:
    fields: tuple[Field, ...]
    lists: tuple[ListField, ...]


def plan(schema: Type[BaseModel]) -> SchemaPlan:
    """Splits ``schema`` into single-value fields and lists of objects.

    Raises:
        UnsupportedSchema: When a field is neither, so rules could not fill it.
    """
    fields, lists = [], []
    for name, info in schema.model_fields.items():
        field = _value_field(name, info.annotation, info)
        if field is not None:
            fields.append(field)
            continue

        annotation, optional = _unwrap_optional(info.annotation)
        required = info.is_required() and not optional
        item = _list_item(annotation)
        if isinstance(item, type) and issubclass(item, BaseModel):
            item_fields = []
            for item_name, item_info in item.model_fields.items():
                item_field = _value_field(item_name, item_info.annotation, item_info)
                if item_field is None:
                    raise UnsupportedSchema(
                        f"{schema.__name__}.{name}.{item_name} is not a text, number, "
                        "URL or date value"
                    )
                item_fields.append(item_field)
            lists.append(ListField(name, item, tuple(item_fields), required))
            continue

        raise UnsupportedSchema(
            f"{schema.__name__}.{name} is not a text, number, URL or date value, or a "
            "list of objects made of those"
        )
    return SchemaPlan(tuple(fields), tuple(lists))


def _unwrap_optional(annotation: Any) -> tuple[Any, bool]:
    if get_origin(annotation) in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0], len(args) < len(get_args(annotation))
    return annotation, False


def _list_item(annotation: Any) -> Any:
    if get_origin(annotation) in (list, tuple, set) and get_args(annotation):
        return get_args(annotation)[0]
    return None


def _scalar_kind(annotation: Any) -> Optional[type]:
    if get_origin(annotation) is Literal:
        return str
    if isinstance(annotation, type) and issubclass(annotation, _SCALAR_TYPES):
        return annotation
    return None


def _value_field(name: str, annotation: Any, info: FieldInfo) -> Optional[Field]:
    annotation, optional = _unwrap_optional(annotation)
    required = info.is_required() and not optional
    none_if_missing = info.is_required() and optional

    kind = _scalar_kind(annotation)
    if kind is not None:
        return Field(name, kind, False, required, none_if_missing)

    item_kind = _scalar_kind(_list_item(annotation))
    if item_kind is not None:
        return Field(name, item_kind, True, required, none_if_missing)
    return None


_NUMBER = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?|[-+]?\.\d+")


def _number(text: str) -> str:
    # "£51.77", "1,204 points" and "১২ জন" all hold a number pydantic will not find
    # on its own; digits of any script count.
    digits = "".join(
        str(unicodedata.decimal(c)) if unicodedata.decimal(c, None) is not None else c
        for c in text
    )
    match = _NUMBER.search(digits)
    return match.group().replace(",", "") if match else text


def _coerce(field: Field, text: str) -> Any:
    if field.kind in (int, float):
        return _number(text)
    return text


def _value(field: Field, texts: list[str]) -> Any:
    if field.many:
        return [_coerce(field, t) for t in texts]
    if not texts:
        return None
    return _coerce(field, " ".join(texts))


def _record(fields: tuple[Field, ...], read: dict[str, list[str]]) -> dict[str, Any]:
    # A field the rules found nothing for is left out, so a field with a default
    # keeps it, unless pydantic requires it be given.
    record = {}
    for field in fields:
        value = _value(field, read.get(field.name, []))
        if value is not None or field.none_if_missing:
            record[field.name] = value
    return record


def build(
    schema: Type[BaseModel],
    plan: SchemaPlan,
    fields: dict[str, list[str]],
    lists: dict[str, list[dict[str, list[str]]]],
) -> tuple[BaseModel, int]:
    """Builds a ``schema`` instance from the text the rules read.

    Returns:
        The instance, and how many list items were dropped as invalid.

    Raises:
        ValidationError: When the page-level fields do not make a valid instance.
    """
    data: dict[str, Any] = _record(plan.fields, fields)
    dropped = 0
    for list_field in plan.lists:
        items = []
        for read in lists.get(list_field.name, []):
            try:
                items.append(
                    list_field.model.model_validate(_record(list_field.fields, read))
                )
            except ValidationError:
                dropped += 1
        data[list_field.name] = items
    return schema.model_validate(data), dropped
