"""Opt in to external dispatch only. The runner provisions the role and assignment."""

PROFILE = dict(
    brief='${AGENSH_TASK_PROMPTS:?provide the prepared run directory}/benchmark_brief.txt',
    host_gateway=False,
    archive_ignored='false',
    router_environment={'AGENSH_EXTERNAL_DISPATCH': '1'},
    proxy=dict(
        usage_log=True,
        env_file='${MODEL_ENV_FILE:?provide the host model proxy environment file}',
        environment={'UPSTREAM_MAX_MODEL_TOKENS': '${AGENSH_MAX_MODEL_TOKENS:-0}'},
    ),
)
