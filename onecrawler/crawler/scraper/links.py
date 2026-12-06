"""``html-to-markdown`` options for ``Settings.strip_links``.

Most of a page, as Markdown, is links: menus, related stories and footers, each with its
full URL. These keep a link's text, drop its URL, and remove navigation and page chrome,
so an article's text stays.
"""

import html_to_markdown as htm

WITHOUT_LINKS = {
    "strip_tags": ["a"],
    "skip_images": True,
    "preprocessing": htm.PreprocessingOptions(
        enabled=True, preset="aggressive", remove_navigation=True
    ),
}
