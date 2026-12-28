# Core host scripts

Host utilities that no benchmark owns; run commands from the repository root.
Benchmark launchers live with their benchmark under [`tasks/`](../../tasks/README.md), and
the model proxy and egress filter in [`core/proxy/`](../proxy/README.md).

| File | Responsibility |
|---|---|
| `compose.py` | Runs a Compose command with a minimal environment, so that only the profile (`--env-file`) decides what a stack is: Compose prefers the caller's environment to its env file, and a variable left over in a shell would silently replace the profile's value. The run's own variables (`AGENSH_RUN_START_MS`, and each `--forward NAME`) are passed on, through `sudo` when `--sudo` names one; no credential is put on a command line |
| `render_check.sh` | Compares rendered prompts, profiles, and Compose files against a base Git ref via [`core/tools/render_snapshot.py`](../tools/render_snapshot.py); exit status 3 means the rendered outputs differ |

What the harness does during a run beyond the worker loop (deadline reminders,
idle/silence watchdogs, publish nudge, independent testers) lives in
the single-file Python [skills config handler](../../skills/README.md).

All runners resolve shared harness settings through
[`core/agent/harness_config.py`](../agent/harness_config.py).
The ProgramBench scripts use
[`core/agent/config/harness.json`](../agent/config/harness.json) by default;
`--harness-config` names another file of defaults for model, reasoning effort,
prompt and output budgets, and compaction. Pass `--agent-harness copilot`,
`--agent-harness pi`, `--agent-harness codex`, or `--agent-harness claude`
consistently to profile generation, image builds, and launch, with
`--harness-version VERSION` to select an exact release. Without it each harness
runs its latest release, found when the images are built and the profile is
generated; their image names include the harness:
`agensh-agent-<task-slug>-<harness>:<tag>`.
The DeepSWE runner takes the harness (`copilot`, `claude` or `codex`), its release (`latest`
or an exact one), the model and the budgets from its run configuration, with defaults of its
own (see [`tasks/deepswe/`](../../tasks/deepswe/README.md)); its images are named
`agensh-<benchmark>-worker:<task>-<tag>`.
The shared MCP allowlist is in [`core/agent/config/mcp_allowed_tools.json`](../agent/config/mcp_allowed_tools.json).

## Local affected checks

Run `python3 core/scripts/affected_checks.py BASE [--head HEAD]` from the Agensh
checkout to preview a JSON plan between two commits. The default candidate is
HEAD. Use the exact base SHA for the work being reviewed. The plan excludes
uncommitted edits and counts both sides of renames. It reports exact commit
IDs, path and deletion counts, selection reasons, groups and command arrays.
An unchanged tree selects only the diff check.

Add `--run` on a trusted, clean checkout of the candidate to execute the
commands in order. A failing command, changed HEAD or dirty checkout stops
execution. Cleanliness is checked again after the last command. Run from a
dedicated checkout when another operator or worker might edit files.
This local feedback does not replace required CI, Factory receipts or review.

Markdown under docs/ and the root README get a whitespace check. The skills
CLI and its tests select four packs and the CLI suite. Router source selects
the build and dispatch test. Factory web source selects browser checks.
Other Factory changes select Factory acceptance, which includes browser checks.
Unrecognized, shared or protected paths, deletions (including the old side
of renames), unusual paths or file modes, more than 1,000 changed paths and
non-descendant revisions select all groups. Set up the relevant dependencies
first. Factory acceptance requires a disposable MySQL database, Docker images
and Chromium as described in the [Factory guide](../../factory/README.md).

Factory owners can [enable early feedback](../../docs/factory-affected-ci.md)
for Agensh. The worker reads the installed selector, never runs this script
with `--run` and keeps every configured acceptance check.
