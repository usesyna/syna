---
title: Security and hardening
nav: Security
description: What the production stack already does to protect an instance, and the settings an operator should review before people put real content in it.
---

## Checklist

- Set a real `SYNA_SECRET_KEY` and keep a copy apart from your backups, which never contain it.
- Serve Syna over HTTPS: set `SYNA_DOMAIN`, or put it behind a proxy that terminates TLS and set `SYNA_PUBLIC_BASE_URL` to the https address.
- Leave `SYNA_CORS_ORIGINS`, `SYNA_LLM_ALLOWED_HOSTS`, `SYNA_CONNECTOR_ALLOWED_HOSTS`, `SYNA_OIDC_ALLOWED_HOSTS`, `SYNA_BOT_ALLOWED_HOSTS`, `SYNA_LINKED_ALLOWED_HOSTS` and `SYNA_PUSH_SERVICE_HOSTS` empty unless you need them, and list exact hosts when you do.
- Turn on two-step verification for the instance admin, and require it in company workspaces.
- Decide whether public links are allowed at all (`SYNA_PUBLIC_LINKS_ENABLED`) and whether the agent server is on.
- Back up the database, the file store and the secret key.

## The secret key

`SYNA_SECRET_KEY` encrypts the secrets Syna stores: model provider keys, connection credentials, single sign-on client secrets, members' two-step verification, public links, the secrets of bots' outgoing events and of incoming webhooks, push subscription keys and the keys of [linked servers](../admin/other-servers.md). The production containers refuse to start with an empty key or with the development default, and the API refuses the development default whenever `SYNA_PUBLIC_BASE_URL` is https.

The key cannot be changed on an existing database: the API checks at startup that it can decrypt the stored secrets and stops if it cannot. Losing the key means none of these can be read again: provider keys and connection secrets must be entered again, and members' two-step verification, public links, bot and webhook secrets and push subscriptions are lost with it. A backup never contains the key: keep it apart, in a password manager.

## HTTPS, cookies and origins

With `SYNA_DOMAIN` set, the web service obtains and renews a certificate. The browser session is an httpOnly, `SameSite=Lax` cookie backed by a session row on the server, marked Secure when `SYNA_PUBLIC_BASE_URL` is https. Sessions last `SYNA_SESSION_LIFETIME_DAYS` (30 by default); people can see and end their sessions.

A write that carries the session cookie (`POST`, `PUT`, `PATCH`, `DELETE`) is refused when the browser says it comes from another origin than `SYNA_PUBLIC_BASE_URL`, `SYNA_CORS_ORIGINS` or the API's own host. Realtime connections check their origin the same way. Keep `SYNA_CORS_ORIGINS` empty unless another web app must call the API with credentials.

Sign-in attempts are throttled: after 5 failures for one email, or 20 from one address, within 15 minutes, further attempts are refused for a while.

## Behind another reverse proxy

Only the `web` service publishes ports; the database and the API are reachable only inside the stack. If you put Syna behind your own proxy:

- set `SYNA_PUBLIC_BASE_URL` to the address people open;
- forward WebSockets for `/api/v1/realtime/`, which collaborative pages and whiteboards use;
- enforce the same request body ceilings as the API: `SYNA_REQUEST_MAX_MB` for most requests, `SYNA_UPLOAD_MAX_MB` for uploads, 100 MB for the files of one capture (`/api/v1/capture/files`) and `SYNA_IMPORT_MAX_MB` for imports. The API refuses larger bodies as they arrive; the proxy should too;
- send every request to the one `api` process. It must not be scaled.

## Outgoing requests

Requests to destinations that someone chose (a workspace's model endpoint, a connection's source, an identity provider) must use https and resolve to public addresses. Private, loopback and link-local addresses are refused, which also blocks cloud metadata endpoints. The allow lists open exceptions for named hosts or address ranges:

| Setting | For |
| --- | --- |
| `SYNA_LLM_ALLOWED_HOSTS` | Model servers that workspace admins may point at |
| `SYNA_CONNECTOR_ALLOWED_HOSTS` | Sources on your network, such as an internal Jira or Git server |
| `SYNA_OIDC_ALLOWED_HOSTS` | An identity provider on your network (its issuer still needs https) |
| `SYNA_BOT_ALLOWED_HOSTS` | Addresses on this machine or your network where bots receive their events |
| `SYNA_LINKED_ALLOWED_HOSTS` | Other Syna servers on this machine or your network that people may link |
| `SYNA_PUSH_SERVICE_HOSTS` | Push services besides those of the major browsers (host names, or suffixes starting with a dot); listed names may be on a private network |

Plain http is accepted only for listed hosts, except for identity providers and the Git connector, which always need https. The Git connector never uses the environment's proxy; `SYNA_CONNECTOR_GIT_PROXY` gives it one, which then becomes responsible for refusing internal destinations.

## Accounts and tokens

- **Two-step verification**: authenticator codes plus backup codes for local accounts. A workspace can require it from its members; see [Two-step verification](../admin/two-step.md).
- **Passkeys**: an additional way to sign in to a local account that has a password; the person's device keeps the passkey and checks them at every use. A passkey does not turn two-step verification on and does not satisfy a workspace that requires it. Accounts that only use single sign-on cannot add one. Passkeys belong to the host name of `SYNA_PUBLIC_BASE_URL`: if that host name changes, every passkey stops working (passwords keep working, and people add new passkeys after signing in), and outside `localhost` they need `https`. `syna admin remove-passkeys <email>` removes a person's passkeys and ends the sessions opened with them. See [Your account](../use/account.md#passkeys).
- **Profile photos**: Syna stores one small square picture per person who adds one (PNG, JPEG or WebP, never SVG or GIF, at most 512 KB), shown only to the people who can see that person, and deletes it when the photo is replaced or removed or the account is deactivated.
- **Personal access tokens** act as their owner and can be narrowed to a workspace, some projects, a maximum level and read-only, with an expiry date. They are shown once and stored as a hash. Creating one needs a browser session and, with two-step verification on, a recent second step.
- **The app** signs in through the browser of the device, so passwords, single sign-on and two-step verification work as they do on the website. It holds a token good for 15 minutes and one that renews it, kept in the keychain of the device (the keystore on Android) and replaced at every use; one used again within 60 seconds gets the same tokens, for an answer lost on the way, and later than that signs the device out. Letting the app in asks for the second step of whoever has one and has not confirmed it recently, and 90 days after the person signed in the device asks them to do it again, however much it is used. Each device is listed in **Settings, Security**, where the person can end it. The app needs nothing in `SYNA_CORS_ORIGINS`: do not add its addresses there.
- **The lock of the app** is a choice of each person, off by default, in **Settings, Security**, **This phone**: the app asks for the face, the finger or the code of the phone, as soon as they leave it or after a time. While it is locked no page of a server runs or can be read, and the list of open apps shows nothing of it. What is shared to Syna from another app waits on the phone encrypted with a key in its keychain or keystore, and the part of the app that receives it never holds the tokens of the person. A `syna://` link opens a page only on a server already in the app; for any other the app asks first.
- **Revocation** is immediate: suspending or removing a member revokes their tokens for that workspace, and deactivating an account ends its sessions and revokes all its tokens.

## Reading offline in the app

The app keeps on the device what the person opened, so that they can read it again without a network: home, conversations, pages with their images, and database rows as they were last shown. The website keeps nothing.

- **What is kept.** Only what was opened, at every confidentiality level: at most 300 answers of the server and 200 MB, the oldest removed first, nothing over 10 MB. Of the people of a workspace the names, photos and roles are kept, not their e-mail addresses or clearances. Whiteboards, HTML pages, the groups and the other lists of the administration, tokens, keys, invitations, exports, the audit log and the settings of connections are never kept.
- **How.** Encrypted, with a key for each server in the keychain of the device (the keystore on Android) and outside its backups. With the lock of the app on, it stays behind the lock.
- **When it is erased.** When the person signs out, removes the server from the app, or their session ends or is revoked, when their account is closed, and when an administrator turns off the app or this feature.
- **When access changes.** Each time the server is reached again, what was kept is hidden until the server gives it again: when the person opens it or, for the 50 most recent items and not on a metered connection, in the background. What they may no longer read is deleted.

**The limit to know: 7 days.** A device without a connection cannot be told that something changed. If you remove a person, or lower what they can read, while their phone is offline, they can still read what that phone had kept until it reaches the server, and for at most 7 days since it last did. After that it no longer opens, and an app left open closes what is on screen too. What an open app has in memory follows the same limits: without the server it opens again only what the server gave since it last came back, and nothing where reading offline is off. The page on screen stays until it is left, with what is being written in it. Notifications and widgets that reach the server meanwhile do not make the days start again: only the app does, when it asks for everything again. If that is too long for your organization, turn off **Reading in the app without a network** in **Settings, Accounts and sign-in** (`app_offline_enabled`): devices erase what they kept as soon as the app reaches the server, or within about 5 minutes if it is open, and keep nothing more. A phone that is offline at that moment follows the same 7 days.

**What is written offline** waits on the device, encrypted, and leaves once when the server answers: messages, captures, and the text someone was typing in a page when the network fell, which is not sent but can be copied. The paragraph around it, which may hold words of others, opens only once the server says that the page may still be read, and is deleted if it may not or after 7 days: then only what the person surely typed is left. The same goes for a title, a cell or the source of an HTML page: all of it is theirs where there was nothing before. After 30 days it is no longer sent by itself, and the app says so. If the session ends first, it cannot be read until the same person signs in again on that device, and is deleted after 30 days. Removing the server from the app deletes it at once.

## Features you can switch off

- **Public links.** `SYNA_PUBLIC_LINKS_ENABLED=false` forbids them on the whole instance and makes every existing link unavailable. Otherwise each workspace decides, and company workspaces start with them off. See [Public links](../admin/public-links.md).
- **The agent server.** The instance setting `mcp_enabled` turns `/mcp` off for everyone. An instance admin turns it off and on in **Settings, AI and agents**, **Connection for assistants** under **Advanced**, or with `PATCH /api/v1/instance/settings` (recorded as `instance.change_settings`). Tokens are kept while it is off, and work again once it is back on. When it is on, each token may send `SYNA_MCP_RATE_LIMIT_PER_MINUTE` requests a minute (120 by default).
- **Sending content to a model.** Each workspace sets an external processing ceiling, or uses no model at all. See [What leaves the instance](../concepts/what-leaves.md).
- **Notifications on devices.** The instance setting `push_enabled` stops them all, and an empty `SYNA_PUSH_RELAY_URL` only those of the app. See [What leaves the instance](../concepts/what-leaves.md#notifications-on-phones).
- **Reading offline in the app.** The instance setting `app_offline_enabled`. See [Reading offline in the app](#reading-offline-in-the-app).

## Untrusted input

- Text from connectors, webhooks and the ingest API is treated as data in every prompt and labelled as untrusted for agents.
- Uploaded files are recognised by their content, not their name. Text extraction runs in a separate process, stopped after `SYNA_EXTRACT_TIMEOUT_SECONDS` and limited to `SYNA_EXTRACT_MEMORY_MB` of memory (enforced on Linux).
- Scans and photos are read in a separate process too, with no secrets in its environment, the same memory limit, a time limit per page and per file, and the lowest priority. Images over 100 million pixels are refused before they are opened.
- Imports are bounded by `SYNA_IMPORT_MAX_MB`, `SYNA_IMPORT_MAX_FILES` and `SYNA_IMPORT_MAX_UNPACKED_MB`.
- Collaborative editing disconnects clients that send oversized updates or too many messages: see `SYNA_REALTIME_MAX_UPDATE_BYTES` and the settings next to it in the [configuration reference](../reference/configuration.md#syna_realtime_max_update_bytes).
- The Git connector never checks out files or runs anything from a repository; see [Git](../connectors/git.md).
- The containers run as an unprivileged user.

## Audit

Sign-ins, membership, role, clearance, level and visibility changes, connection and token changes, agent writes and settings changes are recorded in an append-only audit log: the database refuses to update or delete its rows. See [Audit log](../admin/audit.md).
