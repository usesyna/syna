"""What to ask each readable route for, in the company of ``leak_world``."""

import io
import json
import re
import zipfile
from itertools import product

from httpx import Response

from .leak_world import LeakWorld

# Content of another server, for the one person who linked it: test_linked_servers.
LINKED = "nothing of this server"

# Reads nothing of a workspace, or needs another system to answer.
NOT_WALKED: dict[str, str] = {
    "/auth/oidc/{provider_id}/start": "sends the browser to an identity provider",
    "/auth/oidc/callback": "the answer of an identity provider",
    "/google/callback": "the answer of Google",
    "/oauth/requests/{request_id}": "what an application asks of the person who opens it",
    "/mcp/claude-code/install/{grant}": "single use, for the session that asked for it",
    "/mcp/claude-code/install/{grant}/bootstrap": "single use, a script without content",
    "/databases/{database_id}/places": "asks the address service, about no content",
    "/capture/{capture_id}/files/{file_id}": "files of the person's own inbox: test_capture_files",
    "/connections/{connection_id}/capture-address": "needs the mail connector",
    "/linked/hello": "what this server says of itself: test_linked_servers",
    "/linked/me": "the caller themselves, for a linked server only",
    "/linked-servers/callback": "the answer of another server",
    "/linked-servers/{server_id}/workspaces": LINKED,
    "/linked-servers/{server_id}/workspaces/{workspace_id}": LINKED,
    "/linked-servers/{server_id}/projects/{project_id}/pages": LINKED,
    "/linked-servers/{server_id}/pages/{page_id}": LINKED,
    "/linked-servers/{server_id}/pages/{page_id}/children": LINKED,
    "/linked-servers/{server_id}/files/{attachment_id}": LINKED,
    "/linked-servers/{server_id}/databases/{database_id}": LINKED,
    "/linked-servers/{server_id}/databases/{database_id}/rows": LINKED,
    "/linked-servers/{server_id}/rows/{row_id}": LINKED,
    "/linked-servers/{server_id}/search": LINKED,
    "/linked-servers/{server_id}/notifications": LINKED,
    "/linked-servers/{server_id}/notifications/count": LINKED,
}

# Asked, and refused to everybody in this company: what is open is proved elsewhere.
NEVER_OPEN: dict[str, str] = {
    "/unrouted-items/{unrouted_id}": "every item has a rule: test_connections_routing",
    "/public/shares/{token}/pages/{page_id}/views/{view_id}": "test_sharing",
    "/public/shares/{token}/attachments/{attachment_id}": "only closed files: test_sharing",
    "/public/sites/{slug}/attachments/{attachment_id}": "only closed files: test_sites",
}
# Refuse (422) some of what they are asked here, which says nothing of what is reserved.
REFUSES = {
    "/databases/{database_id}/query",
    "/databases/{database_id}/calculations",
    "/automation-rules/{rule_id}/dry-run",
    "/projects/{project_id}/site/preview",
    "/memory/items/{item_id}/summary",
    "/memory/items/{item_id}/level-change",
}

# The names of ``LeakWorld.at`` that stand for each parameter of a path.
IDS = {
    "unrouted_id": "secret_item",
    "project_id": "general secret beta wiki_project",
    "page_id": "hub below private child private_html row row_page level_page task tasks cases "
    "beta_page secret_page trashed trashed_row imported html agent_page kept after "
    "deal deal_page deals trashed_deal given not_given wiki_page wiki_form",
    "database_id": "tasks cases deals",
    "row_id": "task row open_row trashed_row deal trashed_deal",
    "conversation_id": "channel closed_channel direct row_channel deal_channel slack_channel",
    "message_id": "message closed_message direct_message linked slack_message",
    "thread_id": "thread private_thread row_thread deal_thread wiki_thread",
    "whiteboard_id": "board new_board",
    "attachment_id": "row_file deal_file given_file channel_file closed_file wiki_file",
    "bot_id": "bot",
    "agent_id": "agent",
    "run_id": "agent_run",
    "item_id": "private_mirror row_mirror deal_mirror hub_mirror private_fact row_fact deal_fact "
    "named_mirror fact note meeting imported_item secret_item event secret_file open_file",
    "export_id": "export_owner export_admin",
    "import_id": "import",
    "revision_id": "hub_first private_first row_first deal_first wiki_first",
    "rule_id": "private_rule row_rule hub_rule deal_rule deals_rule",
    "connection_id": "connection",
    "contradiction_id": "contradiction private_contradiction row_contradiction deal_contradiction "
    "page_contradiction",
    "skill_id": "skill level_skill",
    "version_id": "skill_version level_skill_version",
    "block_id": "block private_block",
    "capture_id": "capture",
    "scheduled_id": "scheduled closed_scheduled",
    "view_id": "form",
    "emoji_id": "emoji",
    "gif_id": "gif",
    "token": "share",
    "grant_id": "grant_given grant_tasks",
    "request_id": "secret_request private_request",
    "review_id": "access_review",
    "report_id": "report",
    "slug": "site",
}
PATHS: dict[str, dict[str, str]] = {
    "/public/sites/check/s/{path}": {"path": "site"},
    "/skills/{skill_id}/draft-revisions/{revision}": {"revision": "skill_revision"},
    "/slack-imports/{import_id}": {"import_id": "slack_import"},
    **{
        f"/atlassian-imports/{{import_id}}{tail}": {"import_id": "atlassian_import reviewed_import"}
        for tail in ("", "/people", "/report", "/report/totals", "/changed-here", "/parity")
    },
    "/atlassian-imports/{import_id}/places/{place_id}/readers": {
        "import_id": "atlassian_import reviewed_import",
        "place_id": "wiki_space review_space",
    },
    "/ask/conversations/{conversation_id}": {"conversation_id": "ask_editor ask_author"},
    "/ask/conversations/{conversation_id}/proposals": {"conversation_id": "ask_editor ask_author"},
    "/auth/invites/{token}": {"token": "invite"},
    "/workspaces/{workspace_id}/invites/{invite_id}/assignments": {"invite_id": "invite_id"},
    "/trash/{kind}/{target_id}/summary": {"target_id": "general beta"},
    "/public/shares/{token}/attachments/{attachment_id}": {"attachment_id": "row_file deal_file"},
    "/public/shares/{token}/pages/{page_id}/views/{view_id}": {
        "page_id": "cases tasks deals",
        "view_id": "case_view task_view deals_view",
    },
    "/shared-pages/{grant_id}/pages/{page_id}/views/{view_id}": {
        "page_id": "tasks cases deals",
        "view_id": "task_view case_view deals_view",
    },
    "/automation-webhooks/{webhook_id}/deliveries": {"webhook_id": "automation_webhook"},
    "/webhooks/{webhook_id}/deliveries": {"webhook_id": "channel_webhook closed_webhook"},
    "/connections/{connection_id}/routing-rules/{rule_id}/audience": {"rule_id": "routing_rule"},
    "/database-views/{view_id}": {"view_id": "form case_view task_view deals_form deals_view"},
    "/databases/{database_id}/forms/{view_id}": {"database_id": "cases"},
    "/databases/{database_id}/forms/{view_id}/public-preview": {"database_id": "cases"},
    "/public/forms/{token}": {"token": "public_form"},
    "/public/calendar/{secret}.ics": {"secret": "calendar_editor calendar_viewer"},
    "/public/sites/{slug}/items/{item_id}": {
        "item_id": "hub below private child row row_page board tasks cases html private_html "
        "deals deal deal_page"
    },
    "/public/sites/{slug}/html-pages/{item_id}/document": {"item_id": "html private_html"},
    "/public/sites/{slug}/attachments/{attachment_id}": {"attachment_id": "row_file deal_file"},
    "/html-pages/{page_id}/source": {"page_id": "html private_html"},
    "/html-pages/{page_id}/document": {"page_id": "html private_html"},
    "/projects/{project_id}/files/{file_id}": {
        "project_id": "general",
        "file_id": "row_file deal_file",
    },
    "/conversations/{conversation_id}/attachments/{attachment_id}/content": {
        "conversation_id": "channel closed_channel",
        "attachment_id": "channel_file closed_file",
    },
}
WORD = "zq"
QUERIES: dict[str, list[dict]] = {
    "/ask/verified-answer": [{"workspace_id": "@acme"}],
    "/comment-threads": [
        {"target_type": "page", "target_id": f"@{n}"} for n in ("hub", "private", "row", "deal")
    ],
    "/comment-threads/counts": [
        {"target_type": "page", "target_id": ["@hub", "@private", "@row", "@deal"]}
    ],
    "/databases/{database_id}/linkable-pages": [
        {},
        {"q": WORD},
        {"ids": ["@private", "@row", "@deal"]},
    ],
    "/global-messages/conversations/{conversation_id}/search": [{"q": "hello"}],
    "/global-messages/conversations/{conversation_id}/message-at": [
        {"moment": "2026-01-01T00:00:00Z"}
    ],
    "/memory/items": [{}, {"q": WORD}],
    "/memory/items/{item_id}/level-change": [{"level_rank": 10}],
    "/references/lookup": [{"q": WORD}, {"q": "case"}],
    "/search": [
        {"q": f"zq{w}zq"}
        for w in ("privtext", "rowtext", "dealtext", "levelpagetitle", "closedmessage")
    ]
    + [{"q": "dossier"}],
    "/search/suggest": [{"q": "zqpriv"}, {"q": "zqrow"}, {"q": "zqdeal"}, {"q": "case"}],
    "/workspaces/{workspace_id}/search": [
        {"q": f"zq{w}zq"}
        for w in ("privtext", "rowtext", "privfact", "rowvalue", "dealtext", "dealvalue")
    ]
    + [{"q": "dossier"}],
    "/public/sites/{slug}/search": [
        {"q": "zqpriv"},
        {"q": "zqrow"},
        {"q": "zqdeal"},
        {"q": "case"},
    ],
    "/workspaces/{workspace_id}/messages/search": [
        {"q": "hello"},
        {"q": "zqrowmessagezq"},
        {"q": "zqdealmessagezq"},
    ],
    "/workspaces/{workspace_id}/guests/{user_id}/conversion": [
        {"role": "editor", "clearance_rank": 0}
    ],
    "/reports/options": [
        *({"kind": "page", "target_id": f"@{n}"} for n in ("hub", "private", "row", "deal")),
        *({"kind": "message", "target_id": f"@{n}"} for n in ("message", "closed_message")),
    ],
    "/projects/{project_id}/merge-into/preview": [{"target_project_id": "@beta"}],
    "/synced-blocks/{block_id}/detach": [{"page_id": "@below"}, {"page_id": "@private"}],
    "/mcp/claude-code/channels": [{"project_id": "@general", "level_rank": 0}],
    "/skills/{skill_id}/diff": [{}],
    "/connections/{connection_id}/audience": [{}],
    "/pages/{page_id}/suggestion-source": [{"block_id": "@block_text"}],
    "/pages/{page_id}/revision-comparison": [
        {"from_revision_id": f"@{n}_first", "to_revision_id": f"@{n}_second"}
        for n in ("hub", "private", "row", "deal")
    ],
    "/mcp/claude-code/hooks/skills/{skill_id}/files": [{"content_hash": "@skill_hash"}],
}


def paths(world: LeakWorld, path: str) -> list[dict[str, str]]:
    people = [str(actor.id) for actor in world.people.values()]
    at = world.names
    names = re.findall(r"\{(\w+)", path)
    choices = []
    for name in names:
        own = PATHS.get(path, {}).get(name)
        if own is None and name == "workspace_id":
            choices.append([world.acme])
        elif own is None and name in ("user_id", "person_id"):
            choices.append([str(world.guest.id)] if "guests" in path else people)
        elif own is None and name == "node_id":
            choices.append(
                [f"page:{at[n]}" for n in ("hub", "private", "row", "deal", "deals", "level_page")]
            )
        elif own is None and name == "kind":
            choices.append(["pages", "facts"] if "activity" in path else ["project", "workspace"])
        else:
            found = own or IDS.get(name)
            assert found, f"{path}: name in IDS or PATHS what to ask for as {name}"
            choices.append([at[n] for n in found.split()])
    return [dict(zip(names, values, strict=True)) for values in product(*choices)]


def requests(world: LeakWorld, path: str) -> list[tuple[dict, dict]]:
    """The values of the path and the query of each request to make."""
    at = world.names

    def real(value: object) -> object:
        if isinstance(value, list):
            return [real(entry) for entry in value]
        return at[value[1:]] if isinstance(value, str) and value.startswith("@") else value

    queries = [{k: real(v) for k, v in q.items()} for q in QUERIES.get(path, [{}])]
    return list(product(paths(world, path), queries))


def text_of(response: Response) -> str:
    """What the response says, inside an archive too."""
    if response.headers.get("content-type", "").startswith("application/zip"):
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            parts = [
                name + "\n" + archive.read(name).decode(errors="replace")
                for name in archive.namelist()
            ]
        return "\n".join(parts)
    return json.dumps(dict(response.headers)) + response.text


# Bodies of the POST routes that read, or say what they would do.
DRAFT = {
    "project_id": "@general",
    "trigger": {"type": "memory_item"},
    "action": {"type": "classify", "labels": ["x"]},
}
POSTS: dict[str, list[dict]] = {
    "/databases/{database_id}/query": [
        {},
        {"search": WORD},
        {"narrow": [{"property": "@tasks_about", "operator": "is_not_empty"}]},
        {"group_by": "@tasks_case tasks_deal cases_owner cases_status deals_who"},
        {"view_id": "@task_view case_view deals_view", "page_id": "@hub"},
    ],
    "/databases/{database_id}/queries": [{"queries": [{}, {"search": WORD}]}],
    "/databases/{database_id}/calculations": [
        {},
        {"calculations": {"title": "count"}},
        {"group_by": "@tasks_case tasks_deal cases_owner deals_who"},
    ],
    "/databases/{database_id}/rows/moves": [
        {"row_ids": ["@row", "@open_row", "@deal", "@task", "@trashed_row"]}
    ],
    "/databases/{database_id}/formula/check": [{"expression": 'prop("Case")'}],
    "/conversations/{conversation_id}/retention/preview": [
        {"rule": {"days": 30}},
        {"rule": {"days": 30, "keep_pinned": False, "keep_saved": False, "keep_used": False}},
    ],
    "/workspaces/{workspace_id}/retention/preview": [
        {"days": 30, "keep_pinned": False, "keep_saved": False, "keep_used": False},
    ],
    "/projects/{project_id}/site/preview": [
        {"slug": "other", "title": "Other", "level_rank": 0},
        {"slug": "other", "title": "Other", "level_rank": 0, "root_id": "@hub private row deals"},
    ],
    "/pages/{page_id}/public-link/preview": [{"include_subpages": True}],
    "/pages/{page_id}/move": [{"parent_id": None, "dry_run": True}],
    "/pages/{page_id}/link-preview": [
        {"url": "http://localhost:5180/pages/@private"},
        {"url": "http://localhost:5180/pages/@row"},
        {"url": "http://localhost:5180/pages/@deal"},
    ],
    "/pages/{page_id}/question": [{"question": "dossier"}],
    "/pages/{page_id}/writing/check": [
        {
            "project_id": "@general",
            "level_rank": 0,
            "item_ids": ["@private_mirror deal_mirror hub_mirror"],
        }
    ],
    "/message-references": [{"message_ids": ["@message closed_message"]}],
    "/messages/{message_id}/translation": [{"language": "it"}],
    "/conversations/{conversation_id}/can-read": [{"user_ids": ["@me"]}],
    "/automation-rules/{rule_id}/dry-run": [
        {},
        {"item_id": "@private_mirror row_mirror deal_mirror"},
    ],
    "/workspaces/{workspace_id}/automation-rules/matches": [DRAFT],
    "/workspaces/{workspace_id}/automation-rules/dry-run": [
        DRAFT | {"item_id": "@private_mirror row_mirror deal_mirror hub_mirror named_mirror"}
    ],
    "/connections/{connection_id}/routing-rules/preview": [{"conditions": {"labels": ["ops"]}}],
    "/ask": [
        {"question": "dossier", "workspace_id": "@acme"},
        {"question": "who knows about dossier?", "workspace_id": "@acme"},
    ],
    "/ask/stream": [
        {"question": "dossier", "workspace_id": "@acme"},
        {"question": "who knows about dossier?", "workspace_id": "@acme"},
        {
            "question": "dossier",
            "workspace_id": "@acme",
            "database": {"id": "@tasks cases", "unsaved": {"filter": None}},
        },
    ],
    "/ask/intro": [{}],
    "/me/home/briefing/summary": [{}],
    "/global-messages/conversations/{conversation_id}/catch-up": [
        {"since": "@message closed_message"}
    ],
}

# What a change says before it is made, by the route that makes it.
PREVIEWS: dict[str, list[dict]] = {
    "/pages/{page_id}/level": [{"level_rank": 10, "dry_run": True}],
    "/pages/{page_id}/privacy": [{"mode": "self"}, {"mode": "project"}],
    "/whiteboards/{whiteboard_id}/level": [{"level_rank": 10, "dry_run": True}],
    "/projects/{project_id}": [{"visibility": "private", "dry_run": True}],
}

# The arguments of the tools that read; ``@`` stands for one name, or for each of several.
PAGES = (
    "@hub below private child row row_page level_page secret_page task trashed imported kept after "
    "deal deal_page not_given"
)
TOOLS: dict[str, list[dict]] = {
    "list_workspaces": [{}],
    "list_projects": [{}],
    "search": [
        {"query": w}
        for w in ("dossier", "zqprivtextzq", "zqrowtextzq", "zqdealtextzq", "zqprivfactzq")
    ],
    "get_memory_item": [
        {
            "id": "@private_mirror row_mirror deal_mirror private_fact row_fact deal_fact fact "
            "note meeting secret_item secret_pull named_mirror"
        },
        {"ids": ["@private_mirror", "@row_mirror", "@hub_mirror", "@named_mirror"]},
    ],
    "list_pages": [{}, {"project_id": "@general"}, {"parent_id": "@hub private row deal deals"}],
    "list_my_pages": [{}],
    "get_page": [
        {"id": PAGES},
        {"ids": ["@private", "@row", "@deal", "@hub"]},
        {"id": "@hub", "with_block_ids": True},
    ],
    "find_related": [{"id": "@hub_mirror private_mirror row_mirror deal_mirror fact"}],
    "recent_changes": [{"since": "2026-01-01T00:00:00Z"}],
    "ask": [
        {"question": "dossier", "workspace_id": "@acme"},
        {"question": "who knows about dossier?", "workspace_id": "@acme"},
    ],
    "list_page_templates": [{"workspace_id": "@acme"}],
    "list_automations": [{}, {"database_id": "@cases deals"}],
    "list_agents": [{"workspace_id": "@acme"}],
    "list_agent_runs": [{"agent_id": "@agent"}],
    "get_agent_run": [{"id": "@agent_run"}],
    "get_agent_guide": [{"project_id": "@general"}],
    "list_members": [{}, {"project_id": "@general"}],
    "list_project_templates": [{"workspace_id": "@acme"}],
    "list_databases": [{}],
    "map_databases": [{"project_id": "@general secret beta"}],
    "list_my_tasks": [{}],
    "get_database": [{"database_id": "@tasks cases deals"}],
    "list_database_forms": [{"database_id": "@cases deals"}],
    "get_database_form": [
        {"database_id": "@cases", "view_id": "@form"},
        {"database_id": "@deals", "view_id": "@deals_form"},
    ],
    "query_database": [
        {"database_id": "@tasks cases deals"},
        {"database_id": "@tasks cases deals", "search": WORD},
        {"database_id": "@tasks", "group_by": "@tasks_case tasks_deal"},
        {"database_id": "@cases", "group_by": "@cases_owner cases_status"},
    ],
    "get_row": [{"row_id": "@task row open_row trashed_row deal trashed_deal"}],
    "calculate_database": [
        {"database_id": "@tasks cases deals", "calculations": {"title": "count"}},
        {"database_id": "@cases", "calculations": {"Amount": "sum"}},
        {"database_id": "@tasks", "calculations": {"Sum": "sum", "Count": "sum"}},
    ],
    "get_automation": [
        {"id": "@private_rule row_rule hub_rule deal_rule deals_rule", "runs": True}
    ],
    "list_comment_threads": [{"target_type": "page", "target_id": "@hub private row deal"}],
    "get_comment_thread": [{"thread_id": "@thread private_thread row_thread deal_thread"}],
    "list_conversations": [{}],
    "list_calls": [{}],
    "read_conversation": [
        {"conversation_id": "@channel closed_channel direct row_channel deal_channel"}
    ],
    "read_thread": [{"message_id": "@message closed_message direct_message"}],
    "search_messages": [{"query": "hello"}, {"query": "zqrowmessagezq"}],
    "get_message": [{"message_id": "@message closed_message direct_message"}],
    "list_scheduled_messages": [{}],
    "list_conversation_members": [
        {"conversation_id": "@channel closed_channel row_channel deal_channel"}
    ],
    "list_mentions": [{}],
    "list_my_threads": [{"workspace_id": "@acme"}],
    "list_pinned_messages": [{"conversation_id": "@channel closed_channel"}],
    "list_conversation_files": [{"conversation_id": "@channel closed_channel"}],
    "list_mention_groups": [{"workspace_id": "@acme"}],
    "list_saved_messages": [{"workspace_id": "@acme"}],
    "list_favourites": [{"workspace_id": "@acme"}],
    "list_files": [
        {"project_id": "@general"},
        {"project_id": "@general", "trashed": True},
        {"project_id": "@general", "query": WORD},
    ],
    "get_html_page": [{"id": "@html private_html"}],
    "list_notifications": [{}],
    "list_page_visits": [{"id": "@hub private row deal deals"}],
    "list_trash": [{"project_id": "@general"}],
    "get_backlinks": [{"id": "@hub private child row deal deals level_page"}],
    "list_page_revisions": [{"id": "@hub private row deal"}],
    "get_page_revision": [
        {"id": f"@{n}", "revision_id": f"@{n}_first"} for n in ("hub", "private", "row", "deal")
    ],
    "list_review_items": [{}],
    "get_skill": [{"name": "@skill_name level_skill_name"}],
    "get_skill_draft": [{"skill_id": "@skill level_skill"}],
    "list_sources": [{}],
    "get_source": [{"id": "@connection"}],
    "list_snippets": [{"workspace_id": "@acme"}],
    "list_whiteboards": [{"project_id": "@general"}, {"project_id": "@general", "trash": True}],
    "get_synced_block": [{"id": "@block private_block"}],
    "get_whiteboard": [{"whiteboard_id": "@board new_board"}],
}
TOOLS_NOT_CALLED = {
    "find_place": "asks the address service, about no content",
    "give_feedback": "sends what the caller writes",
}


def spread(names: dict[str, str], value: object) -> list:
    """The concrete values of one written with ``@``."""
    if isinstance(value, str) and "@" in value:
        before, _, after = value.partition("@")
        return [before + names[name] for name in after.split()]
    if isinstance(value, dict):
        choices = [spread(names, entry) for entry in value.values()]
        return [dict(zip(value, found, strict=True)) for found in product(*choices)]
    if isinstance(value, list):
        return [list(found) for found in product(*(spread(names, entry) for entry in value))]
    return [value]


# Routes that count, list or put in order what a reader can see.
COUNTED = (
    "/databases/{database_id}/calculations",
    "/databases/{database_id}/export",
    "/databases/{database_id}/linkable-pages",
    "/me/home",
    "/me/inbox",
    "/me/inbox/counts",
    "/memory/contradictions",
    "/memory/items",
    "/memory/items/{item_id}/backlinks",
    "/notifications",
    "/notifications/counts",
    "/pages/{page_id}/backlinks",
    "/pages/{page_id}/children",
    "/pages/{page_id}/references",
    "/projects/{project_id}/activity",
    "/projects/{project_id}/databases/map",
    "/projects/{project_id}/files/summary",
    "/projects/{project_id}/pages",
    "/pages/{page_id}/access",
    "/references/lookup",
    "/search/suggest",
    "/whiteboards/{whiteboard_id}/cards",
    "/workspaces/{workspace_id}/conversations",
    "/workspaces/{workspace_id}/graph",
    "/workspaces/{workspace_id}/page-display-overrides",
    "/workspaces/{workspace_id}/search",
)

# The POST routes that write: they answer with what the caller made or changed.
WRITES = """
/reports
/reports/{report_id}/close
/access-requests
/access-requests/{request_id}/answer
/agent-runs/{run_id}/changes/{index}/undo
/agent-runs/{run_id}/stop
/agents/{agent_id}/runs
/ask/conversations/{conversation_id}/proposals/{proposal_id}/apply
/ask/conversations/{conversation_id}/proposals/{proposal_id}/discard
/ask/conversations/{conversation_id}/proposals/{proposal_id}/undo
/ask/conversations/{conversation_id}/turns/{turn_id}/actions
/attachments/{attachment_id}/restore
/auth/app/codes
/auth/app/refresh
/auth/app/sign-out
/auth/app/socket-tickets
/auth/app/token
/auth/invites/{token}/accept
/auth/login
/auth/login/passkey/begin
/auth/login/passkey/finish
/auth/login/two-step
/auth/logout
/auth/me/deletion
/auth/me/password
/auth/passkeys/registration/begin
/auth/passkeys/registration/finish
/auth/passkeys/{passkey_id}/remove
/auth/setup
/auth/tokens
/auth/two-step/confirm
/auth/two-step/disable
/auth/two-step/enable
/auth/two-step/recovery-codes
/auth/two-step/setup
/automation-rules/{rule_id}/remove-agent-limits
/automation-rules/{rule_id}/restore-default
/automation-rules/{rule_id}/resume
/automation-rules/{rule_id}/run
/automation-rules/{rule_id}/take-ownership
/automation-webhooks/{webhook_id}/resume
/automation-webhooks/{webhook_id}/secret
/automation-webhooks/{webhook_id}/test
/bots/{bot_id}/deactivate
/bots/{bot_id}/events/resume
/bots/{bot_id}/events/secret
/bots/{bot_id}/events/test
/bots/{bot_id}/reactivate
/bots/{bot_id}/tokens
/bots/{bot_id}/tokens/{token_id}/rotate
/capture
/capture/address
/capture/files
/capture/mail/inbound
/capture/mail/resend
/capture/tokens
/capture/{capture_id}/fetch
/capture/{capture_id}/file
/commands/responses
/comment-threads
/comment-threads/{thread_id}/anchor
/comment-threads/{thread_id}/comments
/comment-threads/{thread_id}/read
/comment-threads/{thread_id}/reopen
/comment-threads/{thread_id}/resolve
/comment-threads/{thread_id}/suggestion/accept
/comment-threads/{thread_id}/suggestion/reject
/connections/{connection_id}/actions/{action}
/connections/{connection_id}/activate
/connections/{connection_id}/capture-address
/connections/{connection_id}/check
/connections/{connection_id}/discover
/connections/{connection_id}/estimate
/connections/{connection_id}/make-instance
/connections/{connection_id}/memory/items/move
/connections/{connection_id}/pause
/connections/{connection_id}/resume
/connections/{connection_id}/retry
/connections/{connection_id}/routing-rules
/connections/{connection_id}/routing-rules/{rule_id}/accept
/connections/{connection_id}/sync
/connections/{connection_id}/unrestricted/{item_id}/accept
/connections/{connection_id}/unrestricted/{item_id}/keep
/conversations/{conversation_id}/archive
/conversations/{conversation_id}/attachments
/conversations/{conversation_id}/calls
/conversations/{conversation_id}/commands
/conversations/{conversation_id}/join
/conversations/{conversation_id}/leave
/conversations/{conversation_id}/messages
/conversations/{conversation_id}/polls
/conversations/{conversation_id}/read
/conversations/{conversation_id}/rewrite
/conversations/{conversation_id}/scheduled-messages
/conversations/{conversation_id}/typing
/conversations/{conversation_id}/unarchive
/conversations/{conversation_id}/unread
/conversations/{conversation_id}/webhooks
/database-forms/{view_id}/submissions
/database-rows/{row_id}/automation-history/{change_id}/{decision}
/database-rows/{row_id}/buttons/{property_id}/click
/database-rows/{row_id}/carry-over
/database-rows/{row_id}/duplicate
/database-rows/{row_id}/fill/{property_id}
/database-rows/{row_id}/move
/database-rows/{row_id}/purge
/database-rows/{row_id}/restore
/database-rows/{row_id}/template
/database-views/{view_id}/duplicate
/database-views/{view_id}/move
/databases/{database_id}/forms/{view_id}/public-link
/databases/{database_id}/import
/databases/{database_id}/properties
/databases/{database_id}/properties/{property_id}/convert
/databases/{database_id}/properties/{property_id}/fill
/databases/{database_id}/properties/{property_id}/move
/databases/{database_id}/properties/{property_id}/restore
/databases/{database_id}/properties/{property_id}/undo-conversion
/databases/{database_id}/rows
/databases/{database_id}/rows/bulk-restore
/databases/{database_id}/rows/bulk-trash
/databases/{database_id}/rows/bulk-update
/databases/{database_id}/rows/merge
/databases/{database_id}/rows/spreadsheet
/databases/{database_id}/templates
/databases/{database_id}/views
/databases/{database_id}/views/{view_id}/restore
/global-messages/conversations/{conversation_id}/messages
/global-messages/conversations/{conversation_id}/scheduled-messages
/global-messages/direct
/google/connect
/hooks/channels/{hook_id}
/hooks/{hook_id}
/imports/{import_id}/cancel
/imports/{import_id}/confirm
/imports/{import_id}/undo
/ingest
/ingest/batch
/instance/agent-guide/preview
/instance/connections
/instance/identity-providers
/instance/models/{slot}/test
/instance/status/jobs/{job_id}/retry
/instance/users/{user_id}/two-step/reset
/instance/workspaces/trash/{workspace_id}/restore
/linked-servers
/linked-servers/{server_id}/check
/linked-servers/{server_id}/notifications/read
/mcp/claude-code/hooks/finish
/mcp/claude-code/hooks/skills/usage
/mcp/claude-code/hooks/tasks
/mcp/claude-code/install
/mcp/claude-code/install/confirm
/mcp/claude-code/install/finalize
/mcp/claude-code/install/{grant}/approve
/mcp/claude-code/install/{grant}/exchange
/me/calendar
/me/calendar/regenerate
/me/inbox/facts/{fact_id}/review
/me/inbox/publications/{publication_id}/approve
/me/inbox/publications/{publication_id}/reject
/me/memory
/memory/contradictions/{contradiction_id}/reopen
/memory/contradictions/{contradiction_id}/resolve
/memory/items
/memory/items/{item_id}/action-items
/memory/items/{item_id}/confirm
/memory/items/{item_id}/file/extraction
/memory/items/{item_id}/redo
/memory/items/{item_id}/reports
/memory/items/{item_id}/restore
/memory/items/{item_id}/review
/memory/reports/{report_id}/resolve
/memory/review/decisions
/messages/{message_id}/button
/messages/{message_id}/close-poll
/messages/{message_id}/forward
/messages/{message_id}/rows
/messaging/notifications/read
/notifications/email/test
/notifications/email/unsubscribe
/notifications/push/subscriptions
/notifications/push/subscriptions/{subscription_id}/test
/notifications/read
/oauth/requests/{request_id}/approve
/oauth/requests/{request_id}/deny
/pages/{page_id}/cover
/pages/{page_id}/duplicate
/pages/{page_id}/living-blocks
/pages/{page_id}/living-blocks/{rule_id}/detach
/pages/{page_id}/public-link
/pages/{page_id}/purge
/pages/{page_id}/restore
/pages/{page_id}/review
/pages/{page_id}/revisions
/pages/{page_id}/revisions/{revision_id}/restore
/pages/{page_id}/revisions/{revision_id}/restore-block
/pages/{page_id}/suggestions
/pages/{page_id}/summary/confirm
/pages/{page_id}/summary/redo
/pages/{page_id}/synced-blocks
/pages/{page_id}/templates
/pages/{page_id}/verification
/pages/{page_id}/visits
/pages/{page_id}/writing
/project-templates/{template_id}/refresh
/project-templates/{template_id}/restore
/projects/{project_id}/attachments
/projects/{project_id}/channels
/projects/{project_id}/databases
/projects/{project_id}/databases/from-preset
/projects/{project_id}/databases/synced
/projects/{project_id}/files
/projects/{project_id}/files/restore
/projects/{project_id}/files/trash
/projects/{project_id}/files/{file_id}/insert
/projects/{project_id}/imports
/projects/{project_id}/make-default
/projects/{project_id}/members
/projects/{project_id}/memory/items/move
/projects/{project_id}/merge-into
/projects/{project_id}/pages
/projects/{project_id}/pages/from-template
/projects/{project_id}/project-templates
/projects/{project_id}/skills
/projects/{project_id}/skills/import
/projects/{project_id}/whiteboards
/public/forms/{token}/submissions
/public/sites/{slug}/visits
/rows/{row_id}/conversation
/sample-workspace
/shared-pages/{grant_id}/pages/{page_id}/discussions
/shared-pages/{grant_id}/pages/{page_id}/discussions/{thread_id}/replies
/scheduled-messages/{scheduled_id}/send
/skill-versions/{version_id}/approve
/skill-versions/{version_id}/comments
/skill-versions/{version_id}/request-changes
/skill-versions/{version_id}/withdraw
/skills/{skill_id}/duplicate
/skills/{skill_id}/import
/skills/{skill_id}/propose
/skills/{skill_id}/purge
/skills/{skill_id}/restore
/skills/{skill_id}/rollback
/skills/{skill_id}/suspend
/skills/{skill_id}/trash
/skills/{skill_id}/usage
/atlassian-imports/{import_id}/cancel
/atlassian-imports/{import_id}/confirm
/atlassian-imports/{import_id}/parity
/atlassian-imports/{import_id}/read-again
/atlassian-imports/{import_id}/remove
/slack-imports/{import_id}/cancel
/slack-imports/{import_id}/confirm
/slack-imports/{import_id}/remove
/synced-blocks/{block_id}/detach
/synced-blocks/{block_id}/revisions/{revision_id}/restore
/trash/{kind}/{target_id}
/trash/{kind}/{target_id}/restore
/unrouted-items/{unrouted_id}/file
/webhooks/{webhook_id}/secret
/whiteboards/{whiteboard_id}/images
/whiteboards/{whiteboard_id}/images/{attachment_id}/copy
/whiteboards/{whiteboard_id}/move
/whiteboards/{whiteboard_id}/purge
/whiteboards/{whiteboard_id}/restore
/workspaces
/workspaces/{workspace_id}/access-reviews
/workspaces/{workspace_id}/access-reviews/entries/{entry_id}
/workspaces/{workspace_id}/agents
/workspaces/{workspace_id}/atlassian-imports
/workspaces/{workspace_id}/atlassian-imports/from-server
/workspaces/{workspace_id}/automation-rules
/workspaces/{workspace_id}/automation-webhooks
/workspaces/{workspace_id}/bots
/workspaces/{workspace_id}/connections
/workspaces/{workspace_id}/direct-conversations
/workspaces/{workspace_id}/emoji
/workspaces/{workspace_id}/exports
/workspaces/{workspace_id}/favourites
/workspaces/{workspace_id}/favourites/restore
/workspaces/{workspace_id}/gifs
/workspaces/{workspace_id}/guests
/workspaces/{workspace_id}/guests/{user_id}/conversion
/workspaces/{workspace_id}/invites
/workspaces/{workspace_id}/invites/bulk
/workspaces/{workspace_id}/invites/preview
/workspaces/{workspace_id}/invites/{invite_id}/regenerate
/workspaces/{workspace_id}/levels
/workspaces/{workspace_id}/groups
/workspaces/{workspace_id}/groups/{group_id}/preview
/workspaces/{workspace_id}/mention-groups
/workspaces/{workspace_id}/models/{slot}/test
/workspaces/{workspace_id}/projects
/workspaces/{workspace_id}/search/reindex
/workspaces/{workspace_id}/settings/preview
/workspaces/{workspace_id}/slack-imports
/workspaces/{workspace_id}/snippets
"""
