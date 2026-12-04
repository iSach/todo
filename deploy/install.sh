#!/usr/bin/env bash
# One-time setup on the server, as your normal user:
#   ssh you@server 'bash -s' < deploy/install.sh
set -euo pipefail
REPO=${TODO_REPO:-https://github.com/iSach/todo.git}
[ -d "$HOME/todo/.git" ] || git clone -q "$REPO" "$HOME/todo"
mkdir -p "$HOME/.config/todo" "$HOME/.local/share/todo" "$HOME/.config/systemd/user"
ENV="$HOME/.config/todo/env"
if [ ! -f "$ENV" ]; then
  umask 077
  cat > "$ENV" <<EOF
TODO_OWNER_TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
TODO_AGENT_TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
TODO_DATA=$HOME/.local/share/todo/board.json
TODO_HOST=127.0.0.1
TODO_PORT=8787
EOF
  echo "Created $ENV with new tokens (cat it to see them)."
fi
cp "$HOME/todo/deploy/"todo{.service,-update.service,-update.timer} "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now todo.service todo-update.timer
loginctl enable-linger "$USER" 2>/dev/null || echo "Run once: sudo loginctl enable-linger $USER  (keeps it running after you log out)"
sleep 1; curl -fsS http://127.0.0.1:8787/api/health && echo "  ← todo is up on 127.0.0.1:8787"
echo "Now point your web server at it (see README: Caddy / nginx)."
