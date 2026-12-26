"""E-mail: the SMTP transport, the template, invitations and notification e-mails.

Nothing reaches the network: an in-process SMTP server for the transport, a
recording transport everywhere else.
"""

import asyncio
import json
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from syna import cli, crypto, mail
from syna.automations.engine import page_mirror
from syna.config import get_settings
from syna.memory.service import create_fact
from syna.notifications import email as notification_email
from syna.notifications.models import Notification
from syna.notifications.tasks import send_mail
from syna.pages import verification
from syna.pages.models import Page
from syna.palette_colors import COLOURS
from syna.realtime.models import RealtimeConnection
from syna.workspaces import trash
from syna.workspaces.models import Workspace

from .automation_support import install_model, only_defaults
from .automation_support import run_due as run_automations
from .conftest import Actor, Api, World
from .messaging import add_member, create_channel, join, mention, post
from .search_support import note
from .test_automations_living import add_block
from .test_comments import mention as comment_mention
from .test_comments import open_thread
from .test_page_memory import create
from .test_page_verification import expire


class Outbox:
    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []

    async def deliver(self, message: EmailMessage) -> None:
        self.messages.append(message)

    def text(self, index: int = -1) -> str:
        return self.messages[index].get_body(("plain",)).get_content()

    def html(self, index: int = -1) -> str:
        return self.messages[index].get_body(("html",)).get_content()


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> Iterator[Outbox]:
    """E-mail on, delivered to a recording transport."""
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.corp-mail.org")
    outbox = Outbox()
    previous = mail.set_transport(outbox)
    yield outbox
    mail.set_transport(previous)


@pytest.fixture
async def rita(api: Api, world: World) -> Actor:
    """An editor of Acme whose address can receive e-mail."""
    return await api.join(world.owner, world.acme, "rita@corp-mail.org", clearance_rank=10)


async def send_due(
    db: AsyncSession, user: Actor, source_id: str, *, source_type: str = "conversation"
) -> int:
    """Run the e-mail step as if the delay had passed."""
    await db.execute(
        update(Notification)
        .where(
            Notification.user_id == user.id,
            Notification.source_type == source_type,
            Notification.source_id == uuid.UUID(source_id),
        )
        .values(created_at=Notification.created_at - timedelta(minutes=11))
    )
    await db.commit()
    sent = await notification_email._send(db, user.id, source_type, uuid.UUID(source_id))
    await db.commit()
    return sent


# --- The transport and the template ---------------------------------------------


class FakeSmtpServer:
    """Just enough SMTP for ``smtplib``: EHLO, MAIL, RCPT, DATA, QUIT."""

    def __init__(self) -> None:
        self.received: list[bytes] = []

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"220 fake ESMTP\r\n")
        while line := await reader.readline():
            command = line.decode().strip().upper()
            if command.startswith(("EHLO", "HELO")):
                writer.write(b"250-fake\r\n250 8BITMIME\r\n")
            elif command.startswith(("MAIL", "RCPT", "RSET", "NOOP")):
                writer.write(b"250 ok\r\n")
            elif command == "DATA":
                writer.write(b"354 go ahead\r\n")
                await writer.drain()
                data = b""
                while (chunk := await reader.readline()) != b".\r\n":
                    data += chunk
                self.received.append(data)
                writer.write(b"250 queued\r\n")
            elif command == "QUIT":
                writer.write(b"221 bye\r\n")
                await writer.drain()
                break
            else:
                writer.write(b"502 no\r\n")
            await writer.drain()
        writer.close()


async def test_the_smtp_transport_talks_to_a_server(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeSmtpServer()
    listening = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    port = listening.sockets[0].getsockname()[1]
    settings = get_settings()
    for name, value in (("smtp_host", "127.0.0.1"), ("smtp_port", port), ("smtp_tls", "none")):
        monkeypatch.setattr(settings, name, value)
    async with listening:
        sent = await mail.send(
            mail.compose("ops@corp-mail.org", "Hello", title="Hi", paragraphs=["It works"])
        )
    assert sent is True
    message = message_from_bytes(server.received[0], policy=policy.default)
    assert message["Subject"] == "Hello"
    assert message["To"] == "ops@corp-mail.org"
    assert "It works" in message.get_body(("plain",)).get_content()


def test_the_template_escapes_and_loads_nothing_remote_but_the_logo() -> None:
    hostile = '<img src="https://tracker.test/x.png">'
    email = mail.compose(
        "a@corp-mail.org",
        "Line\nbreak",
        title="<b>Title</b>",
        paragraphs=[hostile],
        sender=(mail.Person("<i>Marco</i>"), "invited you & others"),
        workspace=mail.Place("<u>Acme</u>", "<x>"),
        info=("<s>Role</s>", hostile),
        items=[
            mail.Item(
                mail.Person("<Ann>", "<!>"),
                "said <this>",
                time="10:42",
                quote=hostile,
                link=("<Reply>", "https://syna.corp-mail.org/x?a=1&b=2"),
            )
        ],
        action=("Open", "https://syna.corp-mail.org/x"),
        note="Valid until <soon>.",
        footer="<footer>",
        footer_links=[("<Prefs>", "https://syna.corp-mail.org/p")],
    )
    assert re.findall(r"<img [^>]*>", email.html) == [
        f'<img src="{get_settings().public_base_url.rstrip("/")}/email-logo.png" width="28" '
        'height="28" alt="" style="display:block;border:0;border-radius:7px;">'
    ]
    for raw in (
        "<b>Title</b>",
        "<i>Marco</i>",
        "<u>Acme</u>",
        "<s>Role</s>",
        "<Ann>",
        "<x>",
        "<!>",
    ):
        assert raw not in email.html
    for raw in ("<Reply>", "<soon>", "<footer>", "<Prefs>"):
        assert raw not in email.html
    assert "&lt;img" in email.html
    assert "a=1&amp;b=2" in email.html
    assert email.text.startswith("<x> <u>Acme</u>")
    assert "* <Ann> said <this> (10:42)" in email.text
    assert "> " + hostile in email.text


def test_the_template_has_a_dark_mode_and_a_plain_text_alternative() -> None:
    email = mail.compose(
        "a@corp-mail.org",
        "Hello",
        title="Hello",
        language="it",
        paragraphs=["Some text"],
        action=("Open", "https://syna.corp-mail.org/x"),
        footer="Footer",
    )
    assert '<meta name="color-scheme" content="light dark">' in email.html
    assert "@media (prefers-color-scheme: dark)" in email.html
    assert '<html lang="it">' in email.html
    assert "fonts.googleapis.com" in email.html
    host = urlsplit(get_settings().public_base_url).hostname
    assert f">Footer<br>{host}<" in email.html
    assert email.text == (
        f"Hello\n\nSome text\n\nOpen\nhttps://syna.corp-mail.org/x\n\n--\nFooter\nSyna · {host}\n"
    )


def test_the_test_e_mail_comes_in_both_languages() -> None:
    english, italian = (mail.test_message("a@corp-mail.org", language) for language in ("en", "it"))
    assert (english.subject, italian.subject) == ("Syna test e-mail", "Email di prova di Syna")
    assert "L&#x27;email funziona" in italian.html
    assert "E-mail works" in english.text
    assert "SMTP" in italian.text


def test_a_workspace_icon_that_is_not_an_emoji_never_breaks_the_tile() -> None:
    def tile(icon: str | None) -> str:
        return mail._tile(mail.Place("Acme", icon), 26)

    assert ">🚀<" in tile("🚀")
    assert ">1️⃣<" in tile("1️⃣")
    assert tile("TEAM") == tile("") == tile(None)
    assert ">A<" in tile(None)


def test_initials_have_the_colour_they_have_in_the_app() -> None:
    def colour(name: str) -> str:
        email = mail.compose("a@b.org", "s", title="t", sender=(mail.Person(name), "x"))
        return re.search(r'class="em-av" style="[^"]*background:(#\w+)', email.html).group(1)

    # As ``identityFor`` of Avatar.tsx: 65 % 6 is 5, the sixth colour.
    assert colour("A") == "#4E6272"
    assert len({colour(chr(65 + number)) for number in range(6)}) == 6
    assert [mail.initials(name) for name in ("Marco Rossi", "editor", "a b c", "")] == [
        "MR",
        "E",
        "AC",
        "?",
    ]


def test_the_sender_name_is_sanitized_and_keeps_the_configured_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "smtp_sender", "Syna <syna@corp-mail.org>")
    email = mail.compose("a@corp-mail.org", "s", title="t", from_name='Marco "<x>"\r\nBcc: z@y.org')
    message = mail._message(email)
    assert message["From"].endswith("<syna@corp-mail.org>")
    assert message["From"] == '"Marco x Bcc z y.org via Syna" <syna@corp-mail.org>'
    assert "\n" not in message["From"]
    plain = mail._message(mail.compose("a@corp-mail.org", "s", title="t"))
    assert plain["From"] == "Syna <syna@corp-mail.org>"
    blank = mail._message(mail.compose("a@corp-mail.org", "s", title="t", from_name=' <>"" '))
    assert blank["From"] == "Syna <syna@corp-mail.org>"


def test_reserved_domains_never_receive_e_mail() -> None:
    for address in (
        "a@example.com",
        "a@mail.example.org",
        "a@corp.example",
        "a@host.test",
        "a@x.invalid",
        "not an address",
    ):
        assert not mail.deliverable(address), address
    assert mail.deliverable("a@corp-mail.org")


async def test_e_mail_off_sends_nothing_and_is_never_an_error() -> None:
    assert not mail.configured()
    assert await mail.send(mail.compose("a@corp-mail.org", "x", title="x", paragraphs=[])) is False


# --- Invitations ----------------------------------------------------------------------


async def invitation_jobs(db: AsyncSession) -> list[dict]:
    rows = await db.execute(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = 'mail.send' ORDER BY id")
    )
    return [json.loads(crypto.decrypt(row[0]["envelope"])) for row in rows]


async def test_invitations_are_e_mailed_when_smtp_is_configured(
    db: AsyncSession, world: World, smtp: Outbox
) -> None:
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": "new@corp-mail.org", "role": "viewer", "clearance_rank": 0},
    )
    assert response.status_code == 201
    created = response.json()
    assert created["emailed"] is True
    [job] = await invitation_jobs(db)
    assert job["to"] == "new@corp-mail.org"
    assert created["link"] in job["text"]
    assert "Acme" in job["subject"]
    # The envelope is stored encrypted: the token is not readable in the queue.
    raw = await db.scalar(text("SELECT args::text FROM procrastinate_jobs"))
    assert created["token"] not in raw
    reserved = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": "new@example.com", "role": "viewer", "clearance_rank": 0},
    )
    assert reserved.json()["emailed"] is False


async def invite(world: World, email: str = "new@corp-mail.org", **fields) -> dict:
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": email, "role": "editor", "clearance_rank": 0, **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_an_invitation_is_in_english_by_default(
    db: AsyncSession, world: World, smtp: Outbox
) -> None:
    await world.owner.client.patch(f"/workspaces/{world.acme}", json={"icon": "🚀"})
    created = await invite(world)
    [job] = await invitation_jobs(db)
    assert job["subject"] == "Olivia invited you to 🚀 Acme"
    assert job["from_name"] == "Olivia Owner"
    assert ">Join Acme</h1>" in job["html"]
    assert ">🚀</div>" in job["html"]
    assert "Acme uses Syna" in job["text"]
    assert ">OO<" in job["html"]
    assert "invited you to work together" in job["text"]
    assert "You will join as an editor" in job["text"]
    assert ">Accept the invitation</a>" in job["html"]
    assert "Did not expect this e-mail?" in job["text"]
    assert created["link"] in job["text"]
    assert created["link"] in job["html"]
    assert 'lang="en"' in job["html"]
    assert "@media (prefers-color-scheme: dark)" in job["html"]
    expires = datetime.fromisoformat(created["expires_at"])
    assert f"The link works until {mail.format_date(expires, 'en')}." in job["text"]


@pytest.mark.parametrize("legacy_job", [False, True])
async def test_invitation_mail_waits_for_its_project_to_be_restored(
    db: AsyncSession, world: World, smtp: Outbox, legacy_job: bool
) -> None:
    invitation = await invite(world, projects=[{"project_id": world.general}])
    query = text(
        "SELECT args, scheduled_at FROM procrastinate_jobs WHERE task_name = 'mail.send' "
        "ORDER BY id DESC LIMIT 1"
    )
    args, _ = (await db.execute(query)).one()
    path = f"/trash/project/{world.general}"
    assert (await world.owner.client.post(path, json={"name": "General"})).is_success
    await send_mail.func(**({"envelope": args["envelope"]} if legacy_job else args))
    assert smtp.messages == []
    deferred_args, scheduled_at = (await db.execute(query)).one()
    assert deferred_args == args
    assert scheduled_at > datetime.now(UTC)

    assert (await world.owner.client.post(f"{path}/restore")).is_success
    restored_args, scheduled_at = (await db.execute(query)).one()
    assert restored_args == args
    assert scheduled_at <= datetime.now(UTC)
    await send_mail.func(**restored_args)
    assert len(smtp.messages) == 1
    assert invitation["link"] in smtp.text()


async def test_an_invitation_follows_the_invited_person_then_the_inviter(
    api: Api, db: AsyncSession, world: World, smtp: Outbox
) -> None:
    await world.owner.client.patch("/auth/me", json={"language": "it"})
    await world.owner.client.patch(f"/workspaces/{world.acme}", json={"icon": "🚀"})
    created = await invite(world)
    # Someone with an account who chose a language gets it, whatever the inviter chose.
    english = await api.join(world.owner, world.other, "eng@corp-mail.org")
    await english.client.patch("/auth/me", json={"language": "en"})
    await invite(world, english.email.upper(), role="viewer")
    italian = await api.join(world.owner, world.other, "ita@corp-mail.org")
    await italian.client.patch("/auth/me", json={"language": "it"})
    await invite(world, italian.email, role="viewer")
    # An account that follows the browser has no language: the inviter's.
    plain = await api.join(world.owner, world.other, "plain@corp-mail.org")
    await invite(world, plain.email, role="viewer")
    jobs = [job for job in await invitation_jobs(db) if "Acme" in job["subject"]]
    first, second, third, fourth = jobs
    assert first["subject"] == "Olivia ti ha invitato in 🚀 Acme"
    assert ">Entra in Acme</h1>" in first["html"]
    assert "ti ha invitato a lavorare insieme" in first["text"]
    assert "Entrerai come editor" in first["text"]
    assert "Accetta l&#x27;invito</a>" in first["html"]
    expires = datetime.fromisoformat(created["expires_at"])
    assert f"Il link vale fino al {mail.format_date(expires, 'it')}." in first["text"]
    assert "Non ti aspettavi questa email?" in first["text"]
    assert 'lang="it"' in first["html"]
    assert second["subject"] == "Olivia invited you to 🚀 Acme"
    assert "Entrerai come lettore" in third["text"]
    assert fourth["subject"] == "Olivia ti ha invitato in 🚀 Acme"


async def test_a_guest_invitation_says_what_a_guest_sees_and_escapes_names(
    db: AsyncSession, world: World, smtp: Outbox
) -> None:
    renamed = await world.owner.client.patch(
        "/auth/me", json={"name": "<b>Olivia</b> & Co", "language": "it"}
    )
    assert renamed.status_code == 200
    await world.owner.client.patch(
        f"/workspaces/{world.acme}", json={"name": "Acme <i>&</i>", "icon": "🚀"}
    )
    await world.owner.client.patch(f"/workspaces/{world.acme}/settings", json={"guests": "admins"})
    channel = await create_channel(world.editor, world.general, "project-x")
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": ["gina@corp-mail.org"], "conversation_ids": [channel["id"]]},
    )
    assert response.status_code == 201, response.text
    [job] = await invitation_jobs(db)
    assert (
        job["subject"] == "<b>Olivia</b> ti ha invitato ad alcune conversazioni di 🚀 Acme <i>&</i>"
    )
    assert "Entrerai come ospite" in job["text"]
    assert "Vedrai solo le conversazioni a cui vieni aggiunto" in job["text"]
    assert "ti ha invitato ad alcune conversazioni" in job["text"]
    for raw in ("<b>Olivia</b>", "<i>&</i>"):
        assert raw not in job["html"]
    assert "&lt;b&gt;Olivia&lt;/b&gt; &amp; Co" in job["html"]
    assert "Acme &lt;i&gt;&amp;&lt;/i&gt;" in job["html"]
    # The sender name is sanitized when the message is built, the address stays.
    message = mail._message(mail.Email(**job))
    assert message["From"] == f"b Olivia /b & Co via Syna <{parseaddr(mail.sender())[1]}>"


@pytest.mark.parametrize("active_grant", [True, False])
async def test_guest_invitation_mail_needs_one_active_grant(
    api: Api, db: AsyncSession, world: World, smtp: Outbox, active_grant: bool
) -> None:
    owner = world.owner
    await owner.client.patch(f"/workspaces/{world.acme}/settings", json={"guests": "admins"})
    project = await api.create_project(owner, world.acme, "Planning")
    hidden = await create_channel(owner, project["id"], "plans")
    channels = [hidden["id"]]
    if active_grant:
        active = await create_channel(owner, world.general, "welcome")
        channels.append(active["id"])
    response = await owner.client.post(
        f"/workspaces/{world.acme}/guests",
        json={"emails": ["gina@corp-mail.org"], "conversation_ids": channels},
    )
    assert response.status_code == 201, response.text
    [invite] = response.json()["invites"]
    args = await db.scalar(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = 'mail.send'")
    )
    endpoint = f"/trash/project/{project['id']}"
    assert (await owner.client.post(endpoint, json={"name": project["name"]})).is_success
    await send_mail.func(**args)
    assert len(smtp.messages) == int(active_grant)

    if not active_grant:
        assert (await owner.client.post(f"{endpoint}/restore")).is_success
        await send_mail.func(**args)
        assert len(smtp.messages) == 1
    assert invite["link"] in smtp.text()


async def test_without_smtp_an_invitation_keeps_its_copyable_link(
    db: AsyncSession, world: World
) -> None:
    response = await world.owner.client.post(
        f"/workspaces/{world.acme}/invites",
        json={"email": "new@corp-mail.org", "role": "viewer", "clearance_rank": 0},
    )
    assert (response.json()["emailed"], "/invite/" in response.json()["link"]) == (False, True)
    assert await invitation_jobs(db) == []


# --- Notification e-mails -----------------------------------------------------------------


@pytest.mark.parametrize(
    "change", ["current", "renewed", "expired_again", "new_owner", "owner_returns"]
)
async def test_page_expiry_email_requires_the_current_verification_and_owner(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox, change: str
) -> None:
    page = await create(world.owner, world.general, "Shared policy", level_rank=0)
    path = f"/pages/{page['id']}"
    client = world.owner.client
    assert (await client.put(f"{path}/owner", json={"owner_id": str(rita.id)})).is_success
    assert (await client.post(f"{path}/verification")).is_success
    await expire(db, page["id"])
    assert await verification.notify_expired(db) == 1
    await db.commit()
    assert (
        await db.scalar(
            text("SELECT count(*) FROM procrastinate_jobs WHERE task_name = :task"),
            {"task": notification_email.EMAIL_TASK},
        )
        == 1
    )

    if change == "renewed":
        assert (await client.post(f"{path}/verification")).is_success
    elif change == "owner_returns":
        for owner in (world.editor, rita):
            assert (await client.put(f"{path}/owner", json={"owner_id": str(owner.id)})).is_success
        assert await verification.notify_expired(db) == 1
        await db.commit()
        # Delivery must reject the old assignment even if its notice is still unread.
        await db.execute(
            update(Notification)
            .where(Notification.source_id == uuid.UUID(page["id"]))
            .values(read_at=None)
        )
        await db.commit()
    elif change != "current":
        # Keep the queued notice unread to exercise the delivery check on older rows.
        values = (
            {"verified_at": Page.verified_at + timedelta(seconds=1)}
            if change == "expired_again"
            else {"owner_id": world.editor.id}
        )
        await db.execute(update(Page).where(Page.id == uuid.UUID(page["id"])).values(**values))
        await db.commit()

    sent = await send_due(db, rita, page["id"], source_type="page")
    if change in ("current", "owner_returns"):
        assert sent == 1
        [message] = smtp.messages
        assert message["Subject"] == "Page verification expired in Shared policy"
    else:
        assert sent == 0
        assert smtp.messages == []


async def test_pending_verification_email_is_requeued_after_project_restore(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    page = await create(world.owner, world.general, "Shared policy", level_rank=0)
    client = world.owner.client
    path = f"/pages/{page['id']}"
    assert (await client.put(f"{path}/owner", json={"owner_id": str(rita.id)})).is_success
    assert (await client.post(f"{path}/verification")).is_success
    await expire(db, page["id"])
    assert await verification.notify_expired(db) == 1
    await db.commit()

    endpoint = f"/trash/project/{world.general}"
    assert (await client.post(endpoint, json={"name": "General"})).is_success
    assert await send_due(db, rita, page["id"], source_type="page") == 0
    notice = await db.get_one(
        Notification,
        await db.scalar(
            select(Notification.id).where(Notification.kind == "page_verification_expired")
        ),
    )
    assert notice.emailed_at is None
    assert smtp.messages == []
    assert await notification_email.sweep(db) == 0
    # Remove the consumed job so only a new enqueue can deliver the notice.
    job = text("SELECT id FROM procrastinate_jobs WHERE task_name = :task")
    task = {"task": notification_email.EMAIL_TASK}
    assert await db.scalar(job, task) is not None
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = :task"), task)
    await db.commit()

    assert (await client.post(f"{endpoint}/restore")).is_success
    assert await db.scalar(job, task) is not None
    assert await send_due(db, rita, page["id"], source_type="page") == 1
    assert await send_due(db, rita, page["id"], source_type="page") == 0
    [message] = smtp.messages
    assert message["Subject"] == "Page verification expired in Shared policy"


@pytest.mark.parametrize("source_type", ["page", "conversation"])
async def test_mention_mail_waits_for_project_restore(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox, source_type: str
) -> None:
    if source_type == "page":
        page = await create(world.owner, world.general, "Shared policy", level_rank=0)
        source_id = page["id"]
        await open_thread(world.owner, source_id, [comment_mention(rita)])
    else:
        channel = await create_channel(world.editor, world.general, "launch")
        source_id = channel["id"]
        await join(rita, channel)
        await post(world.editor, channel, f"{mention(rita)} launch news")

    endpoint = f"/trash/project/{world.general}"
    client = world.owner.client
    assert (await client.post(endpoint, json={"name": "General"})).is_success
    assert await send_due(db, rita, source_id, source_type=source_type) == 0
    notice = await db.scalar(select(Notification).where(Notification.user_id == rita.id))
    assert notice is not None
    assert notice.emailed_at is None
    assert not smtp.messages
    assert await notification_email.sweep(db) == 0

    task = {"task": notification_email.EMAIL_TASK}
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = :task"), task)
    await db.commit()
    assert (await client.post(f"{endpoint}/restore")).is_success
    assert await db.scalar(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = :task"), task
    ) == {"user_id": str(rita.id), "source_type": source_type, "source_id": source_id}
    assert await send_due(db, rita, source_id, source_type=source_type) == 1
    assert len(smtp.messages) == 1


async def test_fact_mention_mail_waits_for_its_recorded_input_project_to_be_restored(
    api: Api, db: AsyncSession, world: World, rita: Actor, smtp: Outbox, monkeypatch
) -> None:
    install_model(monkeypatch)
    await only_defaults(world.acme)
    owner = world.owner
    source = await api.create_project(owner, world.acme, "Vendors")
    await note(db, owner, source["id"], "Contract", "vendor risk: exclusive supplier")
    page = await create(owner, world.general, "Risk register")
    await add_block(owner, page)
    await run_automations()
    mirror = await page_mirror(db, uuid.UUID(page["id"]))
    assert mirror is not None
    assert "Everything is on track." in mirror.body
    fact = await create_fact(
        db,
        owner.principal,
        title="Risk finding",
        body="Approved conclusion",
        evidence_ids=[mirror.id],
    )
    await db.commit()
    fact_id = str(fact.id)
    await open_thread(owner, fact_id, [comment_mention(rita)], target_type="memory_item")

    endpoint = f"/trash/project/{source['id']}"
    assert (await owner.client.post(endpoint, json={"name": source["name"]})).is_success
    assert (await rita.client.get(f"/memory/items/{fact_id}")).status_code == 404
    assert await send_due(db, rita, fact_id, source_type="memory_item") == 0
    notice = await db.scalar(select(Notification).where(Notification.user_id == rita.id))
    assert notice is not None
    assert notice.emailed_at is None
    assert not smtp.messages
    assert await notification_email.sweep(db) == 0

    task = {"task": notification_email.EMAIL_TASK}
    await db.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = :task"), task)
    await db.commit()
    assert (await owner.client.post(f"{endpoint}/restore")).is_success
    assert await db.scalar(
        text("SELECT args FROM procrastinate_jobs WHERE task_name = :task"), task
    ) == {"user_id": str(rita.id), "source_type": "memory_item", "source_id": fact_id}
    assert await send_due(db, rita, fact_id, source_type="memory_item") == 1
    assert await send_due(db, rita, fact_id, source_type="memory_item") == 0
    [message] = smtp.messages
    assert message["Subject"] == "Olivia mentioned you in a comment in Risk finding"


async def test_an_unread_mention_is_e_mailed_once_without_its_text(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    await post(world.editor, channel, f"{mention(rita)} the secret launch date is May 4")
    jobs = await db.scalar(
        text("SELECT count(*) FROM procrastinate_jobs WHERE task_name = :t"),
        {"t": notification_email.EMAIL_TASK},
    )
    assert jobs == 1
    # Not before the delay.
    assert (
        await notification_email._send(db, rita.id, "conversation", uuid.UUID(channel["id"])) == 0
    )
    await db.commit()
    assert smtp.messages == []
    assert await send_due(db, rita, channel["id"]) == 1
    [message] = smtp.messages
    assert message["Subject"] == "Editor mentioned you in #launch"
    assert "May 4" not in smtp.text() + smtp.html() + message["Subject"]
    assert f"/c/{channel['id']}?message=" in smtp.text()
    assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    # Never twice.
    assert await send_due(db, rita, channel["id"]) == 0
    assert len(smtp.messages) == 1


async def test_text_follows_the_person_within_the_ceiling_of_the_workspace(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    await rita.client.patch("/notifications/settings", json={"message_text": "full"})
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    await post(world.editor, channel, f"{mention(rita)} first: May 4")
    await send_due(db, rita, channel["id"])
    assert "May 4" in smtp.text()
    settings = f"/workspaces/{world.acme}/settings"
    await world.owner.client.patch(settings, json={"notification_text_limit": "summary"})
    await post(world.editor, channel, f"{mention(rita)} second: June 1")
    await send_due(db, rita, channel["id"])
    assert "June 1" not in smtp.text() + smtp.html()


async def test_several_notifications_of_one_place_make_one_e_mail(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    for number in range(3):
        await post(world.editor, channel, f"{mention(rita)} {number}")
    assert await send_due(db, rita, channel["id"]) == 3
    [message] = smtp.messages
    assert message["Subject"] == "Editor mentioned you in #launch, and 2 more updates"
    assert "3 updates are waiting for you" in smtp.html()
    assert smtp.html().count('class="em-av"') == 3
    assert smtp.text().count("* Editor mentioned you") == 3
    assert "We only write when something stays unread for 10 minutes." in smtp.text()


async def test_notification_e_mails_come_in_the_language_of_the_person(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    await rita.client.patch("/auth/me", json={"language": "it"})
    await rita.client.patch("/notifications/settings", json={"message_text": "full"})
    await world.owner.client.patch(f"/workspaces/{world.acme}", json={"icon": "🚀"})
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    await post(world.editor, channel, f"{mention(rita)} possiamo chiudere venerdì?")
    await post(world.editor, channel, f"{mention(rita)} due")
    await send_due(db, rita, channel["id"])
    [message] = smtp.messages
    assert message["Subject"] == "Editor ti ha menzionato in #launch, e un'altra novità"
    body, markup = smtp.text(), smtp.html()
    assert "Ti aspettano 2 novità" in body
    assert ">🚀</div>" in markup
    assert "🚀 Acme" in body
    assert "In #launch, dalle " in body
    assert ">Apri #launch</a>" in markup
    assert "Rispondi" in markup
    assert "possiamo chiudere venerdì?" in markup
    assert "Ti scriviamo solo quando qualcosa resta non letto per 10 minuti." in body
    assert "Tutte le notifiche" in body
    assert "Preferenze" in body
    assert "Disattiva le email" in body
    assert 'lang="it"' in markup
    assert "@media (prefers-color-scheme: dark)" in markup
    # The delay is the one the person chose.
    await rita.client.patch("/notifications/settings", json={"email_delay_minutes": 1})
    await post(world.editor, channel, f"{mention(rita)} tre")
    await send_due(db, rita, channel["id"])
    assert "per 1 minuto." in smtp.text()
    assert smtp.messages[-1]["Subject"] == "Editor ti ha menzionato in #launch"


async def test_a_thread_reply_links_to_the_thread_and_a_mention_to_a_reply(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    root = await post(rita, channel, "release notes?")
    await post(world.editor, channel, "here they are", thread_root_id=root["id"])
    await post(world.editor, channel, f"{mention(rita)} thanks")
    await send_due(db, rita, channel["id"])
    markup = smtp.html()
    assert "Open the thread" in markup
    assert f"/c/{channel['id']}/t/{root['id']}" in markup
    assert "Reply" in markup
    assert smtp.text().count("Open the thread: ") == 1


async def test_names_and_excerpts_are_escaped_and_only_shown_when_the_detail_is_full(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    await world.editor.client.patch("/auth/me", json={"name": '<b>Ed</b> "&" Co'})
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    secret = '<img src="https://tracker.test/x.png"> May 4'
    await post(world.editor, channel, f"{mention(rita)} {secret}")
    await send_due(db, rita, channel["id"])
    summary = smtp.html()
    assert "May 4" not in summary + smtp.text() + smtp.messages[-1]["Subject"]
    assert 'class="em-quote ' not in summary
    assert "The text is not in this e-mail" in smtp.text()
    assert "<b>Ed</b>" not in summary
    assert "&lt;b&gt;Ed&lt;/b&gt; &quot;&amp;&quot; Co" in summary
    await rita.client.patch("/notifications/settings", json={"message_text": "full"})
    await post(world.editor, channel, f"{mention(rita)} {secret}")
    await send_due(db, rita, channel["id"])
    full = smtp.html()
    assert '<img src="https://tracker.test' not in full
    assert "&lt;img src=&quot;https://tracker.test/x.png&quot;&gt; May 4" in full
    assert 'class="em-quote ' in full
    assert "The text is not in this e-mail" not in smtp.text()
    assert "> " in smtp.text()
    assert smtp.html().count("<img ") == 1


async def test_the_unsubscribe_link_and_headers_are_in_every_notification_e_mail(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    for language in ("en", "it"):
        await rita.client.patch("/auth/me", json={"language": language})
        channel = await create_channel(world.editor, world.general, f"launch-{language}")
        await join(rita, channel)
        await post(world.editor, channel, f"{mention(rita)} hi")
        await send_due(db, rita, channel["id"])
        message = smtp.messages[-1]
        token = notification_email.unsubscribe_token(rita.id)
        base = get_settings().public_base_url.rstrip("/")
        assert message["List-Unsubscribe"] == (
            f"<{base}/api/v1/notifications/email/unsubscribe?token={token}>"
        )
        assert message["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
        assert f"{base}/email/unsubscribe?token={token}" in smtp.text()
        assert f"{base}/email/unsubscribe?token={token}" in smtp.html()
        assert smtp.text().rstrip().endswith(f"Syna · {urlsplit(base).hostname}")


def test_every_phrase_exists_in_both_languages() -> None:
    assert set(notification_email.PHRASES["en"]) == set(notification_email.PHRASES["it"])
    assert set(notification_email._TEXT["en"]) == set(notification_email._TEXT["it"])
    assert set(notification_email.PHRASES) == set(mail.LANGUAGES)


async def test_nothing_is_sent_after_the_person_lost_access(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    channel = await create_channel(world.editor, world.general, "Acquisition-Zeta", is_private=True)
    assert (await add_member(world.editor, channel, rita)).status_code == 200
    await post(world.editor, channel, f"{mention(rita)} the target is Zeta")
    removed = await world.editor.client.delete(f"/conversations/{channel['id']}/members/{rita.id}")
    assert removed.status_code == 204
    assert await send_due(db, rita, channel["id"]) == 0
    assert smtp.messages == []
    # Nothing is left waiting either.
    pending = await db.scalar(
        select(Notification.id).where(
            Notification.user_id == rita.id, Notification.emailed_at.is_(None)
        )
    )
    assert pending is None


async def test_people_active_in_the_app_or_in_quiet_hours_get_no_e_mail(
    db: AsyncSession, world: World, rita: Actor, smtp: Outbox
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    await rita.client.patch(
        "/notifications/settings",
        json={"paused_until": (datetime.now(UTC) + timedelta(hours=2)).isoformat()},
    )
    await post(world.editor, channel, f"{mention(rita)} hold on")
    assert await send_due(db, rita, channel["id"]) == 0
    await rita.client.patch("/notifications/settings", json={"paused_until": None})
    db.add(RealtimeConnection(id=uuid.uuid4(), hub_id=uuid.uuid4(), user_id=rita.id, active=True))
    await db.commit()
    assert await send_due(db, rita, channel["id"]) == 0
    assert smtp.messages == []


async def test_e_mails_off_or_smtp_off_record_nothing_to_do(
    db: AsyncSession, world: World, rita: Actor
) -> None:
    channel = await create_channel(world.editor, world.general, "launch")
    await join(rita, channel)
    await post(world.editor, channel, f"{mention(rita)} hi")
    emailed = await db.scalar(
        select(Notification.emailed_at).where(Notification.user_id == rita.id)
    )
    assert emailed is not None


# --- Unsubscribing and testing -----------------------------------------------------------------


async def test_the_unsubscribe_link_works_for_its_person_only(
    anonymous, world: World, rita: Actor
) -> None:
    token = notification_email.unsubscribe_token(rita.id)
    signature = token.split(".")[1]
    forged = notification_email.unsubscribe_token(world.editor.id).split(".")[0] + "." + signature
    url = "/notifications/email/unsubscribe"
    assert (await anonymous.post(url, params={"token": forged})).status_code == 404
    assert (await anonymous.post(url, params={"token": "garbage"})).status_code == 404
    assert (await world.editor.client.get("/notifications/settings")).json()["email_enabled"]
    done = await anonymous.post(url, params={"token": token})
    assert done.status_code == 204
    assert not (await rita.client.get("/notifications/settings")).json()["email_enabled"]


async def test_admins_send_a_test_e_mail(api: Api, world: World, smtp: Outbox) -> None:
    url = "/notifications/email/test"
    assert (await world.admin.client.post(url, json={"to": "ops@corp-mail.org"})).status_code == 403
    sent = await world.owner.client.post(url, json={"to": "ops@corp-mail.org"})
    assert sent.status_code == 200, sent.text
    assert smtp.messages[0]["To"] == "ops@corp-mail.org"
    [event] = await api.audit(world.owner, action="email.test")
    assert event["metadata"] == {"to": "ops@corp-mail.org"}


async def test_the_test_e_mail_says_when_smtp_is_off(world: World) -> None:
    response = await world.owner.client.post(
        "/notifications/email/test", json={"to": "ops@corp-mail.org"}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "email.not_configured"


async def test_the_mail_test_command(smtp: Outbox) -> None:
    message = await cli.mail_test("ops@corp-mail.org")
    assert "ops@corp-mail.org" in message
    assert len(smtp.messages) == 1
    with pytest.raises(cli.CommandError):
        await cli.mail_test("ops@example.com")


async def test_e_mails_take_the_colours_of_the_instance_palette(world: World, smtp: Outbox) -> None:
    email = mail.compose(
        "ops@corp-mail.org",
        "Hello",
        title="Hello",
        workspace=mail.Place("Acme", "🚀"),
        sender=(mail.Person("Marco"), "wrote"),
        items=[mail.Item(mail.Person("Rita"), "replied", quote="Hi", link=("Open", "/x"))],
        action=("Open", "https://syna.corp-mail.org/x"),
    )
    assert await mail.send(email)
    pine = smtp.html()
    assert pine == email.html
    assert "#0D5C4B" in pine
    colour = mail._identity("Rita")

    for palette in COLOURS:
        changed = await world.owner.client.patch("/instance/settings", json={"palette": palette})
        assert changed.status_code == 200
        assert await mail.send(email)
        painted = smtp.html()
        assert COLOURS[palette]["#0D5C4B"] in painted
        assert "#0D5C4B" not in painted
        assert "#1B7F65" not in painted
        # The colours of the initials are not part of the palette.
        assert colour in painted

    await world.owner.client.patch("/instance/settings", json={"palette": "pine"})
    assert await mail.send(email)
    assert smtp.html() == pine


async def test_a_colour_written_in_a_message_is_not_taken_for_one_of_the_template(
    world: World, smtp: Outbox
) -> None:
    palette = next(name for name in COLOURS if name != "pine")
    changed = await world.owner.client.patch("/instance/settings", json={"palette": palette})
    assert changed.status_code == 200
    email = mail.compose(
        "ops@corp-mail.org",
        "Hello",
        title="Use #0D5C4B for the logo",
        paragraphs=["The button is #1b7f65 and the text #17221E"],
        sender=(mail.Person("Marco"), "wrote"),
        items=[mail.Item(mail.Person("Rita"), "replied", quote='Try style="color:#0D5C4B"')],
        action=("Open", "https://syna.corp-mail.org/x#1B7F65"),
    )

    assert await mail.send(email)

    painted = smtp.html()
    assert "Use #0D5C4B for the logo" in painted
    assert "The button is #1b7f65 and the text #17221E" in painted
    assert "Try style=&quot;color:#0D5C4B&quot;" in painted
    assert "https://syna.corp-mail.org/x#1B7F65" in painted
    # The colours of the template itself are those of the palette.
    assert f"background:{COLOURS[palette]['#0D5C4B']};" in painted


async def test_e_mails_take_the_typefaces_of_the_instance(world: World, smtp: Outbox) -> None:
    written = "font-family:Figtree, 'Bricolage Grotesque'"
    email = mail.compose("ops@corp-mail.org", "Hello", title="Hello", paragraphs=[written])
    seen = {}
    for pair in ("syna", "inter", "editorial", "system"):
        changed = await world.owner.client.patch("/instance/settings", json={"font_pair": pair})
        assert changed.status_code == 200
        assert await mail.send(email)
        seen[pair] = smtp.html()
        assert "font-family:Figtree, &#x27;Bricolage Grotesque&#x27;" in seen[pair]
    assert seen["syna"] == email.html
    # An e-mail queued by an older version asks for other weights of the same fonts.
    older = email.html.replace("wght@400;500;600;700", "wght@400;500")
    assert "googleapis" not in mail.typeset(older, "system")
    assert "font-family:Inter," in seen["inter"]
    assert "family=Inter:" in seen["inter"]
    assert "font-family:Fraunces,Georgia,serif," in seen["editorial"]
    assert "font-family:Figtree,-apple-system" in seen["editorial"]
    assert "fonts.googleapis.com" not in seen["system"]
    assert "font-family:-apple-system" in seen["system"]
    for pair in ("inter", "editorial", "system"):
        assert "font-family:'Bricolage" not in seen[pair]


async def test_the_owners_hear_who_trashed_the_workspace_and_until_when(
    db: AsyncSession, world: World, smtp: Outbox
) -> None:
    workspace = await db.get_one(Workspace, uuid.UUID(world.acme))
    workspace.trashed_at = datetime(2026, 12, 26, 10, tzinfo=UTC)
    sent: list[mail.Email] = []

    async def keep(_session: AsyncSession, email: mail.Email) -> bool:
        sent.append(email)
        return True

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mail, "enqueue", keep)
        await trash._notice(
            db, workspace, restored=False, except_user=uuid.UUID(str(world.editor.id))
        )
        await trash._notice(db, workspace, restored=True)
    trashed, restored = sent[0], sent[-1]
    assert trashed.subject == "Acme is in the trash"
    assert "Editor moved the workspace to the trash" in trashed.text
    assert "You can restore it until January 24" in trashed.text
    assert "/settings/trash" in trashed.text
    assert restored.subject == "Acme is back"
    assert f"/w/{workspace.slug}" in restored.text


def test_no_kind_of_line_break_in_a_name_stops_an_e_mail() -> None:
    for end in ("\n", "\r\n", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029"):
        name = f"Acme{end}Bcc: z@y.org"
        message = mail._message(mail.compose("a@corp-mail.org", name, title="t", from_name=name))
        assert message["Subject"] == "Acme Bcc: z@y.org"
        assert message["Bcc"] is None
        assert len(message["From"].splitlines()) == 1
