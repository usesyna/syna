"""Protocol and destination checks that do not need a server."""

import imaplib
import socket
import ssl
from importlib.metadata import entry_points
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from syna_connector_imap import ImapConfig, ImapConnector, ImapSecrets
from syna_connector_imap.wire import folders, session
from syna_connector_sdk import Capability
from syna_connector_sdk.testing import ConnectorTester


def test_entry_point_and_defaults():
    (entry,) = entry_points(group="syna.connectors", name="imap")
    assert entry.load() is ImapConnector
    manifest = ImapConnector.manifest
    assert manifest.capabilities == {Capability.PULL, Capability.DISCOVERY}
    assert manifest.discovery_field == "folders"
    config = ImapConfig(host="mail.example.org", username="test")
    assert (config.security, config.port, config.folders) == ("ssl", 993, ["INBOX"])
    with pytest.raises(ValidationError, match="hostname"):
        ImapConfig(host="https://mail.example.org/", username="test")


def test_folder_flags_and_modified_utf7():
    server = Mock(spec=imaplib.IMAP4)
    server.capability.return_value = ("OK", [b"IMAP4rev1 SPECIAL-USE"])
    server.list.return_value = (
        "OK",
        [
            b'(\\Noselect) "/" "Parent"',
            b'() "/" "Parent/Receipts"',
            b'(\\Trash) "/" "Papierkorb"',
            b'() "/" "Papierkorb/2025"',
            b'(\\Junk) "/" "Localized unwanted"',
            b'(\\Drafts) "/" "Unsent"',
            b'() "." "INBOX.Deleted Items"',
            b'() "/" "Envoy&AOk-s &- re&AOc-us"',
            (b'() "/" {12}', b'Mail "notes"'),
        ],
    )
    result = folders(server)
    server.list.assert_called_once_with('""', '"*" RETURN (SPECIAL-USE)')
    assert set(result) == {"Parent/Receipts", "Envoyés & reçus", 'Mail "notes"'}
    assert result['Mail "notes"'] == r'"Mail \"notes\""'


def test_starttls_precedes_login(monkeypatch):
    server = Mock(spec=imaplib.IMAP4)
    monkeypatch.setattr("syna_connector_imap.wire._Connection", lambda _: server)
    with session(
        ImapConfig(host="example.org", username="me", security="starttls"),
        ImapSecrets(password="test-password"),
    ):
        pass
    assert [call[0] for call in server.method_calls] == ["starttls", "login", "logout"]
    context = server.starttls.call_args.args[0]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


async def test_unreachable_and_private_destinations(monkeypatch):
    config = {"username": "test", "host": "mail.example.org"}
    run = ConnectorTester(ImapConnector(), config=config, secrets={"password": "test-password"})
    monkeypatch.delenv("SYNA_CONNECTOR_ALLOWED_HOSTS", raising=False)
    resolve = Mock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 993))])
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    blocked = await run.check()
    assert not blocked.ok
    assert "SYNA_CONNECTOR_ALLOWED_HOSTS" in blocked.fix
    resolve.side_effect = socket.gaierror()
    missing = await run.check()
    assert not missing.ok
    assert "hostname" in missing.fix
    run.assert_no_secret_leaked(blocked, missing)


def test_ssl_pins_address_and_verifies_original_hostname(monkeypatch):
    from syna_connector_imap.wire import _Connection

    host = "mail.example.org"
    info = (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 993))
    resolve = Mock(return_value=[info])
    sock, tls = Mock(), Mock()
    monkeypatch.setenv("SYNA_CONNECTOR_ALLOWED_HOSTS", host)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", Mock(return_value=sock))
    monkeypatch.setattr(ssl, "create_default_context", Mock(return_value=tls))
    # Exercise socket setup without opening a socket or running the IMAP greeting.
    connection = _Connection.__new__(_Connection)
    connection.host, connection.port, connection.implicit_tls = host, 993, True
    assert connection._create_socket(30) is tls.wrap_socket.return_value
    resolve.assert_called_once_with(host, 993, type=socket.SOCK_STREAM)
    sock.connect.assert_called_once_with(("127.0.0.1", 993))
    tls.wrap_socket.assert_called_once_with(sock, server_hostname=host)
