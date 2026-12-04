"""Extraction rules for one page template, and running them on a page.

The model writes the rules once; running them needs no model. A small model gets the
structure right more often than the XPath syntax (it leaves off ``/@href``, writes a
class as a tag, misjudges how deep an element sits), so rules run leniently: a slip that
still points at the right element reads the right value.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, List, Optional
from urllib.parse import urljoin

import lxml.html
from lxml import etree
from pydantic import BaseModel

from .schema import ListField, SchemaPlan


class FieldRule(BaseModel):
    name: str
    xpath: str
    regex: Optional[str]


class Layout(BaseModel):
    description: str
    item_xpath: str
    fields: List[FieldRule]


class ListRule(BaseModel):
    name: str
    layouts: List[Layout]


class PageRules(BaseModel):
    """XPath rules for one page template, as the model returns them."""

    fields: List[FieldRule]
    lists: List[ListRule]


@dataclass
class LayoutResult:
    """How one layout's rules did on a page, for checking them."""

    list_name: str
    layout: Layout
    items: int
    empty_fields: list[str]


@dataclass
class Applied:
    """The text the rules read from a page, before it becomes schema values."""

    fields: dict[str, list[str]] = field(default_factory=dict)
    lists: dict[str, list[dict[str, list[str]]]] = field(default_factory=dict)
    layouts: list[LayoutResult] = field(default_factory=list)


def parse(html: str) -> etree._Element:
    # Encoded first: lxml refuses a str that carries an XML encoding declaration.
    return lxml.html.document_fromstring(
        html.encode("utf-8"), parser=lxml.html.HTMLParser(encoding="utf-8")
    )


def apply(rules: PageRules, plan: SchemaPlan, html: str, url: str) -> Applied:
    """Runs ``rules`` on ``html``; relative links are resolved against ``url``."""
    tree = parse(html)
    applied = Applied()

    page_rules = {r.name: r for r in rules.fields}
    for schema_field in plan.fields:
        rule = page_rules.get(schema_field.name)
        applied.fields[schema_field.name] = (
            read(tree, rule, url, in_item=False, many=schema_field.many) if rule else []
        )

    list_rules = {r.name: r for r in rules.lists}
    order = {el: i for i, el in enumerate(tree.iter())}
    for list_field in plan.lists:
        rule = list_rules.get(list_field.name)
        layouts = rule.layouts if rule else []
        records, results = _read_layouts(tree, layouts, list_field, url)
        ordered = [records[el] for el in sorted(records, key=order.get)]
        applied.lists[list_field.name] = _merge_duplicates(ordered)
        applied.layouts.extend(results)
    return applied


def _read_layouts(tree, layouts: list[Layout], list_field: ListField, url: str):
    # Keyed by element: when two layouts match the same item (one class name
    # containing another is common), the item is read once with both layouts' fields.
    records: dict[Any, dict[str, list[str]]] = {}
    results = []
    many_fields = {f.name for f in list_field.fields if f.many}
    for layout in layouts:
        items = _items(tree, layout.item_xpath)
        empty = {r.name for r in layout.fields if r.xpath.strip()}
        for item in items:
            record = records.setdefault(item, {})
            for rule in layout.fields:
                values = read(
                    item, rule, url, in_item=True, many=rule.name in many_fields
                )
                if values:
                    empty.discard(rule.name)
                    record.setdefault(rule.name, values)
        results.append(LayoutResult(list_field.name, layout, len(items), sorted(empty)))
    return records, results


def _items(tree, item_xpath: str) -> list:
    for xpath in dict.fromkeys([item_xpath, _class_as_token(item_xpath)]):
        items = [el for el in _xpath(tree, xpath) if isinstance(el, etree._Element)]
        if items:
            return _innermost(items)
    return []


def _innermost(elements: list) -> list:
    # contains(@class, 'lead') also matches a "lead_all" wrapper around every lead
    # story; a match holding other matches is a wrapper, not an item.
    matched = set(elements)
    return [
        el for el in elements if not any(d in matched for d in el.iterdescendants())
    ]


def _merge_duplicates(records: list[dict]) -> list[dict]:
    # The same story often shows twice, as a featured card and in the list: two
    # records that agree on every field both have are one item.
    merged: list[dict] = []
    for record in records:
        if not record:
            continue
        twin = next((m for m in merged if _same_item(m, record)), None)
        if twin is None:
            merged.append(dict(record))
            continue
        for name, values in record.items():
            twin.setdefault(name, values)
    return merged


def _same_item(a: dict, b: dict) -> bool:
    shared = [name for name in a if name in b]
    return bool(shared) and all(a[name] == b[name] for name in shared)


def read(
    node, rule: FieldRule, url: str, in_item: bool, many: bool = False
) -> list[str]:
    """Reads the values ``rule`` points at under ``node``; empty when none.

    Unless ``many``, only the first match is read: an item often links its story twice
    (image and title), and a field holds one value. Text split by inline tags within
    that match still reads whole.
    """
    if not rule.xpath.strip():
        return []

    found: list = []
    for xpath in _attempts(rule.xpath, in_item):
        found = _xpath(node, xpath)
        if found:
            break
    if not many:
        found = _first_match(found)

    values = []
    for match in found:
        value = _text(match, rule.name, url)
        if rule.regex and value:
            value = _regex(rule.regex, value)
        if value:
            values.append(value)
    return values


def _first_match(found: list) -> list:
    if not found:
        return []
    first = found[0]
    if not (getattr(first, "is_text", False) or getattr(first, "is_tail", False)):
        return [first]
    # Text nodes of the element the first one sits in, its children's included:
    # "Second <b>story</b>" is two text nodes of one title.
    owner = _owner(first)
    return [
        m
        for m in found
        if hasattr(m, "getparent")
        and (_owner(m) is owner or owner in _owner(m).iterancestors())
    ]


def _owner(text) -> etree._Element:
    # lxml gives the text after an element (its tail) that element as parent.
    parent = text.getparent()
    if getattr(text, "is_tail", False) and parent.getparent() is not None:
        return parent.getparent()
    return parent


def _attempts(xpath: str, in_item: bool) -> Iterable[str]:
    xpath = xpath.strip()
    if in_item and xpath.startswith("//"):
        # An absolute path inside an item would read the whole page for every item.
        xpath = "." + xpath
    as_token = _class_as_token(xpath)
    for path in dict.fromkeys([xpath, as_token]):
        yield from _depth_attempts(path)


def _depth_attempts(xpath: str) -> Iterable[str]:
    yield xpath

    if xpath.startswith("./") and not xpath.startswith(".//"):
        yield ".//" + xpath[2:]
    elif not xpath.startswith((".", "/")):
        yield ".//" + xpath

    # Wrong depth is the usual slip: try the last step anywhere inside, when it
    # names a class and so is specific enough on its own.
    steps = [s for s in re.split(r"/(?![^\[]*\])", xpath) if s and s != "."]
    reads_value = steps and (steps[-1].startswith("@") or steps[-1].endswith("()"))
    tail = steps[-2:] if reads_value else steps[-1:]
    if tail and "@class" in tail[0]:
        yield ".//" + "/".join(tail)


_CLASS_EQUALS = re.compile(r"""@class\s*=\s*(["'])([^\s"']+)\1""")


def _class_as_token(xpath: str) -> str:
    # [@class='card'] matches only an element whose whole class list is "card"; the
    # model nearly always means one class among several.
    return _CLASS_EQUALS.sub(
        lambda m: f"contains(concat(' ', normalize-space(@class), ' '), ' {m[2]} ')",
        xpath,
    )


def _xpath(node, xpath: str) -> list:
    try:
        result = node.xpath(xpath)
    except (etree.XPathError, ValueError):
        return []
    if isinstance(result, list):
        return result
    # string(), count() and the like return one value.
    return [result] if result not in ("", None) else []


_URL_NAME = re.compile(r"url|link|href", re.IGNORECASE)
_IMAGE_NAME = re.compile(r"image|img|photo|picture|thumbnail", re.IGNORECASE)


def _text(match: Any, name: str, url: str) -> str:
    if isinstance(match, etree._Element):
        return _element_value(match, name, url)

    value = " ".join(str(match).split())
    if getattr(match, "attrname", None) in ("href", "src", "data-src"):
        value = urljoin(url, value)
    return value


def _element_value(element, name: str, url: str) -> str:
    # The rule stopped at an element instead of saying what to read from it.
    if _URL_NAME.search(name):
        link = element if element.get("href") else next(element.iter("a"), None)
        if link is not None and link.get("href"):
            return urljoin(url, link.get("href").strip())
    if _IMAGE_NAME.search(name):
        image = element if element.tag == "img" else next(element.iter("img"), None)
        if image is not None:
            source = image.get("src") or image.get("data-src")
            if source:
                return urljoin(url, source.strip())
    return " ".join(element.text_content().split())


def _regex(pattern: str, value: str) -> Optional[str]:
    try:
        match = re.search(pattern, value)
    except re.error:
        return None
    if match is None:
        return None
    return match.group(1) if match.groups() else match.group(0)
