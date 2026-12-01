#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
mkdir -p "$HOME/.local/bin"
for name in offload-tool offload restore offload-status offload-list offload-verify; do
    if [[ -e "$HOME/.local/bin/$name" || -L "$HOME/.local/bin/$name" ]]; then
        echo "Already exists: $HOME/.local/bin/$name; inspect or back it up before installing." >&2
        exit 1
    fi
done
install -m 755 offload-tool.py "$HOME/.local/bin/offload-tool"
for name in offload restore offload-status offload-list offload-verify; do
    ln -s offload-tool "$HOME/.local/bin/$name"
done
printf '%s\n' 'Installed. Set OFFLOAD_UUID and ensure ~/.local/bin is in PATH (see README).'
