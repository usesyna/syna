# Contributing to Syna

Thanks for helping. This page covers how to set up a development environment and how to send a change.

## Questions

Ask in [GitHub Discussions](https://github.com/usesyna/syna/discussions). Request features there too, one at a time, and vote for the ones you want. Use issues for bugs. Report security problems as described in [SECURITY.md](SECURITY.md), never in a public issue.

## Set up

The default local ports are PostgreSQL 5440, API 8010 and web 5180. The full guide is the Development section of the [README](../README.md#development).

You need Docker, [uv](https://docs.astral.sh/uv/), `make`, Node.js and pnpm.

```bash
make dev    # database, API, worker and web app with reload, on http://localhost:5180
make demo   # in another terminal, optional: demo accounts and a sample company
```

`make dev` needs no configuration. To change a setting, copy `.env.example` to `.env`.

### Each part on its own

```bash
uv sync                # create .venv with the backend and its development tools
make db-up             # start PostgreSQL with pgvector
make migrate           # apply the Alembic migrations
make api               # API with reload on http://localhost:8010
make worker            # background jobs worker, in another terminal
pnpm --dir frontend install
pnpm --dir frontend dev   # web app on http://localhost:5180
```

Checks to run before you open a pull request:

```bash
make lint              # formatting and lint rules (make format fixes them)
make test              # backend tests
pnpm --dir frontend lint && pnpm --dir frontend typecheck && pnpm --dir frontend test
```

If you change an endpoint or a schema, run `make openapi`, then `pnpm --dir frontend gen:api`, and commit the updated `backend/openapi.json` and `frontend/src/api/schema.d.ts`. If you change the database schema, add an Alembic revision.

## Connectors

A connector is one Python package with its tests and docs. Read [Writing a connector](https://usesyna.com/docs/develop/connectors) before you start.

## Branches and pull requests

1. Fork the repository and create a branch from `main`.
2. Keep one logical change per commit and one topic per pull request.
3. Open the pull request against `main` and fill in the template. CI must pass: the check to watch is `ci-ok`.
4. A maintainer adds the one `changelog:` label that places the change in the notes of the release.
5. A maintainer lets the checks of an outside contributor start, reviews the change and merges it once `ci-ok` passes and every comment is resolved. The pull request becomes one commit on `main`, with its title: write it as a commit message.

## Commit messages

One line, all lowercase, at most 15 words, starting with one of `feat:`, `bugfix:`, `hotfix:`, `chore:` or `refactor:`. For example: `bugfix: keep the cursor in place when a page reloads`.

## Licence

Syna is licensed under the [GNU AGPL-3.0](../LICENSE). Your contribution is released under the same licence and stays yours. Before the first one is merged you accept the [contributor licence agreement](CLA.md), by ticking its box in the pull request: it lets the maintainer also offer Syna under other terms.
