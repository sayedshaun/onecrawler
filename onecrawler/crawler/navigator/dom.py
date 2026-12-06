"""Reading a page for the model, and finding what its XPath points at.

The model reads a skeleton: the page cut down to tags, ids, classes and links, with
chrome dropped first, since on a news site the menu alone can fill a model's budget
before the first story. Its XPath then runs leniently, because a small model gets the
structure right more often than the syntax.

A header or footer inside an article or main is the content's own and stays, and
navigation is kept, as a pagination bar is often a ``<nav>``. ``RUN_SHOWN`` like
siblings in a row are enough to write an XPath for them, and leave the budget for what
follows them, such as the pager under a long list.
"""

import re
from collections.abc import Iterable
from urllib.parse import urldefrag, urljoin, urlparse

import lxml.html
from lxml import etree

_DROP = " | ".join(
    [
        "//script",
        "//style",
        "//svg",
        "//noscript",
        "//template",
        "//iframe",
        "//head",
        "//header[not(ancestor::article or ancestor::main)]",
        "//footer[not(ancestor::article or ancestor::main)]",
        "//*[@hidden]",
        "//*[@aria-hidden='true']",
        "//*[contains(translate(@style, ' ', ''), 'display:none')]",
        "//comment()",
        "//processing-instruction()",
    ]
)

_KEEP = {
    "id",
    "class",
    "href",
    "rel",
    "role",
    "type",
    "title",
    "aria-label",
    "data-page",
    "onclick",
}

TEXT_LIMIT = 40
ATTRIBUTE_LIMIT = 80

RUN_SHOWN = 4


def parse(html: str) -> etree._Element:
    """Parses ``html`` as bytes, since lxml refuses a str with an encoding
    declaration."""
    return lxml.html.document_fromstring(
        html.encode("utf-8"), parser=lxml.html.HTMLParser(encoding="utf-8")
    )


def skeleton(html: str, budget: int) -> str:
    """Returns ``html`` reduced to its structure, at most ``budget`` characters.

    When too long, the main content comes first, so what is cut is the chrome around it
    rather than the end of the list and its pager.
    """
    tree = parse(html)
    for node in tree.xpath(_DROP):
        _remove(node)

    for element in tree.iter(etree.Element):
        kept = {
            name: value[:ATTRIBUTE_LIMIT]
            for name, value in element.attrib.items()
            if name in _KEEP
        }
        element.attrib.clear()
        element.attrib.update(kept)
        element.text = _shorten(element.text)
        element.tail = _shorten(element.tail)
    _drop_empty(tree)
    _collapse_runs(tree)

    text = _html(tree)
    if len(text) > budget:
        main = tree.xpath("//main | //*[@role='main']")
        if main:
            first = _html(main[0])
            _remove(main[0])
            text = first + " " + _html(tree)
    return text[:budget]


def _html(element) -> str:
    return " ".join(etree.tostring(element, encoding="unicode", method="html").split())


_ACTIVE = {"a", "button", "input", "select", "link"}


def _drop_empty(tree) -> None:
    for element in reversed(list(tree.iter(etree.Element))):
        if element.tag in ("html", "body") or element.getparent() is None:
            continue
        if (
            element.tag not in _ACTIVE
            and not (element.text or "").strip()
            and len(element) == 0
        ):
            _remove(element)


def _collapse_runs(tree) -> None:
    for parent in list(tree.iter(etree.Element)):
        run: list = []
        for child in list(parent) + [None]:
            if run and (child is None or _signature(child) != _signature(run[0])):
                if len(run) > RUN_SHOWN:
                    for extra in run[RUN_SHOWN:]:
                        parent.remove(extra)
                    shown = run[RUN_SHOWN - 1]
                    note = f" [{len(run) - RUN_SHOWN} more like this] "
                    shown.tail = note + (shown.tail or "")
                run = []
            if child is not None and isinstance(child.tag, str):
                run.append(child)


def _signature(element) -> tuple:
    """Tag and classes, leaving out numbered classes (post-98), which tell like items
    apart."""
    classes = element.get("class", "").split()
    return (element.tag, tuple(sorted(c for c in classes if not _DIGIT.search(c))))


_DIGIT = re.compile(r"\d")


def _remove(node) -> None:
    """Removes ``node`` but keeps its tail, which belongs to its parent."""
    parent = node.getparent()
    if parent is None:
        return
    if node.tail:
        previous = node.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + node.tail
        else:
            parent.text = (parent.text or "") + node.tail
    parent.remove(node)


def _shorten(text):
    if not text or len(text.strip()) <= TEXT_LIMIT:
        return text
    return text.strip()[:TEXT_LIMIT] + "…"


def find(tree: etree._Element, xpath: str) -> list:
    """Returns what ``xpath`` matches, trying the usual slips when it matches
    nothing."""
    if not xpath.strip():
        return []
    for attempt in attempts(xpath):
        found = _xpath(tree, attempt)
        if found:
            return _innermost(found)
    return []


def attempts(xpath: str) -> Iterable[str]:
    """``xpath``, with each class read as a whole class name, then as written.

    Whole class names come first, as ``contains(@class, 'age')`` also matches "pagetop".
    A path that still matches nothing goes back to the model to fix; it is not guessed
    at here.
    """
    xpath = xpath.strip()
    for path in dict.fromkeys([_class_as_token(xpath), xpath]):
        yield path
        if not path.startswith(("/", ".", "(")):
            yield "//" + path


_CLASS_NAME = re.compile(
    r"@class\s*=\s*([\"'])([^\s\"']+)\1"
    r"|contains\(\s*@class\s*,\s*([\"'])([^\s\"']+)\3\s*\)"
)


def _class_as_token(xpath: str) -> str:
    """Reads each class as one whole class among an element's classes.

    ``[@class='card']`` misses an element with other classes too, and ``contains(@class,
    'card')`` also matches "postcard".
    """
    return _CLASS_NAME.sub(
        lambda m: (
            f"contains(concat(' ', normalize-space(@class), ' '), ' {m[2] or m[4]} ')"
        ),
        xpath,
    )


def _xpath(tree, xpath: str) -> list:
    try:
        result = tree.xpath(xpath)
    except (etree.XPathError, ValueError):
        return []
    return result if isinstance(result, list) else []


def _innermost(found: list) -> list:
    """Drops matches holding other matches: ``contains(@class, 'lead')`` also matches a
    "lead_all" wrapper around every lead item."""
    elements = {f for f in found if isinstance(f, etree._Element)}
    return [
        f
        for f in found
        if not isinstance(f, etree._Element)
        or not any(d in elements for d in f.iterdescendants())
    ]


def text_of(match, limit: int = 80) -> str:
    """The text a match shows, on one line and shortened."""
    if not isinstance(match, etree._Element):
        return ""
    text = " ".join(" ".join(match.itertext()).split())
    return text[:limit] + "…" if len(text) > limit else text


_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_REGIONS = {"header", "nav", "main", "aside", "footer"}


def place_of(match, limit: int = 60) -> str:
    """Where a match sits on its page: its region, such as nav or aside, and the heading
    over the block it is in, as "aside > Most popular"."""
    if not isinstance(match, etree._Element):
        return ""
    region = next((a.tag for a in match.iterancestors() if a.tag in _REGIONS), "")
    return " > ".join(part for part in (region, _heading_over(match, limit)) if part)


def _heading_over(match, limit: int) -> str:
    """The nearest heading before the match or one of its blocks, at the same level.

    A list's title sits beside the list, alone or in a wrapper of its own.
    """
    for node in (match, *match.iterancestors()):
        for sibling in node.itersiblings(preceding=True):
            heading = _heading_in(sibling)
            if heading is not None:
                return text_of(heading, limit)
    return ""


def _heading_in(element):
    """The heading in ``element``, skipping empty ones, which are layout slots.

    An element holding a link is an earlier item, whose title is not the list's.
    """
    if not isinstance(element.tag, str):
        return None
    if element.tag in _HEADINGS:
        return element if text_of(element) else None
    if any(a.get("href") for a in element.iter("a")):
        return None
    return next((h for h in element.iter(*_HEADINGS) if text_of(h)), None)


def link_urls(found: list, base: str) -> list[str]:
    """The absolute http(s) URLs of what ``find`` returned, in page order, once each.

    A match may be a link, an href, or an element holding a link (a story card), as the
    model points at whichever it sees.
    """
    urls: dict[str, None] = {}
    for match in found:
        href = _href(match)
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = urldefrag(urljoin(base, href.strip())).url
        if urlparse(url).scheme in ("http", "https"):
            urls.setdefault(url, None)
    return list(urls)


def _href(match) -> str:
    """The match's href, or its link's, looking up too, as a story card is often wrapped
    in its link."""
    if not isinstance(match, etree._Element):
        return str(match)
    if match.get("href"):
        return match.get("href")
    link = next((a for a in match.iter("a") if a.get("href")), None)
    if link is None:
        link = next((a for a in match.iterancestors("a") if a.get("href")), None)
    return link.get("href") if link is not None else ""
