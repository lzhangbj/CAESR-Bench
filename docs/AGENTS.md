# Agents

Which agent CLIs can be run, how to select a model and pass the API key, and
how to add another agent CLI.

## Agent CLIs

The agent CLIs are not installed inside the container. They are downloaded once
on the host from their official releases, checked against the sizes and SHA-256
values in `src/caesrbench/agentpod/cli_pins.json`, and mounted read-only into
the agent container.

```sh
python -m caesrbench.agentpod.cli_bundles list                  # pinned CLIs and versions
python -m caesrbench.agentpod.cli_bundles build --agent claude  # one CLI
python -m caesrbench.agentpod.cli_bundles build                 # all five, about 520 MB of downloads
python -m caesrbench.agentpod.cli_bundles verify                # check what was built
```

The bundles are written to `$REPO/.cache/harbor/agentpod/`, or to
`$CAESRBENCH_AGENTPOD_BUNDLE_ROOT` when it is set.

| `--agent` | CLI | API key entry | API host | Default model | `--effort` values |
|---|---|---|---|---|---|
| `claude` | Claude Code 2.1.322 | `ANTHROPIC_API_KEY` | `api.anthropic.com` | `claude-opus-5-5` | `low`, `medium`, `high`, `xhigh`, `max` |
| `codex` | Codex CLI 0.167.1 | `OPENAI_API_KEY` | `api.openai.com` | `gpt-6.1-sol` | `low`, `medium`, `high`, `xhigh`; `max` for some models |
| `gemini` | Gemini CLI 0.68.0 | `GEMINI_API_KEY` | `generativelanguage.googleapis.com` | `gemini-3.8-flash` | `low`, `high` |
| `opencode` | OpenCode 1.19.5 | by provider | by provider | none | by model; `high` always |
| `kimi` | Kimi Code CLI 2.6.2 | `KIMI_API_KEY` | `api.moonshot.ai` | `kimi-k3` | `low`, `high`, `max` |

Every CLI runs with web search and web fetch disabled. The egress proxy allows
only the listed API host. `--effort` defaults to `high`, which every agent
accepts; a value the CLI does not define for the model is refused before
anything starts.

## API key

Pass the key in one of three ways:

| Option | Source |
|---|---|
| `--api-key-env NAME` | an environment variable that holds the key |
| `--api-key-file PATH` | a file that holds only the key |
| `--credential-file PATH` | a YAML file with one `NAME: key` line per agent (table above); default `$CAESRBENCH_DATA_HOME/api_key.yaml` |

With `--credential-file`, the default Gemini model `gemini-3.8-flash` reads the
entry `GEMINI_API_KEY_2`; set
`CAESRBENCH_AGENTPOD_GEMINI_FLASH_KEY_ENTRY=GEMINI_API_KEY` to read
`GEMINI_API_KEY` instead.

The key enters only the agent container. Use a dedicated key with a spending
limit: the agent can call the model API directly with it.

## Models

| Option | Meaning |
|---|---|
| `--model ID` | a model id, passed to the CLI |
| `--model-slug SLUG` | a model of the built-in model table; selects the agent as well. `run --help` lists the slugs |
| `--allow-unlisted-model` | accept a `--model` that is not in the model table (recorded as `model_listed: false`) |

The model table is `MODELS` and `EXTRA_MODELS` in
`src/caesrbench/agentpod/routes.py`.

**OpenCode.** `--model` is required, in the form `provider/model`:

| Provider | API key entry | API host |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | `api.anthropic.com` |
| `openai` | `OPENAI_API_KEY` | `api.openai.com` |
| `google` | `GEMINI_API_KEY` | `generativelanguage.googleapis.com` |
| `fireworks-ai` | `FIREWORKS_API_KEY` | `api.fireworks.ai` |

```sh
python -m caesrbench.agentpod.run --task D1.1 --agent opencode \
    --model fireworks-ai/accounts/fireworks/models/glm-5p3-flash \
    --materials "$MAT" --api-key-env FIREWORKS_API_KEY --run-dir "$WORK/runs/opencode"
```

**Claude Code on other vendors' endpoints.** These model ids run Claude Code on
the vendor's Anthropic-compatible API. Only `--effort high` is accepted; ids
without a slug need `--allow-unlisted-model`.

| `--model` | Vendor | API key entry | API host | Slug |
|---|---|---|---|---|
| `accounts/fireworks/models/kimi-k3p1-pro` | Fireworks | `FIREWORKS_API_KEY` | `api.fireworks.ai` | `kimi-k3.1-pro-claude-code` |
| `accounts/fireworks/models/glm-5p3-flash` | Fireworks | `FIREWORKS_API_KEY` | `api.fireworks.ai` | `glm-5.3-flash-claude-code-fireworks` |
| `deepseek-flash` | DeepSeek | `DEEPSEEK_API_KEY` | `api.deepseek.com` | `deepseek-v4.1-flash-1017-claude-code` |
| `glm-5.3-flash` | Z.ai | `GLM_API_KEY` | `api.z.ai` | `glm-5.3-flash-claude-code` |
| `kimi-k3`, `kimi-k3.1-pro` | Moonshot | `KIMI_API_KEY` | `api.moonshot.ai` | none |

```sh
python -m caesrbench.agentpod.run --task D1.1 --agent claude --model deepseek-flash \
    --materials "$MAT" --api-key-env DEEPSEEK_API_KEY --run-dir "$WORK/runs/claude-deepseek"
```

## Cost

`score.json` (`usage`) and `trajectory.json` (`final_metrics.total_cost_usd`)
record token usage and cost.

| Agent | Cost source |
|---|---|
| Claude Code | reported by the CLI |
| Codex, Kimi Code CLI | LiteLLM's price table |
| OpenCode | reported by the CLI |
| Claude Code on another vendor's endpoint | `CLAUDE_VENDOR_PRICES` in `src/caesrbench/agentpod/cli_adapters.py` |
| Gemini CLI | token usage only |

A model without a price has token usage only.

## Adding another agent CLI

An agent is code in `src/caesrbench/agentpod/`. It needs six parts; the existing
agents are the examples to copy.

| Part | Where | What it does |
|---|---|---|
| Launcher | `cli_adapters.py`, registered in `LAUNCHERS` | returns a `CliLaunch`: the command that runs the CLI non-interactively on the instruction file, and its environment (from `_base_env`). The key goes in the environment and is named in `secret_env`, never in the command. Web search, web fetch, auto-update and telemetry are off; session records go to `/logs/agent` |
| Resume | `CliLaunch.resume` | returns the command that continues the same session with a message. It is used when the CLI exits before the deadline (at most three times) |
| Shell | launcher environment | the CLI must run its shell tool with `/bin/bash` and pass the environment on, so that the 10-minute reminder is printed |
| Trajectory converter | `cli_adapters.py` | turns the copy of `/logs/agent` into `trajectory.json` |
| Route | `ROUTES` in `routes.py` | name, launcher, bundle path, key entry, allowed API hosts (also in `ALLOWED_HOSTS`), default model, converter. Effort levels go in `ROUTE_EFFORTS`, models in `MODELS` |
| Pin | `cli_pins.json` | version, official download URLs with size and SHA-256, and every bundle file with its SHA-256, size and mode. Then run `cli_bundles build --agent <name>` |
