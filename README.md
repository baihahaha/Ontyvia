# Ontyvia

An open-source, standalone, vendor-neutral operational ontology platform.

Ontyvia defines what an enterprise's business objects mean, which rules apply to them and what may be done with them, and connects those definitions to real data and systems. LLMs and agents help build and maintain the ontology. The core runs without them.

**Status: v0.1.0, a standalone prototype. Not ready for production.** It has no authentication and listens on localhost only. Do not use it with real data. The [release notes](CHANGELOG.md) say what works and what is missing.

## Try it

You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run ontyvia init      # creates local example databases and publishes the banking ontology
uv run ontyvia serve     # http://127.0.0.1:8321
```

Pick an identity at the top right, then follow one story through the product:

1. **Explorer, as Olivia:** open customer `C-1001`. Its data comes from two systems, and each value shows its source.
2. **Actions, as Risk agent:** run `CreateRiskCase` for `banking.shared.Customer:C-1001` and `banking.shared.Transaction:T-3002`. It waits for approval.
3. **Actions, as Marcus:** approve it. The risk system creates the case. A second case for the same customer is blocked.
4. **AI engineering, as Mona:** start the prepared run. The agent drafts a disputes ontology from a document and a database, and flags where they disagree. Submit its proposal.
5. **Proposals, as Rafael:** review and publish it.

The second example runs on the same core:

```bash
uv run ontyvia --project examples/consumer init
uv run ontyvia --project examples/consumer serve
```

`init --reset` starts an example again and deletes its local state in `var/`.

## Use a real model

By default an offline pattern matcher stands in for the LLM. It understands only simple sentences.

| Model | Setup |
|---|---|
| Claude | `uv sync --extra anthropic`, then `ONTYVIA_LLM=anthropic`. Sign in with `ant auth login` or set `ANTHROPIC_API_KEY` ([ant CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)) |
| OpenAI | `ONTYVIA_LLM=openai`, `OPENAI_API_KEY` and `ONTYVIA_OPENAI_MODEL`. The model must support structured outputs and tool calling |
| Ollama, vLLM and similar | `ONTYVIA_LLM=openai-compatible`, `ONTYVIA_LLM_BASE_URL`, `ONTYVIA_LLM_MODEL`, and `ONTYVIA_LLM_LOCAL=true` if it runs on your own infrastructure |

To keep several providers configured, copy `.env.example` to `.env`, fill it in, and run `uv run --all-extras --env-file .env ontyvia serve`. `ONTYVIA_LLM` picks the one in use. Git ignores `.env`.

`ONTYVIA_LLM_MODEL` selects the model for Claude and for compatible servers. The default for Claude is `claude-opus-5-6`, which requires 30-day data retention. Requests that its safety checks decline are retried on another Claude model.

For search by meaning instead of spelling, run `uv sync --extra embeddings` and set `ONTYVIA_EMBEDDER=fastembed`. It downloads a small model once and then runs locally.

## How it fits together

```mermaid
flowchart LR
    AI[AI engineering<br/>LLM, agent, vectors] -->|proposals only| Registry
    People -->|proposals, review| Registry
    Registry[Registry<br/>releases, evidence] --> Runtime
    Apps[Applications and agents] -->|query, invoke| Runtime[Runtime<br/>objects, rules, policies, actions]
    Runtime -->|read| Data[(Data sources)]
    Runtime -->|execute| Systems[Business systems]
```

| Folder | Contents |
|---|---|
| `src/ontyvia/core` | Meta-model, expression language, validation, versioning, registry |
| `src/ontyvia/grounding` | Mappings, identity links, data providers, execution adapters |
| `src/ontyvia/runtime` | Object resolution, queries, policies, actions |
| `src/ontyvia/ai` | LLM interface, vector index, discovery, engineering agent |
| `src/ontyvia/api` | HTTP API (documentation at `/docs`) and web UI |
| `examples` | Banking and consumer services: ontology, mappings, simulated systems |
| `benchmarks` | Measures the quality of extraction ([how it works](benchmarks/README.md)) |

An example folder is a complete project: `ontology/`, `deployment.yaml` (mappings), `sources.yaml` (connections), `actors.yaml` and `documents/`. Use `--project` to run your own.

## Documents

- [Product definition](docs/product-definition.md)
- [Ontology Meta-model](docs/ontology-meta-model.md)
- [Decisions and open questions](docs/decisions-and-open-questions.md)
- [Progress and test log](docs/progress-and-test-log.md)

## Development

```bash
uv sync --all-extras
uv run pytest
uv run ruff check
uv run python -m benchmarks run   # extraction quality, offline and free
```

## License

Copyright 2026 Xiaoyin Bai. Licensed under the [Apache License 2.0](LICENSE).
