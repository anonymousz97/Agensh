# Model proxy and egress filter

A team's workers have no route to the model gateway except the stack's `egress-proxy` service,
which runs `model_proxy.py` (in the `open` network mode their network is not internal, and only
the credential, which the proxy alone holds, stands between them and the gateway). The stack
mounts this directory whole and read-only at `/opt/proxy`,
so the proxy always runs the checkout's sources with every module it imports.

| File | Responsibility |
|---|---|
| `model_proxy.py` | Relays model HTTP traffic to `UPSTREAM`: replaces the workers' placeholder key with the gateway's credential, removes unsupported fields, applies the request limits, retries selected failures, streams `text/event-stream` incrementally over HTTP/1.1 chunked encoding (buffering `/responses` only for active Codex Code Mode `functions.exec`/`functions.wait` items; an event larger than 1 MiB is passed on in pieces, unchanged and in its place), can raise the Messages output limit, meters usage, and logs per-call usage and timing |
| `code_mode_limits.py` | Detects Codex Code Mode tool declarations (`has_code_mode_tools`), applies native Code Mode output defaults, and enforces the Codex tool-result UTF-8 byte ceiling |
| `usage_meter.py` | Parses Responses, Chat Completions, and Anthropic Messages usage (JSON and SSE) and records per-agent JSONL metering without prompt content; the team's token budget |
| `egress_filter.py` | Allowlist HTTP/HTTPS forward proxy for `AGENSH_NETWORK=allowlist` (package registries + `AGENSH_ALLOW_DOMAINS`, whose entries may be written as URLs or `*.domain`) with JSONL decision logging; a plain HTTP request goes to the host it was checked for, one per connection |

## What the proxy guarantees

- **The credential goes to the gateway only, for model calls only.** `UPSTREAM_AUTH_TOKEN` never
  enters a worker's container. A request target must be an absolute path (anything else is answered
  `400 invalid_request_target` and forwarded nowhere), and a redirect is followed only within
  `UPSTREAM`'s own scheme, host and port; any other redirect is returned to the client. Only what a
  harness calls is forwarded: `POST` to a path ending in `/responses`, `/responses/compact`,
  `/chat/completions`, `/messages` or `/messages/count_tokens`, and `GET` of `/models`; a path with
  percent-encoding, an empty segment or `;` is refused like any other (`404`). A malformed or
  incomplete request body is refused, never forwarded cut short. The proxy asks the gateway for
  unencoded answers, so that it reads every answer it meters.
- **Headless workers.** Declarations of tools that ask a human (`UPSTREAM_DISABLED_TOOLS`, set by
  the stack generator for every benchmark) are removed from requests.
- **Limits.** `UPSTREAM_MAX_OUTPUT_TOKENS` caps the output limit a request asks for;
  `MESSAGES_MAX_TOKENS` raises the limit of Messages requests (Copilot sends 32,000 whatever it is
  configured with); `UPSTREAM_TOOL_OUTPUT_BYTES` bounds tool results in Messages requests and, for
  Codex, in Responses requests. Responses reasoning items and `reasoning.encrypted_content` are
  forwarded unless `UPSTREAM_STRIP_REASONING=1`. Response verbosity is injected only when
  `UPSTREAM_RESPONSE_VERBOSITY` is set.
- **Timeouts and retries.** A 600-second per-read / request timeout and a pre-send connect timeout
  (`UPSTREAM_CONNECT_TIMEOUT_SECONDS`, default 15). Retries (`UPSTREAM_RETRY_ATTEMPTS`, default 4)
  cover transient 429/5xx, connect timeouts and non-timeout transport errors, only before
  anything has been forwarded; a read or response timeout after connecting is never retried.
- **Metering.** Model calls are counted per agent (the placeholder key names it), in memory
  (`GET /usage`, with the budget's `limit`) and, with `UPSTREAM_USAGE_LOG`, in a JSONL ledger.
  `input_tokens` is every input token of a call in each API (for Messages, which report cache reads
  and writes apart, their sum; `cached_input_tokens` and `cache_creation_input_tokens` say how many
  were read from or written to the cache). With `UPSTREAM_MAX_MODEL_TOKENS` the team has a token
  budget of input plus output tokens: at the limit a model request is answered
  `429 budget_exhausted`, and the `token_budget` skill, in a run that has it, asks the runner to stop
  the run. A model request's body is read as JSON whatever its `Content-Type` says, and one the proxy
  cannot apply its limits to is refused.
- **The model route.** Only a stack with it (`AGENSH_MODEL_ROUTE`, which sets
  `UPSTREAM_RAW_ROUTES`) has `/raw` and `/raw-final`. Requests under `/raw` are forwarded unchanged
  apart from the credential and the encoding asked for (and may also ask for embeddings), and are
  metered and budgeted like the others; their streams are neither merged nor paced. `/raw-final` is
  the final evaluation's route: only while the runner has opened it (the file
  `UPSTREAM_FINAL_OPEN_FILE` exists) are its requests labelled `final-evaluation` and left out of the
  budget; that label cannot be claimed by a key.

## Factory usage identity

The existing proxy behavior remains the default. A dedicated per-attempt proxy
can read `UPSTREAM_FACTORY_ASSIGNMENT` once at startup. Mount only the host's
`proxy-binding.json` read-only on that proxy and give it a separate writable
usage ledger. The control plane creates this file with project, run, task,
attempt and generation IDs. It contains no prompt or API key. The proxy ignores
caller labels for worker attribution, generates one request ID per metered
entry, and preserves the server-controlled final evaluation route. Never reuse
this proxy across workers or generations. Bind the ledger import to the
expected attempt and generation from the control plane. Native ACP records
usage separately. Keep a single authority for each measured call.

## Running it by hand

A gateway that listens only on the host's loopback interface cannot be reached from containers.
Run the proxy on the Docker bridge address as a relay, without a credential, and point the
experiment's upstream at it:

```bash
UPSTREAM=http://127.0.0.1:8000 LISTEN_HOST=172.17.0.1 LISTEN_PORT=8000 \
UPSTREAM_RETRY_ATTEMPTS=1 python3 core/proxy/model_proxy.py
```

### Dedicated Factory proxy

A proxy launched with `UPSTREAM_FACTORY_ASSIGNMENT` reads a server-issued,
read-only binding for exactly one generation. It has a private, single-writer
`UPSTREAM_USAGE_LOG`, rejects mixed ledgers and disables both raw routes.
To reserve tokens before forwarding, configure positive
`UPSTREAM_FACTORY_REQUEST_RESERVE` (estimated tokens per request) and
`UPSTREAM_FACTORY_CONCURRENCY` (requests), with `UPSTREAM_MAX_OUTPUT_TOKENS`
no larger than one reservation. Set `UPSTREAM_MAX_MODEL_TOKENS` to the
assignment's allocation. Leave the two Factory options unset for normal stacks.

This soft policy bounds concurrent forecasts, not the provider's actual input
or spend. The proxy caps output on single-candidate Responses, Messages and
Chat calls, and refuses incompatible requests. A 429 indicates exhausted or
reserved capacity. `GET /usage` shows active and uncertain holds. Keep the
usage log and its adjacent `.holds` directory together. On restart, a pending
hold stays charged through its request deadline. An unreadable journal blocks
startup. After a storage error the proxy refuses further admissions until
the operator repairs the volume, checks the ledger and restarts the proxy.
