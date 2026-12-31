"""Addresses of the source site, as people pasted them in its texts over the years."""

import base64
import re
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qs, unquote, unquote_plus, urljoin, urlsplit

_ISSUE = r"[A-Za-z][A-Za-z0-9_]+-\d+"
_BLOG_DAY = re.compile(r"\d{4}/\d{1,2}/\d{1,2}/(.+)")
# After the context path of the server ("/confluence", "/wiki"), which may not be there.
_CONTEXT = r"^(?:/[\w.~-]+)??"
_PATHS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(_CONTEXT + pattern))
    for kind, pattern in (
        ("content", r"/spaces/[^/]+/(?:pages|blog)/(?:\d{4}/\d{2}/\d{2}/)?(?P<id>\d+)(?:/|$)"),
        ("space", r"/spaces/(?P<key>~?[\w.-]+)(?:/(?:overview|pages|blog))?/?$"),
        ("display", r"/display/(?P<key>[^/]+)(?:/(?P<title>.+?))?/?$"),
        ("tiny", r"/x/(?P<tiny>[\w-]+)/?$"),
        (
            "attachment",
            r"/(?:download/(?:attachments|thumbnails)|secure/(?:attachment|thumbnail))"
            r"/(?P<id>\d+)/(?P<name>[^/]+)$",
        ),
        ("embedded", r"/download/(?:attachments|thumbnails)/embedded-page/.+/(?P<name>[^/]+)$"),
        ("issue", rf"/(?:browse|projects/[^/]+/issues)/(?P<key>{_ISSUE})/?$"),
        ("user", r"/(?:secure/ViewProfile\.jspa|users/viewuserprofile\.action)$"),
        ("action", r"/(?:[\w-]+/)*[\w-]+\.action$"),
        ("mobile", r"/plugins/servlet/mobile$"),
    )
)


@dataclass(frozen=True, slots=True)
class Address:
    # "page", "blog", "content", "space", "attachment", "issue", "user" or "site" (any other).
    kind: str
    # A title, an id, a key or the name of a file.
    target: str
    space_key: str | None = None
    # The page an attachment is on.
    content_id: str | None = None
    fragment: str = ""
    # The same address in full, for what was not imported.
    absolute: str | None = None


def same_site(host: str, other: str) -> bool:
    """Whether two hosts belong to one company: the Jira next to the Confluence."""
    ours, theirs = host.lower().split("."), other.lower().split(".")
    if ours == theirs:
        return True
    count = 3 if len(ours) > 2 and len(ours[-2]) <= 3 and len(ours[-1]) == 2 else 2
    return len(ours) > count - 1 and len(ours) >= count and ours[-count:] == theirs[-count:]


def read_address(href: str, base_url: str | None) -> Address | None:
    """What an address of the site points to; None when it is of the web."""
    try:
        parts = urlsplit(href.strip())
        base = urlsplit(base_url) if base_url else None
    except ValueError:
        return None
    if parts.scheme and parts.scheme.lower() not in ("http", "https"):
        return None
    if parts.netloc:
        if base is None or not base.hostname or not parts.hostname:
            return None
        if parts.hostname.lower() != base.hostname.lower():
            found = _read(parts) if same_site(base.hostname, parts.hostname) else None
            return _with(found, parts, href) if found and found.kind == "issue" else None
        # Another application of the same server, beside this one.
        context = base.path.rstrip("/")
        found = _read(parts)
        if found is None and context and not parts.path.startswith(context):
            return None
        return _with(found or Address("site", parts.path), parts, href)
    if not parts.path.startswith("/"):
        if not re.match(r"(?:[\w-]+/)*[\w-]+\.action$", parts.path):
            return None
        parts = parts._replace(path=f"/pages/{parts.path.rsplit('/', 1)[-1]}")
    found = _read(parts) or Address("site", parts.path)
    absolute = None
    if base is not None and base.scheme and base.netloc:
        context = base.path.rstrip("/")
        path = parts.path
        if context and not path.startswith(f"{context}/"):
            path = context + path
        absolute = urljoin(
            f"{base.scheme}://{base.netloc}", parts._replace(path=path, scheme="").geturl()
        )
    return _with(found, parts, absolute)


def _with(found: Address, parts: SplitResult, absolute: str | None) -> Address:
    return Address(
        found.kind,
        found.target,
        found.space_key,
        found.content_id,
        unquote(parts.fragment),
        absolute,
    )


def _read(parts: SplitResult) -> Address | None:
    query = {
        key.lower(): values[-1]
        for key, values in parse_qs(parts.query, max_num_fields=None).items()
    }
    for kind, pattern in _PATHS:
        match = pattern.match(parts.path)
        if match is None:
            continue
        if kind == "content":
            return Address("content", match["id"])
        if kind == "space":
            return Address("space", unquote(match["key"]))
        if kind == "display":
            return _display(unquote_plus(match["key"]), match["title"])
        if kind == "tiny":
            content_id = tiny_id(match["tiny"])
            return Address("content", content_id) if content_id else None
        if kind == "attachment":
            content_id = match["id"] if "/download/" in parts.path else None
            return Address("attachment", unquote_plus(match["name"]), content_id=content_id)
        if kind == "embedded":
            return Address("attachment", unquote_plus(match["name"]))
        if kind == "issue":
            return Address("issue", match["key"].upper())
        if kind == "user":
            return Address("user", query.get("name") or query.get("username") or "")
        if kind == "mobile":
            found = re.search(r"content/view/(\d+)", parts.fragment)
            return Address("content", found[1]) if found else None
        if content_id := query.get("pageid"):
            return Address("content", content_id)
        if title := query.get("title"):
            return Address("page", title, query.get("spacekey") or query.get("key"))
        if key := query.get("key") or query.get("spacekey"):
            return Address("space", key)
        return None
    return None


def _display(key: str, title: str | None) -> Address:
    if not title:
        return Address("user", key[1:]) if key.startswith("~") else Address("space", key)
    if day := _BLOG_DAY.fullmatch(title):
        return Address("blog", unquote_plus(day[1]), key)
    return Address("page", unquote_plus(title), key)


def tiny_id(code: str) -> str | None:
    """The page id in a short link: eight bytes, the smallest first, in base64 without the
    zeros at the end."""
    text = code.replace("-", "/").replace("_", "+")
    if len(text) > 11:
        return None
    try:
        raw = base64.b64decode(text.ljust(11, "A") + "=")
    except ValueError:
        return None
    number = int.from_bytes(raw, "little")
    return str(number) if 0 < number < 2**63 else None
