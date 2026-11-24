"""Source encoding and the only HTML response used to run page code."""

from fastapi.responses import HTMLResponse
from pycrdt import Doc, Text

# Keep the source in a Yjs text separate from the BlockNote document. Page
# history can store the same bytes as any other page, including on downgrade.
_SOURCE = "html"

SANDBOX = (
    "allow-scripts allow-popups allow-popups-to-escape-sandbox "
    "allow-forms allow-modals allow-downloads"
)


def encode(source: str) -> bytes:
    doc = Doc()
    doc[_SOURCE] = Text(source)
    return doc.get_update()


def decode(state: bytes | None) -> str:
    if not state:
        return ""
    doc = Doc()
    doc.apply_update(state)
    return str(doc.get(_SOURCE, type=Text))


def response(source: str) -> HTMLResponse:
    return HTMLResponse(
        source,
        headers={
            "Content-Security-Policy": (
                f"sandbox {SANDBOX}; frame-ancestors 'self'; "
                "base-uri 'none'; object-src 'none'; frame-src 'none'; "
                "default-src http: https: data: blob:; "
                "script-src 'unsafe-inline' 'unsafe-eval' http: https: blob:; "
                "style-src 'unsafe-inline' http: https:; "
                "connect-src http: https: ws: wss:; form-action http: https:"
            ),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "private, no-store",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Cross-Origin-Opener-Policy": "same-origin",
            "X-Robots-Tag": "noindex, nofollow",
        },
    )
