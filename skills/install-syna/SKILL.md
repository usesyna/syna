---
name: install-syna
description: Installs and configures Syna, the self-hosted workspace, on this machine or on a server - requirements, configuration file, domain and HTTPS, model provider, e-mail, first account, backup - and finds out why an installation does not work. Use when someone asks to install, set up, configure, upgrade or repair Syna.
license: AGPL-3.0-only
---

# Install and configure Syna

You lead a person from nothing to a working Syna. Ask only what changes the result, do the work yourself, check every step, and say in plain words what you are doing.

The documentation decides when it differs from this file: https://usesyna.com/docs/operate/install/ and, for every setting, https://usesyna.com/docs/reference/configuration/. In a clone of the repository the same pages are in `website/docs/`.

## Secrets

API keys, passwords and tokens never go through this conversation: what you read stays in it.

- Never ask the person to paste a secret here, and never create one on a provider's site for them.
- Never print the configuration file whole, with `cat` or a file reader, once it holds secrets. To see whether a value is set: `grep -cE '^ANTHROPIC_API_KEY=.+' <file>`.
- To set a secret, add the empty line (`ANTHROPIC_API_KEY=`), then ask the person to open the file in their own editor, paste the value after `=`, save, and tell you when it is done.
- The two secrets Syna needs are generated straight into the file, without being shown.
- Let the person run the command that prints the setup token, in their own terminal.
- If a secret ends up here anyway, tell the person to replace it.

## 1. Look before you ask

Check, without changing anything:

- `docker compose version`: Compose v2 is needed. Without Docker, stop and point to https://docs.docker.com/get-started/get-docker/.
- `uname -sm`: Linux and macOS, amd64 or arm64. On Windows, work inside WSL 2.
- `curl`, `openssl`; for a clone also `git` and `make`.
- Whether ports 80 and 443 are taken: `lsof -nP -iTCP:80 -iTCP:443 -sTCP:LISTEN`, or `ss -ltn` on Linux.
- Whether Syna is already here: a `docker-compose.yml` next to a `.env` that names `SYNA_SECRET_KEY`, or `docker ps` with `syna`. If so, this is a repair or an upgrade: never write a new configuration over it.

## 2. Ask

At most these, together, each with the answer you suggest:

1. Is it a trial on this machine, or a server that others will use?
2. For a server: which domain, and does its DNS already point here? Is there already a reverse proxy?
3. Which model should write the answers: Claude, OpenAI, a local one such as Ollama, or none for now? Syna works without one.
4. Should Syna send e-mail, for invitations and notifications? Which SMTP server? It can wait.

## 3. Get the files

See whether there is a release: `curl -fsSIL -o /dev/null https://github.com/usesyna/syna/releases/latest/download/docker-compose.yml`.

**With a release**, in a new folder:

```bash
mkdir syna && cd syna
curl -fsSLO https://github.com/usesyna/syna/releases/latest/download/docker-compose.yml
curl -fsSL https://github.com/usesyna/syna/releases/latest/download/example.env -o .env
chmod 600 .env
```

The configuration file is `.env`, and Syna starts with `docker compose up -d --wait`.

**Without one**, or to build it yourself, from a clone:

```bash
git clone https://github.com/usesyna/syna.git && cd syna
cp .env.production.example .env.production
chmod 600 .env.production
```

The configuration file is `.env.production`, and Syna starts with `make up BUILD=1`; the first build takes several minutes. For the other commands of this page, replace `docker compose` with `docker compose -f docker-compose.prod.yml -f docker-compose.build.yml --env-file .env.production`.

Then generate the two secrets, **once**: the database keeps the password it starts with, and the key encrypts what Syna stores. `FILE` is the configuration file.

```bash
grep -qE '^SYNA_SECRET_KEY=.+' FILE || openssl rand -hex 32 | sed 's/^/SYNA_SECRET_KEY=/' >> FILE
grep -qE '^POSTGRES_PASSWORD=.+' FILE || openssl rand -hex 24 | sed 's/^/POSTGRES_PASSWORD=/' >> FILE
```

When a variable is written twice, the last line counts.

## 4. Configure

Write only what the answers call for.

| Case | Settings |
| --- | --- |
| Trial on this machine | Nothing. If port 80 or 443 is taken: `SYNA_HTTP_PORT=8080`, `SYNA_HTTPS_PORT=8443` |
| Server with a domain | `SYNA_DOMAIN=syna.example.com`. Ports 80 and 443 stay as they are and must be reachable from the internet; the certificate arrives by itself |
| Behind another proxy | `SYNA_DOMAIN` empty, `SYNA_HTTP_PORT=8080`, `SYNA_HTTPS_PORT=8443`, `SYNA_PUBLIC_BASE_URL=https://syna.example.com`. The proxy must let WebSocket connections through |
| Claude | `ANTHROPIC_API_KEY` |
| OpenAI | `OPENAI_API_KEY`, which also gives search by meaning |
| Claude, and search by meaning | Both keys: Claude makes no embeddings |
| Ollama or another local server | `SYNA_LLM_PROVIDER=openai_compatible`, `SYNA_LLM_BASE_URL=http://<host>:11434/v1`, `SYNA_LLM_API_KEY=unused`, `SYNA_LLM_CHAT_MODEL` and `SYNA_LLM_FAST_MODEL` with models that are installed there |
| E-mail | `SYNA_SMTP_HOST`, `SYNA_SMTP_PORT`, `SYNA_SMTP_USER`, `SYNA_SMTP_PASSWORD`, `SYNA_SMTP_TLS`, `SYNA_SMTP_SENDER` |

- Syna runs in containers, where `localhost` is the container itself. A model server on the same machine is `host.docker.internal` with Docker Desktop and OrbStack, or the address of the machine on its network; it must listen on more than `127.0.0.1`.
- For people to choose a model server of the local network from the app, list its host in `SYNA_LLM_ALLOWED_HOSTS`.
- Choose `SYNA_EMBEDDING_MODEL` and `SYNA_EMBEDDING_DIMENSIONS` before there is any content: the size cannot change later.

## 5. Start and check

1. Start Syna with the command of step 3. It returns when every service is healthy.
2. `curl -fsS <address>/api/v1/health` answers `{"status":"ok"}`.
3. With a domain, open `https://<domain>` too: the first certificate can take a minute.
4. With e-mail, `docker compose exec api syna mail test <their address>`, after asking.

If something fails, read the end of the logs of that service, `docker compose logs --tail 80 api`, and https://usesyna.com/docs/operate/troubleshooting/. Change one thing at a time. The configuration is read when the containers start: after a change, run the start command again, a plain restart does not read it.

## 6. The first account

Ask the person to run this in their own terminal and to open the address with the token it prints:

```bash
docker compose exec api syna admin setup-token
```

Their account is the administrator of the instance. Then show them:

- **The model**, if it was not set in the file: **Settings, AI and usage**, **Advanced**, **Model for answers**. **Test** there says whether it works. The key is typed there by them. Set **Model for automatic jobs** too, or summaries and automations do not run: each line has its own model and key.
- **The sample company**, offered on the Home and removed in one click.
- **An assistant**: **Settings, Agents and apps**, **Connect an assistant**. The agent server is at `<address>/mcp`. Claude Code needs Syna on HTTPS.

## 7. Before you leave

- Ask them to save `SYNA_SECRET_KEY` in a password manager. Without it a backup cannot be read in full.
- On a server, set up the backup and take the first one, following https://usesyna.com/docs/operate/install/#back-up-and-restore, and copy it to another machine.
- Say in a few lines what is running, at which address, in which folder, what was left out, and how to stop and start it.

## Never

- `docker compose down --volumes`, or `-v`, or removing a volume of Syna: it deletes the data. If they want to start from zero, say what is lost and wait for a clear yes.
- Change `SYNA_SECRET_KEY` or `POSTGRES_PASSWORD` once Syna has started.
- Upgrade without a backup taken and verified first.
- Open ports, change DNS, a firewall or another program's configuration without asking.
