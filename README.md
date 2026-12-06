# todo

A tiny, fast personal kanban for one person (and their AI agents).
Five columns (Inbox → This week → Today → Waiting → Done), Today capped at 3, one quick-add bar that understands
`@column !date #project ~effort`. Board on desktop, a grouped list on the phone, installable to the home screen.

- **Small:** two Python files, no dependencies (standard library only); one HTML, one CSS and one JS file, no build step.
  About 40 KB of code plus one self-hosted font.
- **Your data stays yours:** cards live in one JSON file on your server, outside the repo, with a daily snapshot (30 kept).
- **Passkey sign-in:** no passwords. The first visit registers a passkey (Face ID / Touch ID; synced passkeys
  work on all your devices). More can be added from the `?` menu while signed in.
- **Agents welcome:** a token lets scripts add cards to Inbox and mark cards Done. Nothing else.

## Use it

| Type in the bar | Means |
|---|---|
| `@today` `@week` `@wait` `@done` | column (any prefix of a column's id or name) |
| `!mon` `!tom` `!today` `!+3d` `!+1w` `!7/12` `!2026-12-07` | due date |
| `#lpm` | project (gets a colour) |
| `~15m` `~2h` `~1h30` | effort; 15 minutes or less counts as a quick win |
| `/text` | search |

Keys (desktop, `?` lists them): `j`/`k` select · `←`/`→` other column · `h`/`l` move the card · `t` today · `w` week ·
`i` inbox · `z` waiting · `x` done · `e` edit · `⌫` drop (hidden, not deleted) · `u` undo · `⌘K` add · `Esc` clear.
Drag cards with the mouse. On the phone, tap a card to move or edit it.

What the board shows you: overdue and near due dates, days in Inbox (warm after 2 weeks), "day N" in Today, days
spent waiting (red after 10), checklist progress, effort totals per column, and what you finished this week.

## Run locally

```sh
TODO_OWNER_TOKEN=dev python3 server.py      # http://localhost:8787, data in ./data/
python3 -m unittest discover tests     # includes a full passkey ceremony against a software authenticator
```

Passkeys need a secure origin: `http://localhost` works, `http://127.0.0.1` does not in every browser.

## Deploy (pull-based, from `main`)

On the server, once, as your normal user:

```sh
ssh you@server 'bash -s' < deploy/install.sh
```

It clones the repo to `~/todo`, writes `~/.config/todo/env` with two fresh tokens, and starts two systemd user units:
`todo.service` (the app on `127.0.0.1:8787`) and `todo-update.timer`, which checks GitHub every minute. When `main`
moves, `deploy/update.sh` runs the tests on the new commit and only then switches and restarts. A failing commit is
never deployed. The server needs no GitHub credentials.

Then put it behind your web server with HTTPS:

```caddy
todo.example.com {
	reverse_proxy 127.0.0.1:8787
}
```

```nginx
server {
    server_name todo.example.com;
    location / { proxy_pass http://127.0.0.1:8787; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; }
    # listen 443 ssl; + certificates (certbot --nginx)
}
```

Open the site right away and create your passkey: whoever opens it first owns it, and after that new passkeys can
only be added while signed in. On the phone, use Share → Add to Home Screen.

## API

The web app uses a passkey session cookie. Scripts use `Authorization: Bearer <token>`: `TODO_OWNER_TOKEN` (full
access) or `TODO_AGENT_TOKEN`.

| Call | Owner | Agent |
|---|---|---|
| `GET /api/board` | ✓ | ✓ |
| `POST /api/cards` `{title, column?, project?, due?, effort?, note?}` | ✓ | ✓ (always lands in Inbox) |
| `PATCH /api/cards/<id>` `{…fields}` | ✓ | only `{"column":"done"}` |
| `DELETE /api/cards/<id>` | ✓ | — |
| `PATCH /api/columns` `{columns:[{id,name,limit}]}` | ✓ | — |

From a cluster job:

```sh
curl -fsS -X POST https://todo.example.com/api/cards \
  -H "Authorization: Bearer $TODO_AGENT_TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Approve fixed-scale Bw rerun (M03)","project":"lpm","note":"Needs resources approval."}'
```

## License

MIT. Fonts: Geist and Geist Mono (SIL OFL 1.1).
