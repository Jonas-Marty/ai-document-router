# AI Document Router

A self-hosted, multi-user tool for reviewing AI-suggested filenames and destination folders
for scanned documents before filing them to a WebDAV store. See `SPEC.md` for the full
specification and `IMPLEMENTATION_PLAN.md` for build order.

## Stack

- **Backend** — Python 3.12, FastAPI, SQLModel, Alembic, SQLite. Dependency manager: `uv`.
- **Frontend** — Vite, React 18, TypeScript, Tailwind, shadcn/ui, TanStack Query. Package
  manager: `pnpm`.
- **Task runner** — `just`. See the `justfile` for every available command.

## WSL2 setup

Development runs natively in WSL2, not in containers. Docker is used only to verify the
deployment build before shipping.

1. **Clone inside the WSL2 filesystem**, e.g. `~/projects/ai-document-router` — never under
   `/mnt/c/...`. Crossing the Windows/Linux filesystem boundary breaks file watching, which
   breaks Vite's HMR and Uvicorn's `--reload`.
2. Install the toolchain (skip anything already present):
   ```bash
   # uv (Python package manager)
   curl --proto '=https' --tlsv1.2 -LsSf https://astral.sh/uv/install.sh | sh

   # just (task runner)
   curl --proto '=https' --tlsv1.2 -sSf https://just.systems/install.sh | bash -s -- --to ~/.local/bin

   # pnpm, via a Node.js installed through nvm
   corepack enable && corepack prepare pnpm@latest --activate
   ```
   Make sure `~/.local/bin` is on your `PATH`.
3. Install dependencies:
   ```bash
   just setup
   ```
4. Copy the environment file and fill it in:
   ```bash
   cp .env.example .env
   ```
5. Apply database migrations (once the data layer exists — see M2 in the implementation plan):
   ```bash
   just upgrade
   ```
6. Start both sides with hot reload:
   ```bash
   just dev
   ```
   Frontend on `http://localhost:5173`, backend on `http://localhost:8000`. The Vite dev
   server proxies `/api` to the backend, so the frontend never needs a separate base URL in
   development.

## Commands

Run `just` with no arguments to list every available command, or see the `justfile` directly.
Notably: `just dev`, `just test`, `just lint`, `just typecheck`, and `just check` (lint +
typecheck + test — run this before considering any task done).

## Deployment

Two containers behind Docker Compose: `api` (FastAPI under Uvicorn) and `web` (the built
frontend served by nginx, which also proxies `/api` to the API container). Only `web`
publishes a port. The frontend calls a relative `/api/v1`, so that proxy is what connects the
two halves — the browser only ever talks to one origin, which is also why CORS is a
development-only concern.

### First run

From a clean checkout:

```bash
cp .env.example .env
just secret-key          # paste the output into SECRET_KEY in .env
```

Fill in the rest of `.env` — at minimum `APP_BASE_URL` (the public URL the browser will use).
Nextcloud is not configured in `.env`: after signing in, each user connects their own under
Settings → Nextcloud with a WebDAV URL (`https://cloud.example.com/remote.php/dav/files/<user>`),
their username and an **app password** (Nextcloud → Personal settings → Security), never the
account password. The folder their scanner saves into is set under Settings → Folders →
Watch folder; nothing is ingested for a user until both are set. Then:

```bash
just up
```

The first `just up` builds both images, so it takes a few minutes; later runs start in
seconds. The API container applies database migrations on every start before Uvicorn binds, so
there is no separate migration step. Open <http://localhost:8080>.

`DATABASE_URL`, `OCR_CACHE_DIR` and `THUMBNAIL_CACHE_DIR` are all overridden inside the compose
file, so the values in `.env` only affect native development. The first two live on the
volume; thumbnails go to `/tmp` in the container, so they stay out of backups and are rebuilt
after a redeploy.

Useful commands:

```bash
just logs     # follow both containers
just down     # stop and remove the containers (the database volume survives)
just build    # rebuild images after pulling new code, then `just up`
```

The AI endpoints, models, and API keys are **not** in `.env` either — each user configures
their own in Settings, because they are editable at runtime and keys are encrypted at rest.

### Several users

Every account has its own Nextcloud connection, folders, naming rules, AI endpoints and task
chains, queue, history and Activity log. Nobody — the admin included — can see another
account's documents; the only thing `is_admin` decides is who claimed the instance.

### Signing in

**Claim the instance immediately after the first deploy.** Until someone registers, the
sign-in screen offers *Create the first account* to anyone who reaches the URL, and that first
account becomes the admin. Registration then closes; set `ALLOW_REGISTRATION=true` if you
want further self-service sign-ups.

Sessions are an HttpOnly cookie (`SESSION_LIFETIME_DAYS`, default 30). Set `APP_BASE_URL` to
the real public URL: it is what makes the cookie `Secure` on https, and what the OIDC redirect
URI is built from.

#### Single sign-on (Authentik)

Optional, one provider, and it must be a **confidential** client — a client ID alone is not
enough. In Authentik, create an OAuth2/OpenID *Provider*:

- Client type: **Confidential**
- Redirect URI: `<APP_BASE_URL>/api/v1/auth/oidc/callback`
- Scopes: `openid`, `email`, `profile` — an email claim is required; a user without one is
  rejected rather than filed under a guessed address

Then put its values in `.env` (or the Dokploy Environment tab):

```bash
OIDC_ISSUER=https://auth.example.com/application/o/document-router/
OIDC_CLIENT_ID=...
OIDC_CLIENT_SECRET=...
OIDC_PROVIDER_NAME=Authentik      # the label on the sign-in button
```

`OIDC_ISSUER` is the provider's *OpenID Configuration Issuer*; everything else is discovered
from `<issuer>/.well-known/openid-configuration`. Restart the API after changing these.

Signing in through the provider matches on its `sub`, falling back to the email address — so
using SSO with the address of an existing password account links the two rather than creating
a second one. If nobody has registered yet, the first person through SSO becomes the admin.

Anyone the provider lets through gets an account on first sign-in — so decide who may use
the app in Authentik, by binding a group or policy to the application.

Other providers implementing OIDC discovery should work, but Authentik is the one this was
built against.

### Your own AI agent

Your agent, such as OpenCode, can upload documents, correct the suggested name and folder, file
them, and link them to a Cash-Flow transaction.

1. In **Settings → Agent access**, press **New token**, name it, and choose what it may do.
2. Run the command shown there on the computer your agent runs on. For OpenCode that is:

   ```bash
   opencode mcp add document-router --url https://your-host/api/v1/mcp --header "Authorization=Bearer adr_…"
   ```

   It stores the token in OpenCode's own config file. Any other MCP client that speaks
   Streamable HTTP works with the same URL and header.
3. Check it with `opencode mcp list`, then ask for example: *"File ~/Downloads/invoice.pdf in the
   document router. Book it in Cash-Flow first and link the two."*

The agent uploads with a one-time `curl` command, so it needs to be allowed to run `curl`, and
`APP_BASE_URL` must be the address this app has for that computer. Linking needs the Cash-Flow
connection in Settings, and a booked transaction: an entry still in Pending can't be linked.

Everything it does shows in Activity as "you via OpenCode", and a filing can be undone in Done.
Revoking the token in Settings ends its access at once.

### Rotating SECRET_KEY

`SECRET_KEY` is the Fernet key that encrypts every user's Nextcloud app password and AI API
keys. **Changing it makes them permanently unreadable** — every user has to re-enter theirs in
Settings. Nothing else in the database is encrypted, so there is no other data
loss, but do plan the rotation:

1. Have the AI API key to hand (you cannot read it back out of the app — it is write-only).
2. Replace `SECRET_KEY` in `.env` and run `just down && just up`.
3. Re-enter the API key in Settings.

### Backups

The SQLite database is the only thing worth backing up. Documents themselves live on the
WebDAV server and are never stored locally — the app streams them for preview and moves them
server-side, so a lost database costs you the review queue, history, and settings, not any
file.

```bash
just backup              # writes ./backups/app-<timestamp>.db
```

This uses SQLite's own backup API rather than copying `app.db`. The database runs in WAL mode,
where a plain file copy can miss pages that are committed but still only in the `-wal` file —
a backup that looks fine and silently loses recent work. It runs against the live database and
needs no downtime.

To restore, stop the stack, replace `app.db` inside the volume, and start again. The stale
`-wal` and `-shm` sidecars have to go with it — they belong to the database you are replacing:

```bash
just down
docker compose -f deploy/docker-compose.yml run --rm --no-deps \
  --entrypoint sh -v "$PWD/backups:/backups" api \
  -c 'rm -f /data/app.db-wal /data/app.db-shm && cp /backups/app-<timestamp>.db /data/app.db'
just up
```

(`--entrypoint sh` is required: the image's entrypoint runs migrations and starts the API, so
without overriding it the arguments are ignored and you get a running server, not a restore.)

The database lives in the named Docker volume `appdata`. `just down` keeps it; only an
explicit `docker compose -f deploy/docker-compose.yml down -v` destroys it.

### Monitoring

Logs go to stdout: `LOG_FORMAT=json` gives one object per line for a collector, and every line
carries `req=<id>` or `tick=<id>` so one request or one poller run can be pulled out together.
The id is also in each response's `X-Request-ID` header, and the browser console quotes it when
an API call fails.

For Prometheus, set `METRICS_TOKEN` to a long random string (`openssl rand -hex 32`) and
restart. `/api/v1/metrics` then answers a bearer token; while the variable is empty it answers
404. It goes through the same `/api` proxy as the app, so nothing else changes:

```yaml
scrape_configs:
  - job_name: docrouter
    scheme: https
    metrics_path: /api/v1/metrics
    authorization:
      credentials: <METRICS_TOKEN>
    static_configs:
      - targets: ["docs.example.com"]
```

Everything is prefixed `docrouter_`: HTTP requests by route template, AI steps by task, step and
outcome, tokens by prompt/completion, fallbacks, analyses, ingests, review decisions, OCR, poller
runs, WebDAV operations and reachability, sign-ins, and document counts by status. Three alerts
worth starting with:

```yaml
groups:
  - name: docrouter
    rules:
      - alert: DocrouterPollerStale
        # Three missed ticks at the default 60s interval.
        expr: time() - docrouter_poller_last_tick_timestamp_seconds > 180
        for: 5m
      - alert: DocrouterWebdavUnreachable
        expr: docrouter_webdav_reachable == 0
        for: 10m
      - alert: DocrouterAnalysesFailing
        expr: |
          sum(rate(docrouter_analyses_total{outcome="failed"}[1h]))
            / sum(rate(docrouter_analyses_total[1h])) > 0.5
        for: 30m
```

Token usage per document, and who did what, is on each user's Activity page rather than
in Prometheus.

### Scaling note

The API runs a **single** Uvicorn worker on purpose. The poller that watches the WebDAV folder
runs in-process, so a second worker would be a second poller ingesting the same documents and
making duplicate LLM calls. If throughput ever becomes a problem, split the poller into its own
process — do not raise the worker count. (The metrics registry assumes one process too: a second
worker would each count only its own requests.)
