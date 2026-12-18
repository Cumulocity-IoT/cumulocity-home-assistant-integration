#!/usr/bin/env bash
# Deploy the integration to a Home Assistant instance over SSH.
#
# Usage: scripts/deploy.sh [deploy|restart|logs|all]
#   deploy   copy custom_components/cumulocity (default)
#   restart  restart Home Assistant (needs the `ha` CLI, i.e. Home Assistant OS or Supervised)
#   logs     show recent Cumulocity log lines
#   all      deploy, then restart
#
# Settings come from .env in the repo root (see .env.example).
# The remote needs only ssh and tar, not rsync.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "$root/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$root/.env"
  set +a
fi

: "${HA_HOST:?Set HA_HOST in .env (see .env.example)}"
port="${HA_SSH_PORT:-22}"
user="${HA_SSH_USER:-root}"
config_dir="${HA_CONFIG_DIR:-/config}"
target="$config_dir/custom_components/cumulocity"

# One connection for all steps, so the password is asked only once.
control="$(mktemp -u "${TMPDIR:-/tmp}/c8y-deploy.XXXXXX")"
ssh_opts=(-p "$port" -o ControlMaster=auto -o ControlPath="$control" -o ControlPersist=60)
trap 'ssh "${ssh_opts[@]}" -O exit "$user@$HA_HOST" 2>/dev/null || true' EXIT

remote() { ssh "${ssh_opts[@]}" "$user@$HA_HOST" "$@"; }

deploy() {
  echo "Copying to $user@$HA_HOST:$target"
  # COPYFILE_DISABLE keeps macOS from adding ._ files to the archive.
  COPYFILE_DISABLE=1 tar -C "$root/custom_components" -czf - \
    --exclude '__pycache__' --exclude '*.pyc' cumulocity |
    remote "mkdir -p '$config_dir/custom_components' && rm -rf '$target' && tar -xzf - -C '$config_dir/custom_components'"
  echo "Done. Restart Home Assistant to load code changes: scripts/deploy.sh restart"
}

restart() {
  echo "Restarting Home Assistant"
  remote "ha core restart"
}

logs() {
  remote "ha core logs 2>&1 | grep -i cumulocity | tail -50"
}

case "${1:-deploy}" in
  deploy) deploy ;;
  restart) restart ;;
  logs) logs ;;
  all) deploy; restart ;;
  *) echo "Usage: $0 [deploy|restart|logs|all]" >&2; exit 2 ;;
esac
