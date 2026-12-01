"""Read-only IMAP connections and decoding of IMAP lists, quoted strings and literals."""

import base64
import imaplib
import ipaddress
import os
import re
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from syna_connector_sdk import ConnectorError, InvalidConfigurationError
from syna_connector_sdk.addresses import is_public, parse_allowed

from .config import ImapConfig, ImapSecrets

NETWORK_FIX = "Check the server hostname, port, firewall and IMAP service."
TLS_FIX = "Check the security mode, port, certificate hostname and trusted certificate chain."
FOLDER_FIX = (
    "Discover folders again and choose selectable mail folders outside trash, spam and drafts."
)
NEVER = {
    "trash",
    "deleted items",
    "deleted messages",
    "bin",
    "junk",
    "junk mail",
    "junk e-mail",
    "spam",
    "draft",
    "drafts",
}
FLAGS = {b"\\noselect", b"\\trash", b"\\junk", b"\\spam", b"\\drafts"}


def protocol_error() -> ConnectorError:
    return ConnectorError(
        "The server returned an unexpected IMAP response.",
        fix="Check the IMAP service and try the sync again.",
    )


class _Connection(imaplib.IMAP4):
    """Connect to a checked address and use the original hostname for TLS and SNI."""

    def __init__(self, config: ImapConfig):
        self.implicit_tls = config.security == "ssl"
        super().__init__(config.host, config.port, timeout=30)

    def _log(self, line: str) -> None:
        """Disable imaplib's command history, which otherwise records the LOGIN password."""

    def _mesg(self, line: str, *args: object) -> None:
        """Keep protocol traces private even when the process enables imaplib debugging."""

    def _create_socket(self, timeout: float) -> socket.socket:
        names, networks = parse_allowed(
            os.environ.get("SYNA_CONNECTOR_ALLOWED_HOSTS", "").split(",")
        )
        infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        for _, _, _, _, endpoint in infos:
            address = ipaddress.ip_address(endpoint[0])
            if (
                self.host not in names
                and not is_public(address)
                and not any(address in net for net in networks)
            ):
                raise InvalidConfigurationError(
                    "The IMAP server resolves to a private or local address.",
                    fix="Ask the operator to allow this host in SYNA_CONNECTOR_ALLOWED_HOSTS.",
                )
        for family, kind, proto, _, endpoint in infos:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(timeout)
            try:
                sock.connect(endpoint)
            except OSError:
                sock.close()
                continue
            if self.implicit_tls:
                try:
                    return ssl.create_default_context().wrap_socket(sock, server_hostname=self.host)
                except BaseException:
                    sock.close()
                    raise
            return sock
        raise OSError("No reachable IMAP address")


@contextmanager
def session(config: ImapConfig, secrets: ImapSecrets) -> Iterator[imaplib.IMAP4]:
    client = None
    try:
        client = _Connection(config)
        if config.security == "starttls":
            try:
                client.starttls(ssl.create_default_context())
            except imaplib.IMAP4.error:
                raise InvalidConfigurationError(
                    "The server refused STARTTLS.", fix=TLS_FIX
                ) from None
        try:
            client.login(quote(config.username), secrets.password.get_secret_value())
        except imaplib.IMAP4.abort:
            raise
        except UnicodeError:
            raise InvalidConfigurationError(
                "The IMAP login needs an ASCII username and password.",
                fix="Use a username and password, or an app password, with ASCII characters only.",
            ) from None
        except imaplib.IMAP4.error:
            raise InvalidConfigurationError(
                "The IMAP login failed.",
                fix="Verify the username and password. Your provider may require an app password.",
            ) from None
        yield client
    except ssl.SSLError:
        raise InvalidConfigurationError("The IMAP TLS handshake failed.", fix=TLS_FIX) from None
    except (OSError, imaplib.IMAP4.abort):
        raise ConnectorError(
            "The IMAP server could not be reached or disconnected.", fix=NETWORK_FIX
        ) from None
    except imaplib.IMAP4.error:
        raise protocol_error() from None
    finally:
        if client:
            with suppress(imaplib.IMAP4.error, OSError):
                client.logout()


def quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


type Value = bytes | list[Value] | None


def values(response: list) -> list[Value]:
    """Parse imaplib's fragments without interpreting literal octets as IMAP syntax."""
    tokens = re.compile(rb'\s+|[()]|"(?:\\.|[^"\\])*"|[^\s()"]+')
    stack: list[list[Value]] = [[]]
    for fragment in response:
        if fragment is None:
            continue
        literal = None
        if isinstance(fragment, tuple):
            fragment, literal = fragment
            fragment = re.sub(rb"\{\d+\}$", b"", fragment)
        for match in tokens.finditer(fragment):
            token = match[0]
            if token == b"(":
                child: list[Value] = []
                stack[-1].append(child)
                stack.append(child)
            elif token == b")":
                if len(stack) == 1:
                    raise protocol_error()
                stack.pop()
            elif token.startswith(b'"'):
                stack[-1].append(re.sub(rb"\\(.)", rb"\1", token[1:-1]))
            elif not token.isspace():
                stack[-1].append(None if token.upper() == b"NIL" else token)
        if literal is not None:
            stack[-1].append(literal)
    if len(stack) != 1:
        raise protocol_error()
    return stack[0]


def folders(client: imaplib.IMAP4) -> dict[str, str]:
    """Return display names mapped to the quoted wire names supplied by LIST."""
    status, capabilities = client.capability()
    if status != "OK":
        raise protocol_error()
    if b"SPECIAL-USE" in b" ".join(capabilities).upper().split():
        status, rows = client.list('""', '"*" RETURN (SPECIAL-USE)')
    else:
        status, rows = client.list()
    if status != "OK":
        raise protocol_error()
    entries = []
    blocked = []
    for row in rows:
        if not row:
            continue
        flags, delimiter, raw, *_ = values([row])
        if not isinstance(flags, list) or not isinstance(raw, bytes):
            raise protocol_error()
        # IMAP4rev1 mailbox names use modified UTF-7.
        name = re.sub(
            r"&([A-Za-z0-9+,]*)-",
            lambda m: (
                base64.b64decode(m[1].replace(",", "/") + "===").decode("utf-16-be")
                if m[1]
                else "&"
            ),
            raw.decode("ascii"),
        )
        sep = delimiter.decode("ascii") if delimiter else None
        flags = {f.lower() for f in flags}
        parts = name.casefold().split(sep) if sep else [name.casefold()]
        if any(part in NEVER for part in parts) or flags & (FLAGS - {b"\\noselect"}):
            blocked.append((name, sep))
        if flags.isdisjoint(FLAGS) and not any(ord(c) < 32 for c in name):
            entries.append(
                ("INBOX" if name.casefold() == "inbox" else name, quote(raw.decode("ascii")))
            )
    return {
        name: wire
        for name, wire in entries
        if not any(name == bad or (sep and name.startswith(bad + sep)) for bad, sep in blocked)
    }


def selected(client: imaplib.IMAP4, config: ImapConfig) -> dict[str, str]:
    available = folders(client)
    for name in config.folders:
        if name not in available:
            raise InvalidConfigurationError(
                f"The folder '{name}' is missing or excluded.", fix=FOLDER_FIX
            )
    return {name: available[name] for name in config.folders}


def examine(client: imaplib.IMAP4, folder: str) -> tuple[int, int]:
    status, _ = client.select(folder, readonly=True)
    if status != "OK":
        raise InvalidConfigurationError("The selected folder could not be opened.", fix=FOLDER_FIX)
    _, validity = client.response("UIDVALIDITY")
    _, next_uid = client.response("UIDNEXT")
    if not validity[0]:
        raise protocol_error()
    return int(validity[0]), int(next_uid[0]) if next_uid[0] else 0
