---
title: Model providers
description: Configure the instance's default models for answers, rules and embeddings, use a model server on your own network, and run without any model.
---

Syna uses models for three things, called slots (writing out voice messages has [its own settings](#written-transcripts-of-voice-messages)):

| Slot | Used for | Providers |
| --- | --- | --- |
| `chat` | Answers of Ask Syna and of the agent server's `ask` tool, and the work of [agents](../admin/agents.md) | `anthropic` or `openai_compatible` |
| `fast` | Rules (summaries, fact extraction, classification, digests, living blocks), filling database properties, the rewriting of follow-up questions, and the [agents](../admin/agents.md#which-model-it-uses) set to use it | `anthropic` or `openai_compatible` |
| `embedding` | Vectors for meaning-based search | `openai_compatible` only |

The environment variables below set the instance defaults. Each workspace can override any slot with its own provider, endpoint, model and key; see [Models and usage](../admin/models-and-usage.md).

## Instance defaults

After changing these variables and restarting, an instance admin can check a slot with `POST /api/v1/instance/models/{slot}/test` (`chat`, `fast` or `embedding`), which sends a tiny request with the instance default. The web app tests only a workspace's effective model, from **Settings, AI and usage**, under **Advanced**.

| Setting | Meaning |
| --- | --- |
| `ANTHROPIC_API_KEY` | When set, the chat and fast slots use Anthropic by default. |
| `OPENAI_API_KEY` | Embeddings, and the chat and fast slots when no Anthropic key is set. |
| `SYNA_LLM_PROVIDER` | Forces the provider of the chat and fast slots: `anthropic` or `openai_compatible`. |
| `SYNA_LLM_BASE_URL` | Endpoint of the chat and fast slots, for an OpenAI-compatible server or a proxy. Empty: the provider's public API. |
| `SYNA_LLM_API_KEY` | Key of the chat and fast slots when it is not one of the two keys above. |
| `SYNA_LLM_CHAT_MODEL`, `SYNA_LLM_FAST_MODEL` | The models of the two slots. |
| `SYNA_EMBEDDING_BASE_URL` | OpenAI-compatible embeddings endpoint. Default `https://api.openai.com/v1`. |
| `SYNA_EMBEDDING_API_KEY` | Key of the embeddings endpoint. Empty: `OPENAI_API_KEY`. |
| `SYNA_EMBEDDING_MODEL` | Default `text-embedding-3-small`. |
| `SYNA_EMBEDDING_DIMENSIONS` | Size of the vectors, default 1536. Do not change it once content exists. |

How the chat and fast slots are resolved:

1. The provider is `SYNA_LLM_PROVIDER`; when it is empty, `anthropic` if `ANTHROPIC_API_KEY` is set, otherwise `openai_compatible`.
2. The key is `SYNA_LLM_API_KEY`, or else the key of that provider.
3. The models are `SYNA_LLM_CHAT_MODEL` and `SYNA_LLM_FAST_MODEL`, or else the defaults: `claude-opus-5-5` and `claude-haiku-5-5` with Anthropic, `gpt-5.5` and `gpt-5.4-mini` with an OpenAI-compatible provider.

A slot without a key is not configured. Run `docker compose up -d --wait` after changing these settings.

## Written transcripts of voice messages

Syna can write out what people say in [voice messages](../use/conversations.md#voice-messages). It is off until you set a model, served by an OpenAI-compatible transcription endpoint. These settings are for the whole instance; workspaces cannot override them.

| Setting | Meaning |
| --- | --- |
| `SYNA_TRANSCRIPTION_MODEL` | The model, for example `gpt-4o-mini-transcribe`. Empty: voice messages are only audio. |
| `SYNA_TRANSCRIPTION_BASE_URL` | The endpoint. Default `https://api.openai.com/v1`. |
| `SYNA_TRANSCRIPTION_API_KEY` | Its key. Empty: `OPENAI_API_KEY`, which is only used when the endpoint is OpenAI's. |

Without a model or a key, recordings are sent to nobody. Run `docker compose up -d --wait` after changing these settings.

## A model server on your network

Any server that speaks the OpenAI API works for all three slots. For example, with a server on the local network:

```env
SYNA_LLM_PROVIDER=openai_compatible
SYNA_LLM_BASE_URL=http://192.168.1.20:11434/v1
SYNA_LLM_API_KEY=unused
SYNA_LLM_CHAT_MODEL=<model name on that server>
SYNA_LLM_FAST_MODEL=<model name on that server>
SYNA_EMBEDDING_BASE_URL=http://192.168.1.20:11434/v1
SYNA_EMBEDDING_API_KEY=unused
SYNA_EMBEDDING_MODEL=<embedding model on that server>
SYNA_EMBEDDING_DIMENSIONS=<size of its vectors>
```

A slot needs a key to count as configured, so give a placeholder when the server asks for none. Set `SYNA_EMBEDDING_DIMENSIONS` to the size the embedding model produces. The database indexes vectors of 1536 dimensions for fast approximate search; vectors of another size are compared exactly, which stays fast for the content of a few workspaces.

The instance defaults are trusted as the operator wrote them. Endpoints that workspace admins enter are checked: they must be https on a public address, unless `SYNA_LLM_ALLOWED_HOSTS` lists the host or its address range, for example `SYNA_LLM_ALLOWED_HOSTS=192.168.1.0/24`. Plain http is accepted only for those hosts. Model calls never follow redirects.

## Changing the embedding model

Every vector records the model and the dimensions that produced it, and a search only compares a query with vectors of the current model. When the model changes, the worker embeds the workspace again in the background. Until it is done, search uses full text and the vectors already made with the new model.

To rebuild the search index by hand, for one workspace or all of them:

```bash
docker compose exec api syna search reindex --embeddings
```

## Without any model

Leave every key empty and Syna still works: pages, databases, imports, connections and full-text search. A search reports that it matched words only, Ask Syna returns the best passages instead of an answer, and rules that need a model wait with the state `waiting_for_model`. Rules that need none (digests, notifications, connection actions) keep running.

## What is sent

Only content within a workspace's external processing ceiling is embedded or put in a prompt, and every call is written to the usage ledger. See [What leaves the instance](../concepts/what-leaves.md).
