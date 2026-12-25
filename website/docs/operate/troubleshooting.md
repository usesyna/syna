---
title: Troubleshooting
description: Startup errors, sign-in problems, connections, search and answers: what each symptom means and what to do.
---

Start with `docker compose logs -f --tail 100` in the folder of the installation (`make logs` in a clone), and with **Settings, Status and usage** if you can sign in as the instance admin. Error messages in Syna say what happened and what to do; the sections below collect the common ones.

## The stack does not start

**`error: SYNA_SECRET_KEY is empty` or `is the development key`.** Every production container checks the key before starting. Generate one with `openssl rand -hex 32` and put it in `.env` (`.env.production` in a clone).

**`set POSTGRES_PASSWORD in the env file`.** Docker Compose stops before creating anything. Set `POSTGRES_PASSWORD` in `.env` (letters and digits only), and run the command from the folder that holds `docker-compose.yml` and `.env`.

**`password authentication failed for user "syna"`.** The database keeps the password it was first started with. This happens when the secrets were generated a second time: put the first password back in `.env`. If the instance is still empty, `docker compose down --volumes` deletes its data and lets you start again.

**`Missing .env.production`.** Only in a clone: the `make` targets need the file: `cp .env.production.example .env.production` and fill it in.

**`SYNA_SECRET_KEY cannot decrypt the secrets stored in this database`.** The API was started with a different key than the one this database was set up with, typically after a restore. Put back the original key. Changing it would make stored provider keys and connection secrets unreadable.

**`Cannot use the database`.** The API could not reach PostgreSQL or the migrations are not applied. Check `docker compose logs db migrate`; `docker compose up -d --wait` applies the migrations.

**The certificate is not issued.** With `SYNA_DOMAIN` set, the domain's DNS must point to the server and ports 80 and 443 must be reachable from the internet. Without a domain, leave `SYNA_DOMAIN` empty and use plain HTTP.

**Port 80 or 443 is in use.** Change `SYNA_HTTP_PORT` and `SYNA_HTTPS_PORT`. With a domain, keep 80 and 443, or put Syna behind the proxy that already uses them; see [Security](security.md#behind-another-reverse-proxy).

## First sign-in

**Where is the setup token?** Run `docker compose exec api syna admin setup-token`. It prints a new token, and the previous one stops working. If `SYNA_SETUP_TOKEN` is set, the token is that value. The API log also says `First-time setup is pending` at startup until the first account exists.

**`The instance is already set up`.** The first account exists. Ask the instance admin for an invitation, or promote an account from the command line: `syna admin promote <email>`.

## Signing in

**Too many attempts.** After 5 failed attempts for one email, or 20 from one address, within 15 minutes, sign-in is refused for a while, without checking the password. Resetting the password does not lift the block: wait until the earlier failures are older than 15 minutes, or restart the API, which clears the counters (they live in the API process).

**Lost two-step device.** Use a recovery code. Without one, an instance admin turns two-step verification off for that person, or the operator runs `syna admin reset-two-step <email>`.

**Single sign-on fails.** The sign-in page shows a code; see [Single sign-on](single-sign-on.md#when-sign-in-fails).

**A workspace says two-step verification is required.** The workspace requires it and the person has not turned it on. Their sessions and tokens do not reach that workspace until they do. A single sign-on session counts as satisfying it.

**A browser write is refused as cross-site.** `SYNA_PUBLIC_BASE_URL` does not match the address in the browser. Set it to the exact address people open, scheme and port included.

## Connections

The health sentence of each connection says what is wrong and how to fix it, for example `Stopped: GitHub rejected the access token: it is wrong, expired or revoked. Create a new token on GitHub and save it in the connection secrets.` After fixing the cause, retry the connection.

**A source on the company network is refused.** Connections reach https on public addresses only. Add the host or its range to `SYNA_CONNECTOR_ALLOWED_HOSTS` and run `make up` (or `prod up -d --wait`).

**Webhook deliveries are refused.** A `404` means the connection does not take deliveries right now: it is a draft, it is paused, or its connector takes no webhooks; only active connections and connections stopped in `error` receive them. A `401` means the signature or secret does not match: check that the secret saved in the connection matches the one on the source. The connection lists its last deliveries with their status, but records at most 20 rejected ones an hour, so a flood of bad requests is only partly listed. See the page of the [connector](../connectors/index.md).

## Search and answers

**Search says it matched words only.** No embedding model is configured, or the provider failed. See [Model providers](model-providers.md).

**New content is not found by meaning yet.** Embeddings are computed by the worker in the background. **Settings, Status and usage** shows the backlog. Check that the worker is healthy.

**An item is never embedded.** Its level is above the workspace's external processing ceiling. That is intended: it stays searchable by its words.

**Ask Syna says the knowledge does not cover the question.** Nothing the asker can read answers it, or the model found the sources insufficient. Check the scope of the question (project, workspace or all) and whether the asker can read the pages that should answer it.

**Rules are `waiting_for_model`.** No model is configured for the workspace. They start when one is.

## Rebuilding the search index

```bash
docker compose exec api syna search reindex
```

Add `--workspace <id>` for one workspace and `--embeddings` to compute every embedding again. The worker does the work in the background.

## The worker

The worker runs syncs, indexing, rules and imports. If nothing happens in the background, check that the `worker` service is healthy in `docker compose ps` and in **Settings, Status and usage**, where failed jobs show their error and can be retried.
