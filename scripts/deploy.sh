#!/usr/bin/env bash
# Upload this checkout, sync its locked dependencies, then install boot services.
set -euo pipefail
host=
stage_only=false
while (($#)); do
  case "$1" in
    --host) host=${2:?Missing SSH host}; shift 2 ;;
    --stage-only) stage_only=true; shift ;;
    -h|--help) echo 'Usage: scripts/deploy.sh --host user@example.test [--stage-only]'; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ "$host" =~ ^[a-zA-Z0-9_.@-]+$ && "$host" != -* ]] || { echo 'Specify a valid --host' >&2; exit 2; }
repo=$(cd "$(dirname "$0")/.." && pwd)
git -C "$repo" diff --quiet
git -C "$repo" diff --cached --quiet
revision=$(git -C "$repo" rev-parse HEAD)
# Fixed paths are relative to the remote SSH account's home. Secrets and live
# data are outside the upload; never use --delete against a remote checkout.
ssh "$host" 'set -e; mkdir -p "$HOME/.local/share/house-intent/release" "$HOME/.config/house-intent"; chmod 700 "$HOME/.config/house-intent"; test -x "$HOME/.local/bin/uv"'
git -C "$repo" archive HEAD | ssh "$host" 'tar -xf - -C "$HOME/.local/share/house-intent/release"'
printf '%s\n' "$revision" | ssh "$host" 'cat > "$HOME/.local/share/house-intent/release/.deployed-revision"'
ssh "$host" 'set -e; cd "$HOME/.local/share/house-intent/release"; "$HOME/.local/bin/uv" sync --locked --no-dev; test -f "$HOME/.config/house-intent/service.env" || { cp deploy/service.env.example "$HOME/.config/house-intent/service.env"; chmod 600 "$HOME/.config/house-intent/service.env"; }; test -f "$HOME/.config/house-intent/users.json" || { cp deploy/users.json.example "$HOME/.config/house-intent/users.json"; chmod 600 "$HOME/.config/house-intent/users.json"; }'
echo "Staged revision $revision on $host: ~/.local/share/house-intent/release"
echo 'Credentials: ~/.config/house-intent/service.env and ~/.config/house-intent/users.json'
if "$stage_only"; then
  echo "Activate after provisioning private config. See docs/home-assistant.md."
else
  ssh -t "$host" 'sudo bash "$HOME/.local/share/house-intent/release/deploy/install-system-service.sh" --user "$(id -un)" --repo-dir "$HOME/.local/share/house-intent/release"'
fi
