#!/usr/bin/env bash
# One host, private instance directory. No host Docker socket is mounted.
set -euo pipefail
umask 077
base=$(cd "$(dirname "$0")" && pwd -P)
: "${FACTORY_HOME:?Set FACTORY_HOME to an absolute, private deployment directory}"
case "$FACTORY_HOME" in
  /*) ;;
  *) echo "FACTORY_HOME must be absolute" >&2; exit 2 ;;
esac
FACTORY_UID=$(id -u)
export FACTORY_UID
if [[ "$FACTORY_UID" = 0 ]]; then
    echo "Use a dedicated non-root deployment account" >&2
    exit 2
fi
action=${1:-help}
if (( $# )); then shift; fi

prepare_instance() {
    if [[ -e "$FACTORY_HOME" || -L "$FACTORY_HOME" ]]; then
        echo "Choose a new instance directory. Use start for an existing one" >&2
        exit 2
    fi
    mkdir -p "$(dirname "$FACTORY_HOME")"
    mkdir "$FACTORY_HOME"
    mkdir "$FACTORY_HOME"/{sources,worker,data,archives,secrets}
    python3 - "$FACTORY_HOME" <<'PY'
import secrets, sys
from pathlib import Path

root = Path(sys.argv[1])
(root / "instance").write_text("agensh-factory-" + secrets.token_hex(8) + "\n")
for name in ("root", "db", "operator"):
    path = root / "secrets" / name
    path.write_text(secrets.token_urlsafe(36) + "\n")
    # The mysql container drops UID during bootstrap. Compose bind-mounts
    # individual files, never the containing private (0700) directory.
    path.chmod(0o600 if name == "operator" else 0o444)
PY
    echo "Created private instance. Initial operator password in FACTORY_HOME/secrets/operator"
}

if [[ "$action" == "init" || "$action" == "init-offline" ]]; then
    prepare_instance
fi
if [[ ! -O "$FACTORY_HOME" || -L "$FACTORY_HOME" || ! -f "$FACTORY_HOME/instance" ]]; then
    echo "Missing or unowned instance. Run stack.sh init once" >&2
    exit 2
fi
FACTORY_HOME=$(cd "$FACTORY_HOME" && pwd -P)
export FACTORY_HOME
instance=$(cat "$FACTORY_HOME/instance")
if [[ ! "$instance" =~ ^agensh-factory-[a-f0-9]{16}$ ]]; then
    echo "Invalid deployment identity" >&2
    exit 2
fi

compose() {
    docker compose --env-file /dev/null -p "$instance" -f "$base/compose.yml" "$@"
}

prepare_profile() {
    local temp
    temp=$(mktemp "$FACTORY_HOME/.profile-XXXXXXXX")
    if curl --proto '=https' -fsS --retry 3 --max-time 60 "$(python3 "$base/worker_profile.py" --source)" |
        python3 "$base/worker_profile.py" > "$temp"; then
        mv "$temp" "$FACTORY_HOME/worker-seccomp.json"
    else
        rm -f "$temp"
        return 1
    fi
}

load_image() {
    local service=$1 tag=$2 image current
    local ref="$2@$3"
    if ! docker image inspect "$ref" >/dev/null 2>&1; then
        docker pull "$ref"
    fi
    image=$(docker image inspect --format '{{.Id}}' "$ref")
    current=$(compose exec -T "$service" docker image inspect --format '{{.Id}}' "$tag" 2>/dev/null || true)
    if [[ -n "$image" && "$current" != "$image" ]]; then
        docker image save "$image" | compose exec -T "$service" docker image load
        compose exec -T "$service" docker image tag "$image" "$tag"
    fi
    [[ "$image" == "$(compose exec -T "$service" docker image inspect --format '{{.Id}}' "$tag")" ]]
}

images() {
    load_image control docker.gitea.com/gitea:1.22.6 sha256:538658de667c5d098a274f2f63aa6ec891d88f670cdd5282cf27221ba747dda4
    load_image ci python:3.13-slim-bookworm sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7
}

services() {
    if [[ -e "$FACTORY_HOME/data/operator.json" ]] && ! docker volume inspect "${instance}_mysql" >/dev/null 2>&1; then
        echo "Original database volume unavailable. Check the Docker context before starting" >&2
        exit 1
    fi
    compose up -d --wait --wait-timeout 180 db ci control
    images
}

admin() {
    if [[ "${1:-}" == recover ]]; then
        echo "Use stack.sh recover in the active worker" >&2
        return 2
    fi
    compose run --rm -T --no-deps -v "$FACTORY_HOME/archives:/archives" api "$@"
}

bootstrap() {
    services
    if [[ ! -e "$FACTORY_HOME/data/operator.json" ]]; then
        compose run --rm -T --no-deps \
            -v "$FACTORY_HOME/secrets/operator:/run/secrets/bootstrap:ro" \
            -e FACTORY_INIT_PASSWORD_FILE=/run/secrets/bootstrap api init \
            --username "${FACTORY_OPERATOR:-operator}"
    fi
    admin migrate
}

case "$action" in
    init|init-offline)
        prepare_profile
        compose build api worker
        bootstrap
        if [[ "$action" == "init" ]]; then
            compose up -d --no-build --wait api worker
        fi ;;
    build) prepare_profile; compose build api worker ;;
    bootstrap) bootstrap ;;
    start) services; compose up -d --no-build --wait api worker ;;
    stop) compose stop worker api ;;
    down) compose down ;;
    status) compose ps -a ;;
    check-sandbox)
        compose exec -T worker python - <<'PY'
from agensh_factory.config import Settings
from agensh_factory.domain import Rejected
from agensh_factory.preflight import linux_sandbox

settings = Settings.load()
try:
    linux_sandbox(settings, settings.codex_binary)
except Rejected as error:
    raise SystemExit(str(error)) from None
print("Codex sandbox OK. Workspace writable, parent protected.")
PY
        ;;
    admin) admin "$@" ;;
    # Recovery must see the active worker's PID namespace as well as its Docker endpoints.
    recover) compose exec -T worker factory recover "$@" ;;
    login) compose exec worker codex login --device-auth ;;
    compose) compose "$@" ;;
    *) echo "Usage: stack.sh init|init-offline|build|bootstrap|start|stop|down|status|check-sandbox|admin|recover|login|compose" >&2; exit 2 ;;
esac
