---
title: A self-hosted MCP server that respects permissions
nav: What an agent can see
description: The same question asked by three agents on one Syna server, with the results of each. What they find, what they are refused and what the audit log records.
---

An agent with a key to your knowledge base should not know more than the person it works for. This page shows what that means in Syna: three agents, one server, the same calls, and what each got back. You can repeat it in a few minutes.

## The setup

The server ran Syna 0.1.0 with the [sample company](../quick-start.md#3-load-the-sample-company), Larchwood. Daniel is an editor with clearance up to Restricted. Priya is a viewer with clearance up to Internal. We made three tokens:

| Agent | Acts as | Its token |
| --- | --- | --- |
| A | Daniel | Can write |
| B | Daniel | Can write, capped at the Internal level |
| C | Priya | Read-only |

Each agent then made the same four calls to `/mcp`.

## What came back

| Call | A: Daniel | B: Daniel, capped | C: Priya, read-only |
| --- | --- | --- | --- |
| `tools/list` | 132 tools | 132 tools | 50 tools, none that writes |
| `search` for "harbourline renewal" | 10 results on the first page, 9 of them Restricted | Internal results only | Internal results only |
| `get_page` on the Restricted contract summary | The page | `page.not_found` | `page.not_found` |
| `create_page` | Created | Created, at the Internal level | `tool.not_found` |

Three things to notice.

**The cap is on the token, not on the person.** Agents A and B both act as Daniel. B cannot open what Daniel can, because its token stops at Internal. You can give an assistant less than you have.

**A refusal does not say that something is there.** We also asked B and C for a page id that we made up. The answer was the same, word for word, as for the contract they may not read:

```text
Error page.not_found: Page not found
```

An agent, or whoever reads its log, cannot tell a secret page from one that does not exist.

**A read-only token does not see the tools that write.** They are missing from the list, so the model does not try them. If it calls one anyway, the server refuses.

## What the audit log says

Each page the agents wrote left an entry that names the person, the token and the tool. Shortened, it reads:

```json
{
  "action": "mcp.write",
  "outcome": "success",
  "actor": { "name": "Daniel Okafor", "token_name": "daniel capped" },
  "target_type": "page",
  "metadata": { "tool": "create_page" }
}
```

See [Audit log](../admin/audit.md).

## Repeat it

1. Follow the [quick start](../quick-start.md) up to the sample company.
2. Sign in as Daniel, then as Priya, and make the tokens in **Settings, Agents and apps**, under **Advanced**.
3. Ask for the same words with each token:

```bash
curl -s http://localhost/mcp \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":{"query":"harbourline renewal"}}}'
```

Claude, ChatGPT, Cursor and any other MCP client get the same answers as `curl`. To connect one, see [Agent server](../develop/agent-server.md#connect-a-client).

## Where the limits are

- The rule covers what Syna hands out. Once an agent has read something, what it does with it depends on the agent and on its model provider. [What leaves the instance](../concepts/what-leaves.md) explains how to keep the most sensitive levels away from outside models.
- Text written by others can try to give an agent orders. Syna marks what it returns as untrusted content, and the agent still has to treat it that way. A narrow token limits the damage.
- Conversations stay closed unless the token was made with the conversations option.

The full rule is in [Roles, levels and projects](../concepts/access.md).
