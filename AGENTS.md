# AGENTS.md

Instructions for AI coding agents working in this repository.

## Code

Keep the codebase very clean, structured, and free of repetition: simple, readable, and modular. Leave the code you change tidier than you found it.

- Object-oriented design: state and the behaviour that works on it live together in a class with one clear job. Prefer composition to inheritance, keep a class's internals private (leading underscore), and give it a small public surface. A stateless helper stays a plain function; do not wrap it in a class.
- Never repeat yourself. Before writing code, look for what already does it and reuse or extend that. When the same logic, constant, or shape appears twice, pull it into one place in the same change.
- Structure the package so a reader finds things where they expect them: one concept per module, grouped in packages by area, with imports flowing one way, from the public API and CLI down to the internals, never back up.
- Make the smallest change that solves the problem, in the style of the code around it. Do not touch what you were not asked to.
- Write straight, plain code a developer understands on first read. No verbose code: no extra layers, flags, or branches the problem does not need. Explicit beats clever; if a reader has to decode it, rewrite it.
- No abstraction for a case that does not exist yet. Add indirection when the second caller arrives.
- One responsibility per module; a new concern gets a new module, not another branch in an old one.
- Short, single-purpose functions. Return early instead of nesting. If the second half needs explaining, that half is a function.
- Name things for what they are.
- Type-hint public functions with built-in generics: `list[str]`, `dict[str, int]`, `type[Model]`, `str | None`, not `typing.List`, `Optional` and the like, and `Callable` and the other abstract types from `collections.abc`. Ruff enforces it.
- Short Google-style docstrings on modules, classes, and public functions, wrapped at 88 by docformatter. Say why, not what. No other comments: no notes inside function bodies or above code; if code needs one, rename or split it instead.
- No warnings. `make lint`, the pre-commit hooks (ruff, ruff format, docformatter), the test suite and `make docs-build` all run without a warning. Fix the cause; do not silence it with `# noqa`, a lint ignore or a warnings filter unless the line says why the rule cannot hold there.
- A new file is formatted like the rest: pre-commit checks only tracked files, so run `uv run ruff format` and `uv run ruff check` on new files before their first commit.
- Log through the logging module, never print. A swallowed exception is still logged.
- Raise meaningful errors, catch only what you expect, and never let a failure end as an empty result.
- Prefer the standard library; a new dependency needs justification.
- No rule for a single page or website. No site's domain, URL, class name, selector, or markup goes in the code or the prompts. When a crawl fails on one site, find the general cause and fix that, so it holds for any site built the same way. Tests use small made-up pages that show the pattern, not a copy of a real site.
- The model decides what a page means: which links are items, the next page, "load more", and which links are menus. Code does not guess at it with rules (URL depth, link text, tag names, a repaired XPath); code runs the model's answer on the live page, checks it, and sends what fails back to the model.

## Commits

- Conventional Commits: a type, an optional scope, a short description. Types in use are feat, fix, docs, style, refactor, perf, test, and chore.
- One line, imperative, no trailing period, no body unless asked.
- Never add co-author trailers, "generated with" lines, or any other AI attribution.
- One logical change per commit; tests with that change or in a test commit right after.
- Run the pre-commit hooks first — two of them rewrite files, and reformatting afterwards costs a fixup commit.

## Pull Requests

Branch off main and target main. Make sure the suite passes, across every supported Python version when the change touches crawling behaviour. Describe the defect and its cause, not the diff.

## Releases

Merging into main is not releasing. A release is made on purpose, when the maintainer decides that several changes on main together make a stable version.

- Never bump the version, tag, draft a GitHub release, or publish anything unless the maintainer asks for that release. Publishing a GitHub release triggers the PyPI and Docker publishing workflows.
- Merge finished changes into main as they are ready, and let them collect there until a release is called.
- Before a release, main must pass the full suite on every supported Python version, and every dependency must resolve from PyPI. A `[tool.uv.sources]` git override is for development only.
- One release, one version bump, with notes that list the changes since the last release and name every breaking change.

## Commands

Every task is a Makefile target; run make with no arguments to list them.
