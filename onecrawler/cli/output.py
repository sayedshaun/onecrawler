"""Where a command's results go: stdout, a file, or nowhere (a terminal preview)."""

import json
import sys
from pathlib import Path
from typing import Any, List, Optional, TextIO


class Sink:
    """Writes results as they arrive, and finishes the output on close().

    Pages are written as JSON lines; plain URLs, which are easier to pipe into other
    tools, as one per line. A ``.json`` file collects everything into one array instead,
    written on close() so an interrupted run still leaves valid JSON.
    """

    def __init__(
        self,
        stream: Optional[TextIO],
        as_array: bool = False,
        owns_stream: bool = False,
    ):
        self._stream = stream
        self._as_array = as_array
        self._owns_stream = owns_stream
        self._collected: List[Any] = []
        self.count = 0

    @classmethod
    def discard(cls) -> "Sink":
        """A sink that only counts, for a person watching results in a terminal."""
        return cls(None)

    @property
    def is_preview(self) -> bool:
        return self._stream is None

    @property
    def is_stdout(self) -> bool:
        return self._stream is sys.stdout

    def write(self, item: Any) -> None:
        """Writes ``item``, flushing each line so a reader on a pipe sees it at once."""
        self.count += 1
        if self._stream is None:
            return
        if self._as_array:
            self._collected.append(item)
            return

        line = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        self._stream.write(line + "\n")
        self._stream.flush()

    def close(self) -> None:
        if self._stream is None:
            return
        if self._as_array:
            json.dump(self._collected, self._stream, ensure_ascii=False, indent=2)
            self._stream.write("\n")
        if self._owns_stream:
            self._stream.close()


def open_sink(path: Optional[Path]) -> Sink:
    """Returns a sink writing to ``path``, or to stdout when no path is given."""
    if path is None:
        return Sink(sys.stdout)

    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("w", encoding="utf-8")
    return Sink(stream, as_array=path.suffix.lower() == ".json", owns_stream=True)
