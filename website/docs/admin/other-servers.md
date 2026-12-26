---
title: Links with other servers
nav: Other servers
description: Let people work on another Syna server from yours, or let other servers in, and what an admin of each side sees.
---

People with an account on two Syna servers can work on both from one window. Their own server makes the requests to the other one for them. There are two separate switches in Settings, Administration, Other servers. Both are off on a new server.

## Linking other servers

This decides whether the people of your server can add others.

- **No one**: the default.
- **Everyone, to any server**: only over https and at public addresses.
- **Everyone, but only to the servers I list**: one address per line, exact names. Subdomains are not included.

Your server never follows a redirect of the other one, connects only to the address it checked, and refuses private, local and cloud metadata addresses, also when a name resolves to one of them. To allow a server on your own network, the person who runs Syna lists its host in `SYNA_LINKED_ALLOWED_HOSTS`. Plain http is accepted for those hosts only.

What the other server answers is treated as untrusted. Pages are reduced to the blocks Syna knows, files are downloads or images, and nothing it sends can run in your origin. An answer can be 2 MB at most, the text of a page 4 MB and a file 200 MB, a person can make 300 requests a minute, and nothing that passes is stored.

## Links from other servers

This decides whether the people who have an account on your server can use it from elsewhere. A link gives no new access. It reaches a fixed list of routes, as that person, with their role, their level and their projects, and only the workspace they chose. It never reaches conversations, people, settings or sharing.

What a person changes through a link starts the rules of the database, like any change of theirs. It does not start the [agents](agents.md) that wait for a row to change.

The server on the other side sees what the person opens through it. If your content must stay on servers you run, leave this off.

## Ending links

| What happens | Effect |
| --- | --- |
| The person removes the server, or ends the link on the other side | That link ends |
| Password changed or reset on either server, also from the command line | The links of that person end |
| Signed out of the other devices, two-step verification reset by an admin, or passkeys removed from the command line | The links of that person end |
| Account deactivated on either server | The links of that person end |
| Linking turned off, or a host taken off the list | Those links end, and the other servers are told |
| Links from other servers turned off | Every link into this server ends |

Turning a switch on again does not bring links back: people link again.

## Audit

The audit log of the server records who linked which address, who removed it, and links that ended. On the other side it records who let another server in and when that ended. It never records what was read.
