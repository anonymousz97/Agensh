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

def delivery_stack(project_id, run_id, image_id):
    """Native ACP runs need only the forge service. CI uses disposable, networkless containers."""
    labels = {'io.agensh.run': run_id, 'io.agensh.project': project_id}
    return {
        'services': {
            'gitea': {
                'image': image_id,
                'pull_policy': 'never',
                'ports': ['127.0.0.1::3000'],
                'volumes': ['repository:/data'],
                'labels': labels,
                'cpus': 1.0,
                'mem_limit': '768m',
                'pids_limit': 256,
                'environment': {
                    'GITEA__database__DB_TYPE': 'sqlite3',
                    'GITEA__service__DISABLE_REGISTRATION': 'true',
                    'GITEA__service__REQUIRE_SIGNIN_VIEW': 'true',
                    'GITEA__security__INSTALL_LOCK': 'true',
                    'GITEA__server__DISABLE_SSH': 'true',
                    'GITEA__actions__ENABLED': 'false',
                    'GITEA__repository__DEFAULT_PRIVATE': 'private',
                },
            },
        },
        'networks': {'default': {'labels': labels}},
        'volumes': {'repository': {'labels': labels}},
    }
