"""Guided setup: check, discover and estimate, with what is said when it fails."""

import pytest
from gmail_fakes import GMAIL, LABELS, MAILBOX, SYNA, connect, gmail, listing, queries
from pydantic import ValidationError
from syna_connector_gmail import GmailConfig, GmailConnector
from syna_connector_google_common.testing import (
    ACCESS_TOKEN,
    OAUTH_CONFIG,
    OAUTH_SECRETS,
    SERVICE_ACCOUNT_EMAIL,
    TOKEN_URL,
    add_token,
    jwt_parts,
)
from syna_connector_sdk.testing import ConnectorTester, MockSource


def test_manifest_describes_the_setup_form():
    described = GmailConnector.manifest.describe()
    assert described["key"] == "gmail"
    assert described["discovery_field"] == "labels"
    assert described["capabilities"] == ["actions", "discovery", "pull"]
    assert described["config_schema"]["required"] == ["auth"]
    assert set(described["secrets_schema"]["properties"]) == {
        "service_account_json",
        "client_secret",
        "refresh_token",
    }


def test_the_default_imports_only_the_syna_label():
    config = GmailConfig(auth="oauth")
    assert (config.labels, config.query) == (["syna"], "")


def test_the_whole_mailbox_cannot_be_selected_by_accident():
    with pytest.raises(ValidationError, match="at least one label or a search"):
        GmailConfig(auth="oauth", labels=[], query="  ")
    assert GmailConfig(auth="oauth", labels=[], query="from:x@acme.example").labels == []


def test_spam_and_trash_cannot_be_chosen():
    for label in ("SPAM", "trash"):
        with pytest.raises(ValidationError, match="never imported"):
            GmailConfig(auth="oauth", labels=[label])


def test_labels_are_cleaned():
    config = GmailConfig(auth="oauth", labels=[" syna ", "Syna", "", "Clients/Acme"])
    assert config.labels == ["syna", "Clients/Acme"]


async def test_check_with_a_service_account_acting_as_the_mailbox():
    source = gmail()
    run = connect(source)
    result = await run.check()
    assert result.ok
    assert result.message == (
        f"Connected to the mailbox {MAILBOX}. Imported: conversations labelled 'syna'."
    )
    token, *calls = source.requests
    assert str(token.url) == TOKEN_URL
    _, claims, _, _ = jwt_parts(
        dict(x.split("=") for x in token.content.decode().split("&"))["assertion"]
    )
    assert claims["sub"] == MAILBOX
    assert claims["iss"] == SERVICE_ACCOUNT_EMAIL
    assert claims["scope"] == "https://www.googleapis.com/auth/gmail.readonly"
    assert all(r.headers["Authorization"] == f"Bearer {ACCESS_TOKEN}" for r in calls)
    run.assert_no_secret_leaked(result)


async def test_check_with_oauth_and_a_search():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"q": "from:board@acme.example"}, json=listing())
    run = ConnectorTester(
        GmailConnector(),
        source=source,
        config={**OAUTH_CONFIG, "labels": [], "query": "from:board@acme.example"},
        secrets=OAUTH_SECRETS,
    )
    result = await run.check()
    assert result.ok
    assert result.message.endswith("Imported: conversations matching 'from:board@acme.example'.")


async def test_check_explains_how_to_create_the_label():
    source = MockSource()
    add_token(source)
    source.add("GET", f"{GMAIL}/profile", json={"emailAddress": MAILBOX, "historyId": "1"})
    source.add("GET", f"{GMAIL}/labels", json={"labels": [LABELS[0]]})
    result = await connect(source).check()
    assert not result.ok
    assert result.message == f"There is no label named 'syna' in {MAILBOX}."
    assert "Create filter" in result.fix
    assert "Apply the label" in result.fix


async def test_check_reports_a_search_gmail_does_not_understand():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", status=400, json={"error": {"code": 400}})
    result = await connect(source, query="label:(").check()
    assert not result.ok
    assert result.message == "Gmail does not understand the search of this connection."


async def test_check_without_domain_wide_delegation():
    source = MockSource()
    source.add("POST", TOKEN_URL, status=401, json={"error": "unauthorized_client"})
    result = await connect(source).check()
    assert not result.ok
    assert "not allowed to act as users" in result.message
    assert "gmail.readonly" in result.fix


async def test_a_service_account_must_act_as_a_user():
    result = await connect(MockSource(), impersonate=None).check()
    assert not result.ok
    assert "Act as user" in result.fix


async def test_check_when_the_gmail_api_is_not_enabled():
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        f"{GMAIL}/profile",
        status=403,
        json={"error": {"code": 403, "details": [{"reason": "SERVICE_DISABLED"}]}},
    )
    result = await connect(source).check()
    assert not result.ok
    assert result.message == (
        "The Gmail API is not enabled in the Google Cloud project of these credentials."
    )


async def test_check_when_the_scope_was_not_granted():
    source = MockSource()
    add_token(source)
    source.add(
        "GET",
        f"{GMAIL}/profile",
        status=403,
        json={"error": {"code": 403, "errors": [{"reason": "insufficientPermissions"}]}},
    )
    run = ConnectorTester(
        GmailConnector(), source=source, config=OAUTH_CONFIG, secrets=OAUTH_SECRETS
    )
    result = await run.check()
    assert not result.ok
    assert "Authorize Syna again" in result.fix


async def test_discover_lists_the_user_labels():
    source = gmail()
    resources = await connect(source).discover()
    assert [(r.id, r.description) for r in resources] == [
        ("Clients/Acme", "Gmail label"),
        ("syna", "Gmail label"),
    ]


async def test_estimate_adds_up_the_counts_gmail_gives():
    source = gmail()
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": SYNA}, json=listing(estimate=12))
    source.add("GET", f"{GMAIL}/threads", params={"labelIds": "Label_2"}, json=listing(estimate=3))
    estimate = await connect(source, labels=["syna", "Clients/Acme"]).estimate()
    assert estimate.items == 15
    assert "counted once for each" in estimate.note
    assert all(query["maxResults"] == "1" for query in queries(source, "/threads"))
