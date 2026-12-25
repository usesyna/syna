---
title: Skills
description: Write instructions for agents once, have an admin review and approve them, and let Claude Code and other MCP clients use the approved version.
---

A skill tells agents how your team does one thing, such as writing release notes for a client or checking an invoice. It is a versioned package in the Agent Skills format: a `SKILL.md` file with a name, a description and instructions, plus optional files next to it, such as reference documents, scripts and small images.

Skills live in a project and have a confidentiality level, like pages. Everyone who can read the project at that level can read its skills. Skills are for agents that connect to Syna, such as Claude Code. [Ask Syna](ask.md) does not use them.

Skills are in the **Skills** tab of a project. The tab is shown in company workspaces and not in personal ones.

## Why there is a review

An agent follows a skill's instructions, and can run its scripts on the computers of your team. A skill is therefore reviewed before any agent receives it. Agents get only the approved version. A draft, or a version waiting for review, is never served to agents, over MCP or through the sync client. People who can read the skill can still read its drafts in Syna.

## Write a skill

Editors of the project create skills. Choose **New skill**, or **Import a zip** to start from an existing skill. A new skill starts as a draft at the default level of the project, or higher. It cannot be less confidential than the project.

In the editor you write:

- the name, which people see. Agents know the skill by a name derived from it, made of lowercase letters, digits and single hyphens, up to 64 characters.
- **When to use it**, up to 1,024 characters when you propose the skill (a draft may hold up to 4,096). It is the only sentence an agent reads to decide whether to open the skill, so say when to use it and when not to.
- the instructions, in Markdown.
- other files the instructions point to. Mention each script by its path, so agents know when to run it.

A skill holds `SKILL.md` and at most 100 other files, and 2 MB in all. A text file is at most 100 KB. Images may be PNG, JPEG, GIF or WebP, up to 512 KB each.

The draft is saved as you type, and earlier saves stay in its history. If someone else saves the draft in the meantime, Syna asks you to load their version instead of overwriting it.

### Import a zip

**Import a zip** takes a zip in the Agent Skills format: `SKILL.md` with `name` and `description` front matter at the root or in one folder, and the files beside it. The zip is at most 4 MB and 512 entries. Besides text files and PNG, JPEG, GIF or WebP images, it cannot contain archives or other binaries. A zip with problems is refused with every problem listed, so one fix is enough. On an existing skill, **Import new version from zip** replaces the draft and keeps its earlier saves.

## Propose, review and approve

When the draft is ready, someone with the editor role chooses **Propose for review**, at a browser, with a note about what changes. They can name a reviewer, or leave it to any admin of the project. Any admin of the project who can read the skill can approve it, including the person who wrote the proposal.

An admin of the project reads the proposal in the **Review** tab, file by file, as a diff against the published version. Images show before and after. The reviewer can comment on a line or a whole file. For each script, Syna adds a hint read from its text: whether it seems to touch files, open network connections or run other programs. It is a hint, not a guarantee.

To approve, the reviewer chooses **Approve and publish**: the whole version at once, whatever the number of files. Ticking **Read** on a file only helps to keep track of a long review. Approving needs a signed-in browser, not an access token, and applies to the exact content shown: if the proposal changed meanwhile, the approval is refused. The reviewer can also ask for changes, which sends the proposal back to its authors as a draft with a note.

When several skills wait, an admin approves them from the list with **Approve together**: a dialog shows each one with its files and scripts, with a link to read it, and leaves out the ones you untick. Scripts run on the computers of the people who use a skill, so open the ones you do not know.

In the review, **J** and **K** move between the files and **V** marks the open one as read. **Alt+A** approves and **Alt+R** asks for changes (**Option** on a Mac). A letter alone never decides.

The approved version is published. The **Versions** tab lists every version with who approved it and when. You can also:

- propose an earlier version again (a rollback), which needs a new approval,
- suspend a skill (admins), which stops Syna serving it at once, without an approval, because removing runs nothing. A client that synced it to disk removes its copy at its next sync, and a zip already uploaded to Claude.ai stays there until you remove it,
- move a skill to the trash, where it stays until the instance's trash period ends and can be restored.

A skill can also be duplicated into another project. The copy starts as a draft and needs its own approval.

The **Usage** tab shows which Claude Code installations have synced which version. For Claude.ai it shows only who downloaded a zip.

## Skills in project templates

When a workspace admin saves a project as a template, in **Project settings** under **Advanced**, **Include the skills** brings them along. A project made from the template gets each skill as a draft, taken from the approved version, or from the current draft when it was never approved. An admin has to approve it again before agents receive it. A private project's skills are never included, and whoever uses the template gets only the skills they can read, in the same workspace.

## How agents get skills

**Use them in your agents**, on the Skills tab, explains the options for your instance.

| Client | What it receives |
| --- | --- |
| Claude Code and other MCP clients with the skills extension | Instructions and scripts, listed straight from Syna, each file with the digest of the approved version. A new version arrives at the next listing. |
| MCP clients without the extension | Each skill as a prompt with its instructions. Scripts never travel this way. |
| The Syna client for Claude Code | The published skills written to disk, for sessions the extension does not reach, such as headless runs and CI. See [Claude Code](../develop/claude-code.md). |
| Claude.ai | A zip you download from Syna and upload in Claude.ai settings. Syna cannot update or remove it there. |

Over MCP, an agent reads a skill with `get_skill`, which takes the agent name of the skill (and a project id if several projects have a skill with that name) and returns `SKILL.md` or another file of the skill. The result says who approved the skill and when. It is the one kind of result that is not marked as untrusted, because an admin approved that exact content. See [Agent server](../develop/agent-server.md).

An agent with write access can also import a skill with `import_skill_zip`, either as a new skill of a project or as the new draft of an existing one. The zip is at most 4 MB, given as base64 or sent to an upload link from `create_upload_link`. The result is always a draft. A person still has to propose it, and an admin has to approve it.

A client sees at most 100 skills from one instance, and only skills of projects its token and the person can read. A person who leaves a project loses its skills at the next sync or listing.

## For integrations

Routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `GET /projects/{project_id}/skills`, `POST /projects/{project_id}/skills` | List the skills of a project, or create one. |
| `POST /projects/{project_id}/skills/import` | Create a skill from a zip. |
| `POST /skills/{skill_id}/import` | Replace the draft of a skill with a zip. |
| `POST /skills/{skill_id}/propose` | Propose the draft. Browser session only. |
| `POST /skill-versions/{version_id}/approve` | Approve a proposal. Admins, browser session only. |
