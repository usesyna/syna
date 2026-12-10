"""The name an agent shows under: what it is called in the places that say who wrote."""

# What a browser-like or generic user agent starts with: it names no client.
_GENERIC = frozenset({"mozilla", "curl", "wget", "okhttp"})
_PREFIX = "python-"
NAME_MAX = 120


def _clean(name: str | None) -> str | None:
    cleaned = " ".join((name or "").split())
    return cleaned or None


def user_agent_name(user_agent: str | None) -> str | None:
    """The client of a user agent such as ``python-httpx/0.28.1``: ``httpx``, without version."""
    product = (_clean(user_agent) or "").split(" ", 1)[0].split("/", 1)[0]
    if product.lower().startswith(_PREFIX):
        product = product[len(_PREFIX) :]
    if not product or product.lower() in _GENERIC or not any(c.isalpha() for c in product):
        return None
    return product


def client_name(
    info_name: str | None, token_name: str | None, user_agent: str | None
) -> str | None:
    """The name the client gave itself at the handshake, else the name of the token it was
    given (an OAuth connection is named after its client), else its user agent, cleaned.
    None when none says anything: readers show a generic agent."""
    name = _clean(info_name) or _clean(token_name) or user_agent_name(user_agent)
    return name[:NAME_MAX] if name else None
