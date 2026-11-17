---
title: Meeting transcripts connector
nav: Meeting transcripts
description: Import meeting transcripts from Fathom and Fireflies, or push them from any other tool, as one readable item per meeting.
---

The Meeting transcripts connector imports meetings as readable items: one meeting, one item, with its title, date, duration, participants, the summary and action items when the provider made them, the conversation labelled by speaker, and a link to the recording. It reads Fathom and Fireflies accounts, and accepts transcripts from any other tool. There are no write-back actions. For the setup steps and rules shared by all connections, see the [overview](index.md).

## Choose the confidentiality level first

A transcript holds everything that was said in a meeting, often more than anyone would put in a document. The connector does nothing special about it: the confidentiality level of the connection decides who can read the meetings, and so does the project it targets. Create the connection with a restricted level, and a project limited to the people who attended or need the content, and widen it only on purpose. Anything the connection imports is available to every person allowed to see that level, in search, in answers and through agents.

## Choose the provider

The setting Provider (`provider`) selects where transcripts come from.

| Provider | How meetings arrive |
| --- | --- |
| `fathom` | Read from the Fathom API with an API key, and pushed by a Fathom webhook as they are ready. |
| `fireflies` | Read from the Fireflies API with an API key, and pushed by a Fireflies webhook. |
| `generic` | Only pushed, by any tool, to the address of the connection. There is nothing to synchronize. |

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Provider (`provider`) | required | `fathom`, `fireflies` or `generic`. |
| Import from (`start_date`) | empty | Import only meetings held on or after this date. Empty imports every meeting of the account. Fathom and Fireflies only. |
| Authentication (`authentication`) | `signature` | `signature` or `bearer`. Generic provider only. See below. |
| Size limit (`max_payload_bytes`) | 5,242,880 (5 MB) | Largest transcript accepted from a sender, in bytes. Generic provider only. |

Secrets: API key (`api_key`) for `fathom` and `fireflies`, and Webhook secret (`webhook_secret`) to receive meetings in real time. The webhook secret is always required for `generic`, and must have at least 16 characters.

## What is imported

One item per meeting, identified by the id of the meeting in the provider (for `generic`, see below). The text of the item reads top to bottom:

```
Meeting on 2026-03-05 at 16:00 UTC, 45 minutes.

Participants: Maya Lindqvist, Daniel Okafor.

Recording: https://...

## Summary
...
## Action items
- [ ] Email the revised proposal (Maya Lindqvist)
## Transcript
**Maya Lindqvist** · 00:05
Let's revisit the budget. Starting with Q1.

**Daniel Okafor** · 1:02:03
Sounds good.
```

Consecutive lines of the same speaker read as one turn, with the time the turn started. Times are measured from the start of the recording. The date and time of the meeting are in UTC. The item links to the recording. For Fathom this is the address that needs an account, never the public share link. The metadata holds the provider, the participants, the start time, the duration and the number of action items.

A meeting whose transcript is not ready yet is not imported. It is picked up by the next synchronization or by the webhook.

## Restricted content

The connector never marks items as restricted and does nothing special about meetings. The project and the confidentiality level of the connection are the only rule for who can read them, which is why you should choose them before the first import (see above).

## Fathom

1. In Fathom open Settings, API Access and create an API key. Save it as `api_key`.
2. Still under API Access, add a webhook. The destination is the address shown in the connection, and the content to send must include the transcript, the summary and the action items. Copy the secret shown for the webhook (it starts with `whsec_`) and save it as `webhook_secret`.

A synchronization reads the meetings in stretches of ninety days (from Import from, or from the beginning of the account), saves its position after each stretch, and the next ones read again the last three days, because a transcript is ready some time after the meeting.

The webhook follows the Standard Webhooks scheme that Fathom documents. The headers `webhook-id`, `webhook-timestamp` and `webhook-signature` are checked (HMAC-SHA256 of `id.timestamp.body` with the decoded secret), and a request older than five minutes is refused. The `webhook-id` is the delivery identifier, so a replayed request does nothing. The webhook carries the whole meeting, so it needs no request to Fathom. A delivery without a transcript is ignored and the next synchronization brings the meeting.

## Fireflies

1. In Fireflies open Integrations, Fireflies API and copy the API key. Save it as `api_key`.
2. On the webhooks page of Fireflies (`https://app.fireflies.ai/integrations/api/webhook`) add the address shown in the connection. Subscribe to the events for a transcribed meeting (`meeting.transcribed`) and a summarized one (`meeting.summarized`), enter a signing secret and save the same secret as `webhook_secret`. Old (version 1) webhooks work too.

A synchronization reads the transcripts in stretches of ninety days, fifty at a time, and saves its position after each stretch. The next ones read again the last three days.

Every webhook request is checked against its `X-Hub-Signature` header (`sha256=` and the HMAC-SHA256 of the body with the signing secret). Fireflies sends no delivery identifier, so the transcript, the event and the reprocessing time make one: a retry is ignored, and a reprocessed meeting is read again. A request only names a transcript, so its content is read from the Fireflies API, which also means a replayed request can change nothing. Events other than transcribed and summarized are acknowledged and ignored.

## Any other tool: the generic provider

The tool sends a `POST` with a JSON body to the address shown in the connection.

- With the default `signature` authentication the body is signed with HMAC-SHA256 using the secret of the connection, and the hexadecimal result goes in `X-Syna-Signature` (a leading `sha256=` is accepted).
- With `bearer` the secret goes in `Authorization: Bearer <secret>`. This is simpler but exposes the secret in every request.
- The secret must have at least 16 characters.
- An optional `X-Syna-Delivery` header carries a unique identifier of the request. Without it a fingerprint of the body is used, so an identical request sent twice has no further effect.

```json
{
  "id": "optional stable identifier",
  "title": "Weekly sync",
  "started_at": "2026-03-05T16:00:00Z",
  "duration_seconds": 1800,
  "participants": ["Maya", {"name": "Daniel"}, {"email": "priya@example.com"}],
  "url": "https://recordings.example.com/weekly",
  "summary": "We shipped it.",
  "action_items": ["Write the notes", {"text": "Send the invoice", "assignee": "Daniel", "done": true}],
  "segments": [
    {"speaker": "Maya", "start": 3, "text": "Hello."},
    {"speaker": "Daniel", "start": "00:01:02", "text": "Thanks."}
  ]
}
```

Instead of `segments` the body may carry `"transcript"` as text: plain text (kept as it came), WebVTT or SRT. In subtitle files a voice tag (`<v Maya>`) gives the speaker, and when most lines read `Name: text` that is taken as the speaker too. Times, styling tags and notes are handled, and cues are joined into readable turns.

Required: `title`, and `started_at` (an ISO 8601 date and time, UTC when it has no offset) unless an `id` is given, plus `segments` or `transcript`. The identifier of the item is the given `id`. Without it, it is a hash of the title and the start time, so sending the same meeting again updates it, and two meetings with the same title on different days stay apart.

Answers: `401` not authenticated, `413` too large, `400` not JSON, `422` JSON that cannot become a meeting (the message says what to change).

A generic connection refuses to synchronize, on purpose. It cannot list what was sent to it, and a full synchronization would remove the transcripts it did not see again.

## Deletions

Fathom and Fireflies meetings deleted in the provider are removed from Syna only by a full synchronization.

## Limits

- Deleted meetings are removed only by a full synchronization.
- Fireflies and Fathom have their own rate limits. A sync that hits one stops and resumes by itself from the last saved stretch.
- Speakers are the names the provider gives. Unrecognised speakers appear as the provider labels them.
- The recording itself is never downloaded, only linked.
- Generic requests are limited to the Size limit (5 MB by default). The Syna address itself accepts bodies up to 16 MiB.
