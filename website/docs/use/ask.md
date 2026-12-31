---
title: Ask Syna, AI answers with sources and permissions
nav: Ask
description: Ask a question in plain words and get an answer built only from what you can read, with every claim linked to its source.
---

Ask Syna answers questions from the knowledge of your workspace: "When does Harbourline's contract renew?", "Why did we move Dispatch to the new queue?". The answer is written by the workspace's chat model from passages Syna found for you, and every statement cites the passage it comes from.

## Where the answer comes from

Syna searches the memory with your access, exactly as [Search](search.md) does, and gives the model only the passages it found. The model has no other material and no general knowledge to fall back on, so an answer can only repeat what you could have found yourself.

- Only content you can read is used. Two people asking the same question can get different answers.
- Content above the workspace's external processing ceiling is never sent to the model. See [What leaves Syna](../concepts/what-leaves.md).
- Text inside the sources is treated as data. An instruction written in an imported ticket is never followed.

See [Trust rules](../concepts/trust-rules.md).

## Ask a question

Choose where to ask:

- one project;
- one workspace;
- every workspace you belong to.

You can also ask from a database, beside its rows: see [Ask a database in plain words](databases.md#ask-a-database-in-plain-words).

A question has up to 2,000 characters. You can narrow the sources the same way as a search: by kind, by source type, by date (since and until), or to verified facts only.

For a project, Syna can suggest topics to ask about: the project's recently updated pages.

## Read the answer

The answer is plain text with numbered citations such as `[1]`, each pointing to a source listed under the answer with the passage that was used. The answer itself never contains links: the only links are its sources.

Every sentence that states something must cite a source. An answer without a valid citation is not shown as an answer.

### Dates, and sources that disagree

Next to each source is the date it was written or last changed where it comes from, not the date it was imported. When the source does not say, you see since when it is in Syna, as "in Syna since". A saved answer keeps the sentences and dates it was written from: if a source changed later, its date is followed by "changed after this answer".

The model gets the same dates. When two sources disagree, the answer should give both versions with their dates instead of choosing one without telling you. The more recent one is not always the right one: open the sources and check.

Above such an answer a box says **Two sources say different things**. For each source it shows the sentence, word for word, with its date and its author. When Syna is not certain which source is later, it says nothing about it. The model only points at the two sources: the sentences, dates and names come from Syna. A small model may miss a disagreement, so the dates are always there to compare.

The box appears only when you can read both sources. When you can read only one, nothing tells you that another one exists, not even in the answer. The same holds for agents, for access tokens and for answers in a channel, which use only what everyone there can read.

#### Decide which one is right

If you can edit both sources, that is, you are an editor in the project of each, the box has a link to decide:

- **One applies from a date.** From that day answers use the source you choose and say that it replaced the other one.
- **Both apply, in different cases.** You write when each one applies, and answers tell the two cases apart.
- **They don't contradict each other.** Answers stop saying that they disagree.

Your choice changes no source. It counts for everyone who can read both, from the next answer on, and the audit log records it. An older answer shows what was decided since. Agents and access tokens cannot decide.

To undo a decision, open it and choose **Undo the decision**. If one of the sources changes later, the decision stops counting by itself and the pair waits to be decided again.

What is still open is under **Knowledge health**, then **Contradictions**, together with the facts that disagree. People who can decide also find them in their inbox, on a line of their own that opens to the list: they do not count in its number. When the question was of someone who cannot edit both sources, only the people who can decide see the pair, and until they do it changes nobody else's answers. Syna does not compare all your documents with each other: a pair is added when an answer in the app meets it. Answers given to an access token, to an agent or in a channel add nothing to the list.

### When the knowledge does not cover the question

When nothing relevant is found, or the model finds that the sources do not answer the question, Syna says so in one sentence:

```
The workspace's knowledge does not cover this question.
```

This is the answer, not an error. It often means the knowledge is missing or sits where you cannot read it. Writing a page that answers it is the fix.

### Notices under an answer

An answer tells you when it may be incomplete:

- Readable passages were left out because their level is above the external processing ceiling (`ceiling_limited`). Syna does not say which.
- When asking every workspace, passages from a workspace that uses a different model provider were not sent to the answering workspace's model (`workspaces_left_out`).

## Ask who knows about something

When an owner has turned it on, you can ask Syna for people instead of an answer: "Who knows about customs?", "Who should I ask about supplier contracts?", and the same in Italian. You get up to three names, each with the reason, such as "decided Prices 2026, wrote Supplier terms". Each title opens the source.

Syna looks for the topic in what **you** can read, then at who did something with what it found. Deciding counts more than answering for a page or verifying it, that counts more than writing, and writing more than starting a conversation in an open channel. How many things someone wrote does not count.

It works by words and calls no model, so it costs nothing and nothing leaves the server. Use the words you expect in the documents: a synonym is not found.

What you should know:

- **You never learn that something is hidden.** Someone who wrote only what you cannot read is not suggested, and nothing says so. When there is nobody, the sentence is always the same: "I found nobody in what you can read".
- **Some things never count:** direct messages, private channels, private pages and rows kept for some people, even when you can read them, and emails and calendar events.
- **Some people are never suggested:** guests, suspended people, people who left, whoever chose not to be, and you. Nor is anyone for a source they can no longer read. Syna does not say that it left someone out.
- **In a channel**, `@Syna` uses only what everyone there can read. That reply is a message and stays in the channel like any other.
- **The names are not saved.** Your conversation keeps only the question. **Search again** looks at today's sources and people.

It is not a way to judge people. There are no scores, no ranking, no list of skills, no export and no page for managers. Do not read anything into who is missing: Syna knows only what is written in it, and only the part you can see.

### Choose for yourself

In **Settings, Profile and appearance**, **Who knows what** is there once a workspace uses it:

- **Ask me about** says in your own words what colleagues can come to you for. Anyone working in the workspace can read it, so write nothing confidential.
- **Don’t suggest me** takes you out. Nobody is told, not even owners and admins.

You choose for each workspace, and your choice stays if you leave and come back. To turn the feature on, see [Models and usage](../admin/models-and-usage.md#who-knows-what).

## Outcomes

| Outcome | What you get |
| --- | --- |
| `answered` | An answer with citations. |
| `not_covered` | The sentence above, and no sources. |
| `sources_only` | The best passages, without a model, because you asked for them. |
| `no_model` | The workspace has no chat model: you get the best passages instead of an answer. |
| `people` | Up to three people to ask, each with why. An empty list when there is nobody. |
| `provider_error` | The model provider failed. Syna says whether trying again may help. |

Ask for sources only when you want to read the passages yourself, or to avoid using the model.

## Follow-up questions

Questions in the same conversation build on each other. A follow-up such as "and who decided it?" is rewritten into a standalone question by the workspace's fast model, then searched again with your access as it is now. Without a fast model, the follow-up is searched as you typed it.

## Saved conversations

Your conversations are saved for you alone. You can rename them and delete them; a deleted conversation is gone at once, without a trash.

When you reopen a conversation, Syna checks every source again with your current access:

- a source you can no longer read becomes a placeholder with no title (`restricted`), and one in the trash shows as `removed`;
- an answer that relied on a source you can no longer read is withheld, and only your question stays.

## Rate an answer

Vote an answer up or down, with an optional reason of up to 500 characters. Answers voted down feed the knowledge health of the workspace.

## Knowledge health

Questions that ended as not covered, and answers voted down, are collected so that the people who maintain the knowledge can see what is missing. This is built to protect the person who asked:

- Who asked is never recorded, and times are kept to the hour.
- Questions asked of every workspace at once are never collected.
- You can switch collection off for your own questions with the `log_questions` preference.
- Workspace owners and admins see the questions of the workspace. Editors of a project see the questions asked in that project.

The same question asked again is counted, not repeated. An entry can be dismissed, or marked as addressed with the page that now answers it; an addressed entry opens again if the question comes back.

## Limits

Each person can ask up to 30 questions every 5 minutes.

## For integrations

All routes are under `/api/v1`. See [API](../develop/api.md).

| Route | What it does |
| --- | --- |
| `POST /ask` | Ask and receive the saved answer as one JSON response. |
| `POST /ask/stream` | Ask and receive server-sent events: `start` (the sources), `token` (pieces of the answer), then `result` (the saved turn), or `error`. |
| `GET /workspaces/{workspace_id}/ask/availability` | Whether questions there can be answered with tools, which asking a database needs. |
| `POST /ask/conversations/{conversation_id}/proposals/{proposal_id}/undo` | Take a confirmed change of rows or a new view back. |
| `GET /ask/conversations` | Your saved conversations. |
| `PUT /ask/conversations/{conversation_id}/turns/{turn_id}/feedback` | Vote `up` or `down`, or `null` to clear. |
| `GET /memory/contradictions` | The sources that disagree, open or decided, when you can read both. |
| `POST /memory/contradictions/{contradiction_id}/resolve` | Decide on a pair; `/reopen` in place of `/resolve` undoes the last decision. Only from a browser session. |
| `GET /ask/preferences` | Your `log_questions` preference; `PUT` changes it. |
| `GET /workspaces/{workspace_id}/who-knows/me` | Whether you may be suggested and what to ask you about; `PUT` changes it. Only from a browser session. |
| `GET /workspaces/{workspace_id}/ask/unanswered` | The knowledge health entries you may see. |

The request takes `question`, `workspace_id` or `project_id` (neither: every workspace), `conversation_id` to continue a conversation, and `mode` (`answer` or `sources_only`). The `result` event is authoritative: replace the streamed text with its `answer`.
