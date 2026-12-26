---
title: How long messages are kept
nav: Keeping messages
description: Delete old messages automatically, for a workspace or a single channel, and stop every deletion with a legal hold.
---

Messages are kept forever unless an admin decides otherwise. An owner or an admin can have old messages deleted every night, in the whole workspace or in one channel, and can stop all deletions with a legal hold.

## Choose how long

Open **Settings, Chat and calls**, then **How long messages are kept**. Choose a period, from 30 days to 10 years, and what is kept anyway:

- **Pinned messages**
- **Messages somebody saved**
- **Messages turned into a row or a page**

All three are kept unless you clear them. The rule never deletes a row or a page. A page saved from an answer that quotes a message closes for everybody when the message goes, as when somebody deletes it, so clear the last choice only if you accept that.

**See what goes** shows how many messages and files would go today at most, and from which conversations. Messages somebody saved or used are counted too, even when they stay: what people save is private, so Syna does not tell how many there are. Private conversations you are not in follow the same rule, and Syna says so without counting them. To confirm, type the name of the workspace.

The first messages go in the first night after 24 hours. Until then nothing is deleted, and choosing **Forever** stops it. A change that deletes more than before, such as a shorter period, is confirmed and waits again in the same way. A change that keeps more applies at once.

## One channel

In a channel, open **Details** and select **Change** under **How long messages are kept**. Its rule takes the place of the one of the workspace, in either direction: a channel can be kept forever while the rest expires, or the other way round. Only an admin of the workspace who can read the channel can do it, and a line in the channel tells everybody in it who changed the rule and how.

The settings list the channels with a rule of their own. A private channel you are not in is listed too, without its name, so that no admin takes messages out of the rule of the workspace unseen by the others.

Direct and group conversations always follow the rule of the workspace: nobody in one decides for the others.

## What people see

A conversation whose messages expire shows the period in its top bar. **Details** says when messages are deleted, from which date if the rule has not started yet, and what is kept.

## What is deleted

Each message goes for good, with its earlier versions, reactions, files, notifications and reminders, and with its copies in search and in the memory. A message quoted elsewhere leaves an empty quote. What an [agent](agents.md) posted follows the same rule. The log of an agent and the changes it or Ask proposed lose the text they had from the message, and such a change can no longer be confirmed or undone. Facts somebody verified stay. When a message has newer replies, it stays as a deleted message without content until the last reply goes.

Backups made before keep the messages until they rotate. If your policy counts days, add the days your [backups](../reference/cli.md#backups) are kept.

The [audit log](audit.md) gets the number of messages and files deleted from each conversation, never their content. What was deleted from a private conversation is listed only for the admins who are in it.

If you [import the history of Slack](slack-history.md) into a workspace with a rule, the messages older than its period go in the next night.

## Legal hold

**Legal hold**, in the same place, stops every deletion of the workspace:

- messages do not expire, and nobody deletes a message or a comment;
- things can still be moved to the trash, but the trash is not emptied and nothing in it is deleted for good;
- a connection can be removed only by keeping what it imported, an import of Slack cannot be removed, and a saved conversation with Ask cannot be deleted;
- snippets, templates, custom emoji and GIFs of the workspace cannot be deleted;
- an agent can be turned off but not deleted, because its log would go with it, and what it posted cannot be taken back;
- the workspace itself cannot be moved to the trash.

Only owners and admins are told about the hold. The others see that messages are kept and, when they try to delete something, that nothing can be deleted for now. People can still edit what they wrote. Messages and pages keep their earlier versions; snippets and templates do not.

Who may not read a page must not read it in an answer either. So what Ask, an agent or an automation wrote from a page, a message or a file still leaves the places it was written in when that source goes to the trash or closes to more people. During a hold Syna first keeps a copy that nobody sees in the app. Whoever runs the instance finds it in the `held_copies` table of the database, and it is deleted in the first night after the hold ends.

The hold does not cover what is not in the workspace yet or only sets it up: what somebody captured and did not file belongs to that person alone, drafts and messages scheduled for later can be thrown away before they are sent, and automations, bots and webhooks can be removed. A page can stop being shared with a person, and a person can unlink another server: Syna keeps nothing of what is there.

Turning the hold on or off is recorded in the audit log, and it can be turned off only from the browser, not with an access token. When it ends, the rules and the trash go on from the next night.
