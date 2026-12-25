---
title: Claude Code
description: Connect Claude Code to a Syna project with one command, choose which hooks run, and know what the token it uses can reach.
---

The Claude Code integration connects the coding assistant Claude Code to one Syna project. It does two things. It adds Syna as an MCP server, so Claude Code can search and read your knowledge. And it can install hooks, small steps that run when a session starts or ends: loading project context, saving a note, keeping a diary of sessions, reporting tasks, and syncing approved [skills](../use/skills.md) to disk.

You do not need the integration to use Claude Code with Syna. A plain [agent server](agent-server.md) connection with your own token works too. The integration adds the hooks, and a token limited to one project.

## Requirements

- The agent server is on (`mcp_enabled`, see [Agent server](agent-server.md)).
- Your instance is reached over HTTPS. Hooks may run over a local address, but the MCP connection needs HTTPS.
- Python 3 on macOS or Linux, for the installer and the hooks. The installer does not run on native Windows.
- A recent Claude Code, for the MCP connection.
- You can read the project at the level you choose. For hooks that write, you need editor access to the project.

## Connect

Open **Settings, Agents and apps**, **Connect an assistant**, **Connect**, choose **Claude Code**, then choose:

| Choice | Meaning |
| --- | --- |
| Where it should work | **Only in this repository** installs into the repository where you run the command. **On the whole computer** applies to every folder without its own Syna install. |
| Workspace and project | The one project Claude Code works with. |
| Up to which level | The highest confidentiality level Claude Code may read. Reports are saved at this level. |
| What it does by itself in every session, under **Advanced** | The hooks to install, below. |

Syna then gives you a command, valid for 15 minutes and usable once. If you prefer, choose **Download the same files** and follow the `README.txt` in the archive instead. Run the command in a terminal, open the link it prints and check that the code matches the one in your terminal. Approve only an installation you started yourself. The installer merges the Syna settings into your Claude Code settings and keeps your other settings. To change the selection later, open Claude Code in **Connected apps**, choose **Change what it does by itself**, and run the new command in the same place.

If two-step verification is on, you may be asked to confirm it before a link is issued. Run `/mcp` in Claude Code to check the connection. With the context hook, Claude Code shows "Syna context" when you open it.

## The hooks

| Hook | What it does | What it sends |
| --- | --- | --- |
| Tells it about the project at the start | Loads key decisions, pinned pages and open tasks when Claude Code opens, up to 1,500 words within the token's access. | Nothing from your repository. |
| Keeps the skills up to date | Writes the approved skills of the project into your skills folder. Meant for headless sessions, the Agent SDK and CI. Claude Code also receives skills over MCP. | The versions of the skills installed. |
| Saves what it learned at the end | Saves a session note in the project when the session closes. | A summary, decisions and file paths written by Claude Code. |
| Keeps a diary of every session | Adds one row per session to a Claude Code sessions database, created on first use. | A summary, the repository name and the branch. |
| Brings your tasks and notifications | Adds TODOs and problems to a Claude Code tasks database of the project. Optionally alerts the readers of a channel you pick. | The titles of the reported tasks. |

The write hooks work by asking Claude Code to end a turn with a short fenced report. The summary, decisions, files and tasks come from that report, written by Claude Code, so read it in your session. The session diary also sends the session id, the repository name and the branch, which the hook reads on your computer, even if Claude Code wrote no report. Outside a Git repository it sends the name of the working folder instead and no branch.

## The token

The installer creates a personal access token for this installation. It is limited:

- to the one project you chose,
- to the level you chose, never above your own clearance,
- to read-only when you selected only the context and skills hooks. Any write hook makes it a read-write token,
- without the conversations option, so it never reads conversations.

You never copy the token by hand. It is written to a private file on your computer. While the installation runs, the token is short-lived (15 minutes) and is activated just before the installer writes its settings. When the installation finishes, Syna removes its expiry and retires the older tokens of the same place, so after that it does not expire. If the installation is interrupted, the short-lived token expires by itself. The downloadable setup files contain this token, so keep them private and delete them after installing. Open it in **Settings, Agents and apps**, **Connected apps**, and choose **Disconnect** at any time: it stops working at once.

Like every agent token, it acts as you and can never reach more than you can. Everything it writes is recorded in the audit log with the token and the client. See [Agent server](agent-server.md).

## Claude on the web and desktop

**Syna skill for Claude**, in **Settings, Agents and apps** under **Advanced**, is a small skill for Claude on the web or desktop, as a zip. It explains how to use your MCP connection: search before answering, cite sources, save decisions, respect levels. It contains no token and no workspace content. Upload the zip in Claude's skill settings.

## For integrations

The installer and the hooks use routes under `/api/v1/mcp/claude-code`: `install` to issue the link and exchange its approval, `hooks/context`, `hooks/finish`, `hooks/tasks`, `hooks/skills` to run the hooks, and `bindings` to list your installations. They need a browser session (setup) or the token of the installation (hooks), not an arbitrary token.
