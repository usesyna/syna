---
title: Models and usage
description: Choose the model providers of a workspace, set the external processing ceiling, test a model, and read usage and estimated cost.
---

Syna uses language models to answer questions, to run rules such as summaries and fact extraction, to fill database properties, and to build the vectors used by search. Every call goes through one gateway that applies the external processing ceiling of the workspace and records usage. This page is for owners and admins who decide which models the workspace uses, how much content may be sent to them, and what that costs. The instance's own defaults and how to run a local model are in [model providers](../operate/model-providers.md).

Syna works without any model: pages, imports, connections and full-text search keep working, and what needs a model says so. See [what leaves the instance](../concepts/what-leaves.md).

In the app, all of this is **Settings, AI and usage**:

- **What AI can read** is the external processing ceiling, and **Direct messages** decides whether Syna remembers them for the people who were there.
- **Who knows what** lets Ask answer "who knows about customs?" with people. It is off until an owner turns it on: see [below](#who-knows-what).
- **What it costs** is the usage of the workspace.
- Under **Advanced**, **Model for answers**, **Model for automatic jobs** and **Model for search** are the slots `chat`, `fast` and `embedding` below. Each says which model works now. **Use a model of your own** asks for the **Provider**, the **Model**, the **Address** and the **Key**, **Test** tries it, and **Back to the server's** returns to the default.
- **Search index**, under **Advanced** too, says whether everything can be found by meaning, and **Rebuild** makes the index again.

Members who do not manage the workspace read how these are set, without the costs and the index. Every route below is under `/api/v1`, and all need the admin role of the workspace, or the duty [**AI and costs**](who-can-do-what.md#duties), which chooses only among the models already approved.

## Who knows what

With this on, a question such as "who knows about customs?" is answered with up to three people and the reason: what they decided, verified or wrote, among the sources the person asking can read. [Ask Syna](../use/ask.md#ask-who-knows-about-something) says how it works and what never counts. It calls no model.

Only an owner can turn it on, from the browser; an admin can turn it off. In the API it is `who_knows` in the settings of the workspace.

Before you turn it on, tell everyone, and tell them that each person can choose not to be suggested in their own profile. In some countries, Italy among them, tools that could be used to watch over work have rules of their own: ask whoever advises your company. Syna gives you no scores, rankings, lists of skills or exports of who knows what, and does not save the names it suggests. Agents never get this answer; an access token gets what its owner would.

## Slots and providers

A workspace has three model slots.

| Slot | Used for |
| --- | --- |
| `chat` | Answers. |
| `fast` | Rules such as summaries and fact extraction, filling database properties, and rewriting a follow-up question. |
| `embedding` | The vectors used by semantic search. |

Two providers are supported: `anthropic`, and `openai_compatible`, which covers OpenAI and any server that speaks the same interface. Embeddings come only from an `openai_compatible` provider: asking for another one answers 422 `models.embedding_provider`.

The model that writes out voice messages is not a slot: the operator sets it for the whole instance, and a workspace cannot change it. See [Model providers](../operate/model-providers.md#written-transcripts-of-voice-messages).

Each slot has an instance default, set by the operator in the environment. A workspace can keep the default or override it with its own provider, model and key. `GET /workspaces/{workspace_id}/models` shows, for each slot, whether it is configured, where it comes from (`workspace` or `instance`), the provider, the model, the endpoint, and whether the workspace has stored a key of its own. It never returns a key.

## Choose a model for a slot

`PUT /workspaces/{workspace_id}/models/{slot}` sets the override.

| Field | Meaning |
| --- | --- |
| `provider` | `anthropic` or `openai_compatible`. |
| `model` | The model name, 1 to 128 characters. |
| `base_url` | Optional. The endpoint, up to 500 characters. Empty means the provider's public endpoint. |
| `api_key` | The key. It is write-only and stored encrypted. |

`DELETE /workspaces/{workspace_id}/models/{slot}` returns the slot to the instance default and deletes the workspace key.

### Keys

A key belongs to one endpoint. If you change the provider or the endpoint of a slot, the stored key is dropped unless you send a new one in the same request, so a key can never be redirected to another server. If you leave `api_key` out and the endpoint is unchanged, the stored key is kept. A slot with an override but no key of its own uses the instance key only when the provider and the endpoint are the instance's own. Otherwise the slot has no key and counts as not configured.

### Endpoints

An endpoint must be an https address on a public network. Plain http, a private address or a name that resolves to one is refused with 422 `models.endpoint_blocked`, unless the operator has allowed the host with `SYNA_LLM_ALLOWED_HOSTS`. That list is how a model server on the same machine or the same network is made reachable, and plain http is accepted for those hosts only. Ask the person who runs Syna to add yours. Provider calls never follow redirects.

### Test a slot

`POST /workspaces/{workspace_id}/models/{slot}/test` sends one tiny request with the effective configuration of the slot and answers `ok`, the `model` that replied and the `latency_ms`, or an `error` written for an administrator. The test sends no content of your workspace, so the ceiling never blocks it, and it counts in the usage under the feature `admin.model_test`.

Changes to a slot are audited as `workspace.change_models`. The event says whether the key was set, replaced, kept or removed, and never contains it.

## The external processing ceiling

On screen it is **What AI can read**: **Everything**, or **Up to** a level, with how many items stay out. Letting it read more asks you to confirm first. The ceiling is the highest confidentiality level that may be sent to a model provider. It is the setting `external_processing_max_rank` in the workspace settings: the rank of an existing level, or null for no ceiling, which is the default.

Content above the ceiling is never embedded, so search finds it by its words only. It is never put in a prompt: Ask Syna leaves it out and says that readable sources were left out without saying which. Rules skip it and record why. The ceiling holds whatever the endpoint is, hosted or local. Changing it, or the embedding model, makes Syna reconcile the vectors: those of content above the new ceiling are removed, and content now within it is embedded.

Set it with `PATCH /workspaces/{workspace_id}/settings`:

```json
{ "external_processing_max_rank": 10 }
```

- You cannot set a ceiling above your own clearance, and only an owner can remove it, because removing it lets every level out.
- Raising the ceiling or removing it needs a signed-in browser session, not an access token. Lowering it does not.
- Changes are audited as `workspace.change_settings`, with the old and the new value.

Choose it from the answer to one question: which levels may leave this instance. If you use a model server inside your own network, you may reasonably set no ceiling. If you use a hosted provider, set the ceiling at the highest level your policy allows to be sent there. Syna uses the level of the content, not its subject, so the levels you assign are what the ceiling protects. See [trust rules](../concepts/trust-rules.md).

## Read usage

In the app, **What it costs** shows the requests and the estimated cost of the last 7, 30 or 90 days, **By what**, **By person** or **As a table**.

`GET /workspaces/{workspace_id}/usage?days=30` reports the usage of the workspace over the last `days` days, from 1 to 366, 30 by default. It returns the period start, the totals, and the same figures split three ways:

- `by_feature`: what the calls were for.
- `by_member`: who triggered them, by name.
- `by_day`: per day, in UTC.

Each line has the number of calls, the input and output tokens, the estimated cost in US dollars, and `unpriced_calls`.

The cost is an estimate from public list prices per million tokens. It ignores discounts and long-context surcharges. With Claude, assistants and agents use the prompt cache of the provider, so what they already read costs much less at each further step, and the estimate counts it. A call on a model that Syna has no price for is counted in `unpriced_calls` and adds nothing to the cost, so when that number is above zero, the real cost is higher than shown. Only calls that the provider answered are recorded.

The features you will see are:

| Feature | What it is |
| --- | --- |
| `ask.answer` | An answer in Ask Syna. |
| `ask.rewrite` | Rewriting a follow-up question as a standalone one. |
| `search.query` | The vector of a search query. |
| `search.index` | Embedding content for search. |
| `automation.summary`, `automation.facts`, `automation.classify`, `automation.living_block`, `automation.digest` | Rules. |
| `automation.fill_property`, `database.fill` | Filling a database property, by a rule or on request. |
| `messaging.catch_up` | What someone missed in a conversation. |
| `messaging.translate` | A message translated for one reader. |
| `messaging.rewrite` | A message being written, changed on request. |
| `page.rewrite`, `page.answer` | The assistant of a page: changes to its text, and questions about it. |
| `messaging.voice` | Writing out a voice message. |
| `admin.model_test` | The test of a slot. |

Instance admins see usage per workspace at `GET /instance/usage`. See [the instance admin](../operate/instance-admin.md).
