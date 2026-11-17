"""The local demo: accounts for every persona around the sample company.

``syna demo seed`` creates, and finds again on the next run:

* the instance admin, when the instance has no account yet (no setup token needed);
* one account per persona, with an address at ``demo.example`` (a reserved
  domain that never receives mail): the owner of the sample company, a
  writer, a reader, a writer of one project only and a solo user;
* the sample company with them as members, and a few notes and pages in the
  personal workspace of the solo user;
* a read-only token capped at the Internal level, for trying agents.

What it created is recorded in the instance setting ``demo_seed``, so that
``syna demo remove`` deactivates those accounts and removes that workspace and
nothing else. Passwords are generated once and shown once; running the seed
again leaves them alone unless asked to reset them.
"""

import secrets
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from syna import events
from syna.auth import service as auth
from syna.auth.models import PersonalAccessToken, User
from syna.auth.providers import Identity, local_provider, provision_user
from syna.config import DEV_SECRET_KEY, get_settings
from syna.errors import ApiError
from syna.instance import settings as instance_settings
from syna.instance import setup, users
from syna.permissions import Principal
from syna.sample import content, service
from syna.sample.models import SampleOrigin
from syna.workspaces.models import Workspace

RECORD_KEY = "demo_seed"
EMAIL_DOMAIN = "demo.example"
TOKEN_NAME = "Agent (demo)"
# The ordinary level: what the agent token may read at most.
TOKEN_MAX_LEVEL = 10

OPERATOR = "operator"
SOLO = "solo"
# Persona, its role, and what to try with it.
PERSONAS = (
    (
        "admin",
        "Owner of the sample company",
        "Everything, Confidential pay data included: People and Sources screens, the review "
        "queue, access overview, removing the sample.",
    ),
    (
        "writer",
        "Editor, clearance Restricted",
        "Write pages with citations; open the Restricted contract summary and incident "
        "review; read the private conversation with the support lead.",
    ),
    (
        "reader",
        "Viewer, clearance Internal",
        "Search and read; Restricted and Confidential items stay out of reach, the private "
        "People project is not even listed.",
    ),
    (
        "support",
        "Viewer, editor in Customer support only",
        "Edit the support handbook while everything else is read-only; review the facts "
        "waiting in the support queue.",
    ),
    (
        SOLO,
        "Personal workspace only",
        "A personal second brain: notes and pages nobody else sees.",
    ),
)
OPERATOR_ROLE = (
    "Instance admin, no workspace access",
    "Instance settings, users and the status page; it cannot read the company's content.",
)

# Short words for passwords that are easy to type: four words and two digits.
_WORDS = (
    "amber",
    "anchor",
    "apple",
    "arrow",
    "aspen",
    "badge",
    "basil",
    "beach",
    "birch",
    "blaze",
    "brook",
    "cabin",
    "candle",
    "canyon",
    "cedar",
    "chalk",
    "cliff",
    "clover",
    "cobalt",
    "comet",
    "coral",
    "crane",
    "delta",
    "dune",
    "ember",
    "fable",
    "fern",
    "field",
    "flint",
    "forest",
    "garnet",
    "glacier",
    "harbor",
    "hazel",
    "heron",
    "island",
    "ivory",
    "juniper",
    "kettle",
    "lagoon",
    "lantern",
    "lemon",
    "linen",
    "maple",
    "marble",
    "meadow",
    "mint",
    "moss",
    "nectar",
    "oak",
    "olive",
    "orbit",
    "otter",
    "pebble",
    "pepper",
    "pine",
    "plum",
    "prairie",
    "quartz",
    "raven",
    "reef",
    "ridge",
    "river",
    "saffron",
    "sage",
    "shore",
    "slate",
    "spruce",
    "stone",
    "summit",
    "thistle",
    "thunder",
    "timber",
    "tulip",
    "valley",
    "velvet",
    "willow",
    "walnut",
)


class DemoError(Exception):
    """Something the operator must fix before the demo can be seeded."""


@dataclass
class DemoAccount:
    persona: str
    name: str
    email: str
    role: str
    try_this: str
    # Only when it was just set: passwords are never stored in clear.
    password: str | None = None


@dataclass
class DemoResult:
    accounts: list[DemoAccount] = field(default_factory=list)
    workspace_id: uuid.UUID | None = None
    workspace_name: str | None = None
    token: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "note": "Demo accounts for trying Syna locally. Do not use them for real work.",
            "workspace_id": str(self.workspace_id) if self.workspace_id else None,
            "workspace_name": self.workspace_name,
            "accounts": [asdict(account) for account in self.accounts],
            "agent_token": {
                "token": self.token,
                "name": TOKEN_NAME,
                "read_only": True,
                "max_level_rank": TOKEN_MAX_LEVEL,
            },
        }


def is_production() -> bool:
    """Whether this instance is configured like a production one.

    Every production container must have its own ``SYNA_SECRET_KEY`` (the image
    refuses the development key), and an https address means real users.
    """
    settings = get_settings()
    return settings.secure_cookies or settings.secret_key.get_secret_value() != DEV_SECRET_KEY


def generate_password() -> str:
    words = [secrets.choice(_WORDS) for _ in range(4)]
    return f"{'-'.join(words)}-{secrets.randbelow(90) + 10}"


def email_of(persona: str) -> str:
    return f"{persona}@{EMAIL_DOMAIN}"


async def _record(session: AsyncSession) -> dict[str, Any]:
    record = await instance_settings.get_value(session, RECORD_KEY) or {}
    record.setdefault("users", {})
    return record


async def _account(
    session: AsyncSession,
    record: dict[str, Any],
    persona: str,
    name: str,
    *,
    password: str | None,
    reset: bool,
    instance_admin: bool = False,
) -> tuple[User, str | None]:
    """The account of a persona, created when missing. Returns it with the password just set."""
    email = email_of(persona)
    user = await auth.get_user_by_email(session, email)
    if user is None:
        chosen = password or generate_password()
        user = await provision_user(
            session,
            Identity(provider=local_provider.key, subject=email, email=email, name=name),
            {"password": chosen, "instance_admin": instance_admin},
        )
        record["users"][persona] = str(user.id)
        return user, chosen
    if record["users"].get(persona) != str(user.id):
        raise DemoError(
            f"An account with the email {email} exists and was not created by the demo: "
            "remove it, or use another instance."
        )
    if not user.is_active:
        await users.update_user(session, user.id, is_active=True, is_instance_admin=None)
    if reset:
        chosen = password or generate_password()
        await auth.set_password(session, user, chosen)
        return user, chosen
    return user, None


async def _workspace(session: AsyncSession, record: dict[str, Any]) -> Workspace | None:
    workspace_id = record.get("workspace_id")
    if workspace_id is None:
        return None
    workspace = await session.get(Workspace, uuid.UUID(workspace_id))
    return workspace if workspace is not None and workspace.is_sample else None


async def _token(
    session: AsyncSession,
    record: dict[str, Any],
    owner: User,
    workspace_id: uuid.UUID,
    *,
    reset: bool,
) -> str | None:
    """The agent token: created when missing, replaced when passwords are reset."""
    token_id = record.get("token_id")
    existing = (
        await session.scalar(
            select(PersonalAccessToken).where(
                PersonalAccessToken.id == uuid.UUID(token_id),
                PersonalAccessToken.user_id == owner.id,
                PersonalAccessToken.workspace_id == workspace_id,
            )
        )
        if token_id
        else None
    )
    if existing is not None and not reset:
        return None
    if existing is not None:
        await auth.delete_access_token(session, owner.id, existing.id)
    pat, token = await auth.create_access_token(
        session,
        Principal(user_id=owner.id),
        name=TOKEN_NAME,
        workspace_id=workspace_id,
        read_only=True,
        expires_at=None,
        project_ids=None,
        max_level_rank=TOKEN_MAX_LEVEL,
    )
    record["token_id"] = str(pat.id)
    return token


async def seed(
    session: AsyncSession,
    *,
    language: str = "en",
    password: str | None = None,
    reset_passwords: bool = False,
) -> DemoResult:
    """Create what is missing of the demo; commits as it goes."""
    people = content.load(language)["workspace"]["people"]
    record = await _record(session)
    result = DemoResult()
    accounts: dict[str, User] = {}

    first = await setup.setup_required(session)
    if first or OPERATOR in record["users"]:
        user, chosen = await _account(
            session,
            record,
            OPERATOR,
            people[OPERATOR]["name"],
            password=password,
            reset=reset_passwords,
            instance_admin=True,
        )
        if first:
            await setup.complete_setup(session)
            await events.emit(
                session,
                "instance.setup",
                actor_user_id=user.id,
                target_type="user",
                target_id=user.id,
                metadata={"via": "demo"},
            )
        role, try_this = OPERATOR_ROLE
        result.accounts.append(DemoAccount(OPERATOR, user.name, user.email, role, try_this, chosen))
    for persona, role, try_this in PERSONAS:
        user, chosen = await _account(
            session,
            record,
            persona,
            people[persona]["name"],
            password=password,
            reset=reset_passwords,
        )
        accounts[persona] = user
        result.accounts.append(DemoAccount(persona, user.name, user.email, role, try_this, chosen))
    await instance_settings.set_value(session, RECORD_KEY, record)
    await session.commit()

    workspace = await _workspace(session, record)
    if workspace is None:
        admin = accounts["admin"]
        previous = await service.find_sample(session, admin.id)
        if previous is not None:
            # The demo owner created a sample from the web app: that one is the demo's.
            workspace = await session.get_one(Workspace, previous.workspace_id)
        else:
            try:
                workspace = await service.create_sample_workspace(
                    session,
                    admin,
                    language=language,
                    members={
                        persona: user.id
                        for persona, user in accounts.items()
                        if persona not in ("admin", SOLO)
                    },
                    origin=SampleOrigin.DEMO,
                )
            except ApiError as error:
                raise DemoError(error.detail) from None
        record["workspace_id"] = str(workspace.id)
    result.workspace_id, result.workspace_name = workspace.id, workspace.name

    if not record.get("personal_seeded"):
        await service.add_personal_sample(session, accounts[SOLO], language=language)
        record["personal_seeded"] = True
    result.token = await _token(
        session, record, accounts["admin"], workspace.id, reset=reset_passwords
    )
    await instance_settings.set_value(session, RECORD_KEY, record)
    await session.commit()
    return result


async def remove(session: AsyncSession) -> list[str]:
    """Remove the demo workspace and deactivate the demo accounts. The caller commits."""
    record = await instance_settings.get_value(session, RECORD_KEY)
    if not record:
        return ["Nothing to remove: `syna demo seed` has not created anything here."]
    done = []
    workspace = await _workspace(session, record)
    if workspace is not None:
        name = workspace.name
        await service.remove_sample_workspace(session, workspace.id)
        done.append(f"Removed the sample workspace {name}.")
    record.pop("workspace_id", None)
    record.pop("token_id", None)
    for persona, user_id in record.get("users", {}).items():
        user = await session.get(User, uuid.UUID(user_id))
        if user is None or not user.is_active:
            continue
        try:
            async with session.begin_nested():
                await users.update_user(session, user.id, is_active=False, is_instance_admin=None)
        except ApiError as error:
            if error.code != "user.last_instance_admin":
                raise
            done.append(f"Kept {user.email} active: it is the only instance admin.")
            continue
        done.append(f"Deactivated {user.email} ({persona}).")
    await instance_settings.set_value(session, RECORD_KEY, record)
    return done
