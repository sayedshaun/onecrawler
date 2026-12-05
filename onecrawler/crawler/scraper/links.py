"""``html-to-markdown`` options for ``Settings.strip_links``."""

import html_to_markdown as htm

# Most of a page, as Markdown, is links: menus, related stories and footers, each
# with its full URL. A link's text is kept and its URL dropped, and the converter
# removes navigation and page chrome; an article's text stays.
WITHOUT_LINKS = {
    "strip_tags": ["a"],
    "skip_images": True,
    "preprocessing": htm.PreprocessingOptions(
        enabled=True, preset="aggressive", remove_navigation=True
    ),
}
