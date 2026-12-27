---
title: What leaves the instance
description: Where your data lives, which requests leave your server and why, and how the external processing ceiling keeps the most sensitive content away from model providers.
---

Syna runs on your server. Its data stays in two places you control, and it contacts other systems only for the reasons listed below. Most are things you configure; maps and address lookup work from the start, and the operator can turn them off. The code contains no telemetry and no analytics.

## Where the data lives

- **The database**, PostgreSQL with pgvector: accounts, workspaces, pages, memory, search indexes, settings, the audit log and the usage ledger. Provider keys and connection secrets are stored encrypted with `SYNA_SECRET_KEY`.
- **The file store**, a local directory: uploaded files and attachments. In the production stack it is the Docker volume `storage`.

Both are part of every [backup](../operate/install.md#back-up-and-restore), together with the secret key.

## Requests that leave the instance

| To | When | What is sent |
| --- | --- | --- |
| The model provider of the workspace | Embedding content for search, answering a question, rewriting a follow-up question, running a rule that needs a model, filling a database property, testing the model settings | Text within the workspace's ceiling, as described below |
| The transcription endpoint | Someone sends a voice message, when the operator set `SYNA_TRANSCRIPTION_MODEL` | The recording, within the workspace's ceiling; in direct and group conversations, only when the workspace has no ceiling |
| The address lookup service, by default OpenStreetMap's Nominatim | A person or an agent asks to find an address for a database, for example **Find on the map** or **Find them on the map** | The text searched and the person's language, from your server; nothing when the database is above the ceiling. `SYNA_GEOCODER_URL` sets another service; empty turns the lookup off |
| The map tile service, by default OpenStreetMap | Someone opens a map | The reader's browser fetches the images of the area on screen directly, so the service sees their IP address and what they look at. `SYNA_MAP_TILES_URL` sets another service; empty turns maps off |
| YouTube, Vimeo, Loom, Figma, Google Maps, Google Drive and Docs | Someone opens a page, published ones included, that embeds one of their addresses | The reader's browser loads the frame directly from that service |
| The push service of a browser, chosen by its maker | Something is for a person who turned push on in that browser | The notification, encrypted for that browser, and the address or contact of your server |
| The relay of the Syna app, `push.usesyna.com`, then Apple or Google | Something is for a person who turned push on in the app | The notification, encrypted for that device: see [below](#notifications-on-phones). `SYNA_PUSH_RELAY_URL` sets another relay; empty turns this off |
| The sources of connections | Every sync, every webhook that needs the full object, every write-back action | The credentials of the connection and the requests its connector makes |
| Google, to connect an account | A person connects, uses or disconnects their Google account, when the operator set a Google OAuth client | Token, account and revocation requests to `oauth2.googleapis.com` and `openidconnect.googleapis.com`. The consent screen at `accounts.google.com` is opened by the person's browser. When an account is disconnected, Syna revokes the grant at Google unless another Syna user still uses it, and retries later if Google does not confirm. If the stored grant can no longer be read with the current `SYNA_SECRET_KEY`, Syna drops it without contacting Google |
| The Google Meet API | Someone starts a Google Meet call from a conversation | A request to `meet.googleapis.com` with that person's grant, to create a meeting; Syna posts the link it returns |
| The Google Calendar API | A Google Calendar connection that signs in with its owner's Google account is checked, lists calendars or syncs | Calendar requests to `www.googleapis.com` with that person's grant |
| Your identity provider | Single sign-on | The standard authorization code flow with PKCE |
| Anyone with a public link | When a workspace allows public links and someone publishes a page | The published pages, read-only |
| Your mail server | Invitations and notification e-mails, when the operator configured SMTP | The e-mail; whether it carries message text follows the person's and the workspace's choice |
| The push services of browsers | Push notifications to devices that turned them on | An encrypted notification; whether it carries message text follows the same choice |
| Public web pages | A link posted in a conversation (for its preview), a link card added to a page, or a link captured without its text | A request for the page; only its title, description and site name are kept for a preview. A card in a page also keeps a small copy of the page's picture, so readers never call the other site |
| The events address of a bot | Events of the conversations the bot is in, when an admin set an address | Signed events of those conversations |

A request to a destination someone chose, such as a model endpoint or a source, must use https and a public address. An operator can allow named hosts or address ranges on a private network: `SYNA_LLM_ALLOWED_HOSTS` for model servers, `SYNA_CONNECTOR_ALLOWED_HOSTS` for sources such as an internal Jira, `SYNA_OIDC_ALLOWED_HOSTS` for an identity provider, `SYNA_LINKED_ALLOWED_HOSTS` for [other Syna servers](../use/other-servers.md) people link. Calls to model providers never follow redirects.

## Notifications on phones

Apple and Google accept notifications for an app only from its publisher, so a Syna server cannot write to the Syna app by itself. It hands each notification to a small relay run by the publisher of the app, at `push.usesyna.com`, which passes it on. Its code is in the `relay` folder of the repository.

The notification is encrypted on your server with keys made on the device, one set for each server the person uses. It is opened on the device. The relay, Apple and Google never have those keys.

| Who | Can see | Cannot see |
| --- | --- | --- |
| The relay | The code Apple or Google gave to the device; the address of your server, or the contact in `SYNA_VAPID_SUBJECT`, its network address and its public key; when a notification passes and how large it is; a mark that tells whether two notifications to the same device are about the same place, without saying which. The network address of the device when notifications are turned on and each time the app renews its address, about once a week. From the code of the device it could tell which servers the same phone uses | Who the person is, who wrote, the text, the workspace, the page or conversation |
| Apple or Google | The device, which they know already; that a notification of the Syna app arrives, when and how large it is; for Apple, the same mark | Which server it comes from, and all that the relay cannot see |

The relay keeps no list of devices, servers or notifications. To stop abuse it counts requests, and those counts hold network addresses, and hashes of the keys of servers and of the codes of devices, for about a minute. The code of the device is sealed inside the address your server writes to, and only the relay can open it. An address that the app does not renew ends after 60 days. Its own log records only errors of Apple and Google, without addresses, devices or servers. It runs on Cloudflare, which handles its traffic as it does for any site and may keep technical data about the requests, such as network addresses, under its own terms.

A notification that does not reach the device within 4 hours is given up, by Apple and Google as well: it stays in the bell. When your server cannot hand one to the relay it tries again three times, in about 20 minutes.

When a device cannot open a notification, it says only that there is news in Syna. Once opened, the text is shown by the phone like that of any other app: whoever looks at the screen can read it, and the phone may keep it in its own list of notifications. How much text there is depends on **How much notifications show** in [Notifications](../use/notifications.md#notification-settings) and on what the workspace allows.

Nothing goes to the relay until an instance admin turns on `app_push_enabled` (see [the instance admin](../operate/instance-admin.md)) and a person turns notifications on in the app. Turned off on a device, its keys are deleted there: what was still on its way can no longer be opened.

## The model provider

Each workspace uses Anthropic or any OpenAI-compatible endpoint for answers and rules, and an OpenAI-compatible endpoint for embeddings. Instance defaults come from the environment; a workspace admin can choose different ones. A model server on your own network keeps every prompt inside it. See [Model providers](../operate/model-providers.md).

Every completion and embedding goes through one gateway. It applies the ceiling, then writes a usage ledger entry: workspace, person, feature, model, tokens and estimated cost. No other part of the code talks to a provider.

## The external processing ceiling

A workspace can set the highest level that may be sent to its model provider: **What AI can read**, in **Settings, AI and usage**. Content above it:

- is never embedded, so it is found by its words only;
- is never put in a prompt: Ask Syna leaves it out and says that readable sources were left out, without saying which;
- is skipped by rules, which record the reason.

The ceiling applies whatever the endpoint is, hosted or local. Raising or removing it needs a signed-in browser session and is recorded in the audit log. See [Models and usage](../admin/models-and-usage.md).

## Without any model

Syna works with no model key at all. Pages, databases, imports, connections and full-text search keep working. A search says that it matched words only, Ask Syna returns the best passages instead of an answer, and the rules that need a model wait until one is configured.
