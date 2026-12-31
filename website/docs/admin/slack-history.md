---
title: Import Slack channels, threads and message history
nav: History of Slack
description: Bring the channels of a Slack export into the conversations of a workspace, choose who can read them, and take them out again.
---

An owner or an admin of a workspace can bring in the history of a Slack workspace from the official export. The messages become conversations of Syna, with their authors, dates, threads and reactions. This is a one time move. To keep reading channels that stay in Slack, use the [Slack connector](../connectors/slack.md).

## Get the archive

In Slack, open the settings of the workspace, choose **Import/Export data** and export the dates you need. Slack sends an email with a zip. Keep it as it is: Syna reads `channels.json`, `users.json` and the folder of each channel, plus `groups.json`, `mpims.json` and `dms.json` when your plan of Slack includes them.

## Preview and choose

Open **Settings, Chat and calls**, then **Import** beside **History of Slack**, and drop the zip. Syna reads it in the background and writes nothing yet. You then see how many channels, people and messages there are, between which dates, and what will stay out.

- **Public channels** are already chosen. Each one becomes a channel of the project and the [level](projects-and-levels.md) you pick, readable by whoever opens that project at that level. Beside each channel you see how many people that is.
- **Private channels and direct messages** are not chosen. Tell the people involved before you bring one in. It becomes a private channel, open only to the people who were in it and whose account here has the same email as in Slack. Beside each one you see who gets in and who stays out. If you were not in it, you cannot open it, and you see only its people and the number of messages, not its name. One that nobody can enter is left out, and the preview says how many there are.
- **Who is who** proposes the members with the same email. You can correct it. Matching someone by hand puts their name on the messages and opens no private conversation, not even to them. Nobody is invited and no account is created: the messages of the others keep the name they had, marked **from Slack**.

Only the person who uploaded an archive sees this preview. The other admins see that the import exists, and can remove it.

If someone uses another email here than in Slack, they stay out of their old private conversations. To let them in, have them join with an account of the email they use in Slack before you import. Who gets in is checked again when the messages come in. After that, a manager of the channel can add people as in any private channel.

An account belongs to whoever opened the invitation sent to its email. Send invitations by email rather than passing the link around, so that each person gets their own.

## What comes in

| In Slack | In Syna |
| --- | --- |
| Author, date, edits | Kept. Every message is marked **from Slack**, because its author is what the archive says. |
| Threads, reactions, pins | Kept. Reactions of people who are not members are counted, with their names. At most 100 pins for each channel, the latest. |
| Bold, lists, code, quotes, links | Converted to the formatting of Syna. |
| Mentions of people and channels | Links to the member or to the channel, when it came in too. Otherwise the name. `@channel` and `@here` are plain text. |
| Links between messages | Links to the same message in Syna, when it came in too. |
| Files | Fetched from Slack if the link in the archive still answers and the file is within the upload limit of the server. Otherwise the name of the file stays in the message. |
| Joins, renames and other notices | Left out. |

Nobody gets a notification, nothing is marked as unread, and no automation, agent, webhook or bot starts. Search, Ask and agents find the messages with the same access rules as any other conversation. They read them as text from Slack, not as something the member wrote in Syna, because the words are those of the archive. An [agent](agents.md) of the workspace reads a private conversation brought from Slack only after someone in it adds the agent.

A channel opens to people once all its messages are in.

## If it stops, or if you do it twice

An import that is interrupted goes on by itself. If it fails, the page says why, and **Resume** goes on from there. Importing the same archive again, or a later one of the same Slack workspace, adds only what is missing. The new messages take their place by date in the same channels. They stay in the project and at the level of the earlier import, so nobody else gets to read them. A conversation that you can no longer open, or a private one that someone else has joined since, is left as it is.

The uploaded zip is deleted when the import ends, when you discard it, or after 14 days without a choice.

## Remove an import

**Remove the import** deletes for good everything it brought in: messages, reactions, files and their traces in search. What people wrote afterwards stays, and so does a conversation where they wrote. Backups keep the messages until they rotate.

## Size

An archive can be as large as the other imports accept (500 MB unless the server says otherwise). On a common server 200,000 messages are read in a few seconds and take about five minutes to come in. If an export was put together by hand and the files of a channel cover the same period with more than 100,000 messages, Syna refuses it rather than lose some.
