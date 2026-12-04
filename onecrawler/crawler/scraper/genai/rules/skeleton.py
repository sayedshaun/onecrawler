"""A page cut down to its structure, for the model to write rules from.

Rules depend on tags, ids and classes, not on what the text says, so the skeleton keeps
the first and only enough of the second to tell elements apart. Page chrome goes first:
on a news site the menu alone can fill a model's budget before the first story, and a
model shown only a menu writes rules for the menu.
"""

from lxml import etree

from .rules import parse

# What never holds the content: code, styling, hidden elements and site-wide chrome.
# A header or footer inside an article or main is the content's own (its title, its
# byline) and stays.
_DROP = " | ".join(
    [
        "//script",
        "//style",
        "//svg",
        "//noscript",
        "//template",
        "//iframe",
        "//head",
        "//nav",
        "//header[not(ancestor::article or ancestor::main)]",
        "//footer[not(ancestor::article or ancestor::main)]",
        "//*[@hidden]",
        "//*[@aria-hidden='true']",
        "//*[contains(translate(@style, ' ', ''), 'display:none')]",
        "//*[contains(translate(@style, ' ', ''), 'visibility:hidden')]",
        "//comment()",
        "//processing-instruction()",
    ]
)

# Attributes a rule may name or read a value from.
_KEEP = {
    "id",
    "class",
    "title",
    "alt",
    "href",
    "src",
    "data-src",
    "datetime",
    "itemprop",
    "itemtype",
    "property",
    "content",
    "name",
    "role",
    "aria-label",
}

TEXT_LIMIT = 40
ATTRIBUTE_LIMIT = 60


def skeleton(html: str, budget: int) -> str:
    """Returns ``html`` reduced to its structure, at most ``budget`` characters."""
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

    text = etree.tostring(tree, encoding="unicode", method="html")
    return " ".join(text.split())[:budget]


def _remove(node) -> None:
    # Keeps the text that follows the node, which belongs to its parent.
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
