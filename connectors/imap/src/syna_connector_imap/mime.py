"""Use the MIME tree and part headers to select text sections without fetching files."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from email.message import EmailMessage

from .wire import Value, protocol_error


@dataclass(frozen=True)
class Part:
    section: str
    headers: EmailMessage

    def decode(self, data: bytes) -> str:
        message = EmailMessage()
        message["Content-Transfer-Encoding"] = self.headers.get("Content-Transfer-Encoding", "7bit")
        message.set_payload(data)
        raw = message.get_payload(decode=True) or b""
        try:
            return raw.decode(self.headers.get_content_charset() or "utf-8", "replace")
        except LookupError:
            return raw.decode("utf-8", "replace")


def parts(
    tree: list[Value],
    headers: EmailMessage,
    part_headers: Callable[[str], EmailMessage],
    path: str = "",
) -> Iterator[Part]:
    """Visit MIME nodes by section number. An attached multipart is itself a file."""
    if not tree:
        raise protocol_error()
    disposition = headers.get_content_disposition()
    mime = headers.get_content_type()
    if mime.startswith("image/") and (
        disposition == "inline" or (disposition != "attachment" and headers.get("Content-ID"))
    ):
        return
    if headers.get_filename() or disposition == "attachment":
        if headers.get_filename():
            yield Part(path or "1", headers)
    elif isinstance(tree[0], list):
        # BODYSTRUCTURE starts a multipart with its child trees. Extended attributes
        # such as disposition are optional, so read the actual MIME headers of each child.
        for index, child in enumerate(tree, 1):
            if not isinstance(child, list):
                break
            section = f"{path}.{index}" if path else str(index)
            yield from parts(child, part_headers(section), part_headers, section)
    elif (
        isinstance(tree[0], bytes)
        and tree[0].lower() == b"text"
        and mime in {"text/plain", "text/html"}
    ):
        # In a multipart/digest a child without a Content-Type can be an embedded message.
        yield Part(path or "1", headers)
