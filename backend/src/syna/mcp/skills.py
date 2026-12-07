"""Skills on the MCP server: the Skills Extension, with a prompt and a tool for other clients.

What an agent receives of a skill (``syna.skills``) is its published version: the last
approved one, unless it is suspended, its skill is in the trash, or its stored content no
longer has the hash that was approved (``service.served_skills``). Who cannot read the skill
gets the same answer as for one that does not exist.

* The Skills Extension (``io.modelcontextprotocol/skills``, SEP-2640): ``skills/list`` and
  ``skills/get`` return the entry of a skill, its front matter and the SHA-256 digest and
  size of each file, and each file is a resource
  ``skill://<project id>/<agent name>/<path>`` read with ``resources/read``. The project is
  named by its id, which no rename changes. Skills are listed :data:`MAX_LISTED` a page,
  each page naming the next; ``skills/get`` and a read reach any one by its URI.
* A prompt per skill, its instructions as text, for clients without the extension.
* The ``get_skill`` tool, for clients with tools only: ``SKILL.md`` or another file.

Every way serves the same skills: the first :data:`MAX_SKILLS` the caller reads, by agent
name then project, the most a client takes from one server (:func:`_catalog`).

What they carry is not stored data but what an admin of the project who did not write it
approved, for that exact content: each says so, with who approved it and when
(:func:`approval`), and the result of ``get_skill`` is not labelled untrusted. Every other
result stays plain data. A request is checked like any call (``syna.mcp.authorization``):
what it read leaves only while the token is still allowed it.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import HTTPException
from mcp.shared.exceptions import MCPError
from mcp.types import (
    GetPromptResult,
    ListPromptsResult,
    Prompt,
    PromptMessage,
    ReadResourceResult,
    TextContent,
    TextResourceContents,
)
from pydantic import Field

from syna.auth.principal import Principal
from syna.db import SessionLocal
from syna.mcp import tools
from syna.mcp.tools import Arguments, Call, Outcome, ToolError, tool
from syna.skills import content
from syna.skills import service as skills
from syna.skills.service import Served

EXTENSION = "io.modelcontextprotocol/skills"
SCHEME = "skill://"
# The most skills a client takes from one server: no more are served, in any way.
MAX_SKILLS = 100
# The skills of a page of a listing.
MAX_LISTED = 100
# How long a listing, an entry or a file may be taken as current: never, so that a suspension
# or a loss of access reaches what a client holds at its next request.
TTL_MS = 0
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
NOT_AUTHENTICATED = -32001
# Where an entry and a read say who approved the skill.
APPROVAL_META = "syna/approval"

type Json = dict[str, Any]


class NotServed(Exception):
    """No skill, or no file of one, is served at what was asked for, as the caller reads."""


# --- Addresses --------------------------------------------------------------


def skill_root(served: Served) -> str:
    return f"{SCHEME}{served.found.skill.project_id}/{served.version.slug}"


def file_uri(served: Served, path: str) -> str:
    return f"{skill_root(served)}/{path}"


def parse_uri(uri: str) -> tuple[uuid.UUID, str, str] | None:
    """The project, agent name and path of a ``skill://`` URI, None for any other."""
    if not uri.startswith(SCHEME):
        return None
    project, _, rest = uri.removeprefix(SCHEME).partition("/")
    slug, _, path = rest.partition("/")
    try:
        project_id = uuid.UUID(project)
    except ValueError:
        return None
    if str(project_id) != project or not slug or not path:
        return None
    return project_id, slug, path


def prompt_name(served: Served) -> str:
    """The name of the prompt of a skill: its agent name and the id of its project, always,
    so that a name saved once names the same skill whatever else the caller reads later."""
    return f"{served.version.slug}.{served.found.skill.project_id}"


def _parse_name(name: str) -> tuple[uuid.UUID | None, str] | None:
    slug, dot, project = name.partition(".")
    if not dot:
        return None, slug
    try:
        project_id = uuid.UUID(project)
    except ValueError:
        return None
    return (project_id, slug) if str(project_id) == project else None


# --- What a skill says of its approval --------------------------------------


def approval(served: Served) -> Json:
    version = served.version
    assert version.decided_at is not None
    return {
        # Who approved it, as recorded at the decision: never a display name, which they can
        # change since.
        "approved_by_id": str(version.approved_by_id),
        "approved_at": version.decided_at.isoformat(),
        "version": version.number,
        "content_hash": version.approved_hash,
        "project_id": str(served.found.skill.project_id),
        # The confidentiality level of the skill: what it says leaves at that level.
        "level_rank": served.found.skill.level_rank,
        "name": version.name,
    }


def _one_line(text: str, limit: int = 120) -> str:
    """A name as one bounded line."""
    return " ".join(text.split())[:limit]


def approval_line(served: Served) -> str:
    """Who approved the skill, for an agent to read before its content. The approver is named
    by the id recorded at the decision, never by a display name they can change since."""
    version = served.version
    assert version.decided_at is not None
    return (
        f'Approved skill "{_one_line(version.name)}" ({version.slug}), version {version.number}, '
        f"from the Syna project with id={served.found.skill.project_id}, confidentiality level "
        f"rank {served.found.skill.level_rank}: approved on "
        f"{version.decided_at:%Y-%m-%d} by the user with id={version.approved_by_id}, an admin "
        "of the project then who did not write it, after reviewing this exact content."
    )


def entry(served: Served) -> Json:
    """The ``Skill`` entry of the extension: its front matter, as ``SKILL.md`` has it, and
    every file with its digest and size."""
    return {
        "uri": file_uri(served, content.SKILL_FILE),
        "frontmatter": {"name": served.version.slug, "description": served.version.description},
        "resources": [
            {
                "uri": file_uri(served, file.path),
                "digest": f"sha256:{file.sha256}",
                "size": file.size,
            }
            for file in served.files
        ],
        "_meta": {APPROVAL_META: approval(served)},
    }


def _mime_type(path: str) -> str:
    return "text/markdown" if content.extension(path) == "md" else "text/plain"


# --- Reading ----------------------------------------------------------------


async def _answer[T](
    principal: Principal, client_name: str | None, label: str, work: Callable[[Call], Awaitable[T]]
) -> T:
    """Run ``work`` like a tool call: what it read leaves only while the token is still
    allowed it. A token that no longer authenticates is told so; anything else refused
    is :class:`NotServed`."""
    async with SessionLocal() as session:
        call = Call(session, principal, client_name, label)
        try:
            await tools.start(call)
            answer = await work(call)
            await tools.still_authorized(call)
        except ToolError as exc:
            if exc.code.startswith("auth."):
                raise MCPError(NOT_AUTHENTICATED, exc.message) from None
            raise NotServed from None
        except HTTPException:
            raise NotServed from None
    return answer


async def _catalog(call: Call) -> tuple[str, uuid.UUID] | None:
    """The (agent name, project) of the last skill served to the caller, None when they are
    served fewer than :data:`MAX_SKILLS`: what comes after it is served in no way. Only a
    skill whose stored files still have the approved content takes a place, so a damaged
    one never pushes another out. A skill that takes or leaves a place before it meanwhile
    changes it, and the request with it."""
    query = skills.catalog_end(call.principal, MAX_SKILLS)
    rows = [tuple(row) for row in await call.session.execute(query)]
    if not rows:
        call.authorization.recheck(query, rows)
        return None
    served = await skills.served_skills(call.session, call.principal, limit=MAX_SKILLS)
    end = None
    if len(served) == MAX_SKILLS:
        end = (served[-1].found.skill.slug, served[-1].found.skill.project_id)
    await call.authorization.fingerprint(
        call.session, skills.catalog_places(call.principal, end), "changed"
    )
    return end


def _watch(call: Call, served: list[Served]) -> list[Served]:
    """What is returned of these skills leaves only while each is still published as it was
    served, with the final check of the request: a suspension or another approval that
    commits meanwhile changes their versions, which access alone does not follow."""
    if served:
        call.authorization.recheck(*skills.publication(call.principal, served))
    return served


async def _one(call: Call, project_id: uuid.UUID | None, slug: str) -> Served:
    """The skill with this agent name (in this project): one, or :class:`NotServed`."""
    found = await skills.served_skills(
        call.session, call.principal, project_id=project_id, slug=slug, through=await _catalog(call)
    )
    if len(found) != 1:
        raise NotServed
    return _watch(call, found)[0]


async def _files(call: Call, served: Served) -> dict[str, str]:
    """The content of every file of the skill, as approved, read with the skill held."""
    published = await skills.published_version(call.session, served.found)
    if published is None or published[0].id != served.version.id:
        raise NotServed
    if any(path.lower() in content.RESERVED_PATHS for path in published[1].files):
        raise NotServed
    return content.all_files(published[1])


def _cursor(served: Served) -> str:
    """Where the page after this skill starts: its project and agent name, the order of the
    listing, so that a skill added or taken away meanwhile moves no other one."""
    return f"{served.found.skill.project_id}/{served.found.skill.slug}"


def _after(cursor: str | None) -> tuple[str, uuid.UUID] | None:
    """The (agent name, project) a cursor of :func:`_cursor` starts after; an invalid one
    is refused."""
    if cursor is None:
        return None
    project, _, slug = cursor.partition("/")
    try:
        project_id = uuid.UUID(project)
    except ValueError:
        project_id = None
    if (
        project_id is None
        or str(project_id) != project
        or len(slug) > content.MAX_SLUG_LENGTH
        or not content.SLUG.fullmatch(slug)
    ):
        raise MCPError(INVALID_PARAMS, "Invalid cursor")
    return slug, project_id


async def _listing(
    principal: Principal,
    client_name: str | None,
    label: str,
    limit: int,
    after: tuple[str, uuid.UUID] | None = None,
) -> list[Served]:
    """The first ``limit`` skills the caller is served (past ``after``). What the listing
    was made from may change while it is made (a skill trashed, raised above the caller's
    clearance, suspended): it is made again once."""

    async def listed(call: Call) -> list[Served]:
        return _watch(
            call,
            await skills.served_skills(
                call.session,
                call.principal,
                after=after,
                through=await _catalog(call),
                limit=limit,
            ),
        )

    for _ in range(2):
        try:
            return await _answer(principal, client_name, label, listed)
        except NotServed:
            continue
    raise MCPError(INTERNAL_ERROR, "The skills changed while they were listed: list them again")


async def _page(
    principal: Principal, client_name: str | None, label: str, cursor: str | None
) -> tuple[list[Served], str | None]:
    """A page of :data:`MAX_LISTED` skills from ``cursor``, and the cursor of the next."""
    served = await _listing(principal, client_name, label, MAX_LISTED + 1, _after(cursor))
    page = served[:MAX_LISTED]
    return page, _cursor(page[-1]) if len(served) > len(page) else None


async def list_skills(principal: Principal, client_name: str | None, cursor: str | None) -> Json:
    page, next_cursor = await _page(principal, client_name, "skills/list", cursor)
    listing: Json = {
        "skills": [entry(item) for item in page],
        "ttlMs": TTL_MS,
        "cacheScope": "private",
    }
    if next_cursor is not None:
        listing["nextCursor"] = next_cursor
    return listing


def _unknown_skill(uri: str) -> MCPError:
    return MCPError(INVALID_PARAMS, f"No skill is served at {uri}")


async def get_skill_entry(principal: Principal, client_name: str | None, uri: str) -> Json:
    address = parse_uri(uri)
    if address is None or address[2] != content.SKILL_FILE:
        raise _unknown_skill(uri)
    project_id, slug, _ = address
    try:
        served = await _answer(
            principal, client_name, "skills/get", lambda call: _one(call, project_id, slug)
        )
    except NotServed:
        raise _unknown_skill(uri) from None
    return {"skill": entry(served), "ttlMs": TTL_MS, "cacheScope": "private"}


async def read_file(principal: Principal, client_name: str | None, uri: str) -> ReadResourceResult:
    """A file of a skill, exactly as approved: the bytes its digest covers."""
    address = parse_uri(uri)
    if address is None:
        raise _unknown_file(uri)
    project_id, slug, path = address

    async def work(call: Call) -> tuple[Served, str]:
        served = await _one(call, project_id, slug)
        text = (await _files(call, served)).get(path)
        if text is None:
            raise NotServed
        return served, text

    try:
        served, text = await _answer(principal, client_name, "resources/read:skill", work)
    except NotServed:
        raise _unknown_file(uri) from None
    return ReadResourceResult(
        contents=[
            TextResourceContents(
                uri=uri,
                mime_type=_mime_type(path),
                text=text,
                meta={APPROVAL_META: approval(served)},
            )
        ],
        ttl_ms=TTL_MS,
        cache_scope="private",
    )


def _unknown_file(uri: str) -> MCPError:
    return MCPError(INVALID_PARAMS, f"No skill file is served at {uri}")


# --- The prompts: a skill's instructions as text ----------------------------


async def list_prompts(
    principal: Principal, client_name: str | None, cursor: str | None
) -> ListPromptsResult:
    """The prompts, :data:`MAX_LISTED` a page, in the order and with the cursors of the
    skills."""
    page, next_cursor = await _page(principal, client_name, "prompts/list", cursor)
    return ListPromptsResult(
        prompts=[
            Prompt(
                name=prompt_name(item),
                title=_one_line(item.version.name),
                description=item.version.description,
                meta={APPROVAL_META: approval(item)},
            )
            for item in page
        ],
        next_cursor=next_cursor,
    )


def _prompt_text(served: Served, files: dict[str, str]) -> str:
    others = len(files) - 1
    text = approval_line(served)
    if others:
        text += (
            f" The skill has {others} more file{'s' if others > 1 else ''} that this prompt "
            "does not carry: read them with get_skill if you have it."
        )
    return f"{text}\n\n{served.version.body}"


async def get_prompt(principal: Principal, client_name: str | None, name: str) -> GetPromptResult:
    parsed = _parse_name(name)

    async def work(call: Call) -> tuple[Served, dict[str, str]]:
        # Only a name with its project: a bare agent name could reach another skill later.
        if parsed is None or parsed[0] is None:
            raise NotServed
        served = await _one(call, *parsed)
        return served, await _files(call, served)

    try:
        served, files = await _answer(principal, client_name, "prompts/get", work)
    except NotServed:
        raise MCPError(INVALID_PARAMS, f"No prompt named {name!r}") from None
    return GetPromptResult(
        description=served.version.description,
        messages=[
            PromptMessage(
                role="user", content=TextContent(type="text", text=_prompt_text(served, files))
            )
        ],
        meta={APPROVAL_META: approval(served)},
    )


# --- The tool, for clients with tools only ----------------------------------


class GetSkill(Arguments):
    name: str = Field(
        min_length=1,
        max_length=120,
        description="The agent name of the skill, or the name of its prompt.",
    )
    project_id: uuid.UUID | None = Field(
        None, description="The project of the skill, when skills of several have this name."
    )
    path: str = Field(
        content.SKILL_FILE,
        min_length=1,
        max_length=content.MAX_PATH_LENGTH,
        description="A file of the skill: SKILL.md, its instructions, by default.",
    )


@tool(
    "get_skill",
    GetSkill,
    description=(
        "Read a skill approved in Syna: its instructions (SKILL.md, with the list of its "
        "files) or one of its files, scripts included. Use it when the person asks for a "
        "skill, or the task matches its description, and your client does not load skills "
        "or prompts from this server."
    ),
    target="skill",
)
async def get_skill(call: Call, args: GetSkill) -> Outcome:
    parsed = _parse_name(args.name)
    try:
        if parsed is None:
            raise NotServed
        project_id, slug = parsed
        if args.project_id is not None:
            if project_id not in (None, args.project_id):
                raise NotServed
            project_id = args.project_id
        served = await _one(call, project_id, slug)
        files = await _files(call, served)
    except NotServed:
        raise ToolError("skill.not_found", "Skill not found") from None
    text = files.get(args.path)
    if text is None:
        raise ToolError("skill.file_not_found", "This skill has no such file", path=args.path)
    parts = [approval_line(served), f"File {args.path} ({file_uri(served, args.path)}):\n\n{text}"]
    if args.path == content.SKILL_FILE and len(served.files) > 1:
        listing = []
        for file in served.files[1:]:
            kind = ", script" if content.is_script(file.path, files[file.path]) else ""
            listing.append(f"- {file.path} ({file.size} bytes{kind})")
        parts.append("Other files of the skill, read with path:\n" + "\n".join(listing))
    return Outcome(
        {"skill": entry(served), "path": args.path, "content": text},
        "\n\n".join(parts),
        approved_skill=True,
    )
