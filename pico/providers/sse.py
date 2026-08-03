"""Small standards-aware SSE frame decoder used by provider adapters."""

from dataclasses import dataclass
import codecs
from typing import Iterable, Iterator


@dataclass(frozen=True)
class SSEFrame:
    event: str | None
    data: str
    event_id: str | None = None
    retry_ms: int | None = None


class SSEDecoder:
    def __init__(self):
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._buffer = ""
        self._event: str | None = None
        self._data: list[str] = []
        self._event_id: str | None = None
        self._retry_ms: int | None = None

    def feed(self, chunk: bytes) -> list[SSEFrame]:
        self._buffer += self._decoder.decode(chunk)
        frames: list[SSEFrame] = []
        while True:
            newline = self._buffer.find("\n")
            if newline < 0:
                break
            line = self._buffer[:newline]
            self._buffer = self._buffer[newline + 1:]
            if line.endswith("\r"):
                line = line[:-1]
            frame = self._feed_line(line)
            if frame is not None:
                frames.append(frame)
        return frames

    def finish(self) -> list[SSEFrame]:
        self._buffer += self._decoder.decode(b"", final=True)
        frames: list[SSEFrame] = []
        if self._buffer:
            line = self._buffer[:-1] if self._buffer.endswith("\r") else self._buffer
            self._buffer = ""
            frame = self._feed_line(line)
            if frame is not None:
                frames.append(frame)
        # Do not implicitly dispatch an unterminated event at EOF.  A blank line is the
        # SSE commit boundary, just as ResponseCompleted is the model commit boundary.
        return frames

    def _feed_line(self, line: str) -> SSEFrame | None:
        if line == "":
            if not self._data and self._event is None and self._event_id is None and self._retry_ms is None:
                return None
            frame = SSEFrame(
                event=self._event,
                data="\n".join(self._data),
                event_id=self._event_id,
                retry_ms=self._retry_ms,
            )
            self._event = None
            self._data = []
            self._retry_ms = None
            return frame
        if line.startswith(":"):
            return None
        field, separator, value = line.partition(":")
        if separator and value.startswith(" "):
            value = value[1:]
        if field == "event":
            self._event = value
        elif field == "data":
            self._data.append(value)
        elif field == "id" and "\x00" not in value:
            self._event_id = value
        elif field == "retry" and value.isdigit():
            self._retry_ms = int(value)
        return None


def decode_sse_chunks(chunks: Iterable[bytes]) -> Iterator[SSEFrame]:
    decoder = SSEDecoder()
    for chunk in chunks:
        yield from decoder.feed(chunk)
    yield from decoder.finish()
