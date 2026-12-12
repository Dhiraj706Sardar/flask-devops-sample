# Collaborative Workspace API (`flask-devops-sample` v3.0)

A stateless, pure JSON REST API microservice—inspired by Notion—built with **Flask**, **PostgreSQL**, and **Redis**. Teams organize hierarchical pages composed of structured content blocks, manage workspace-scoped tasks (list, Kanban board ordering, and calendar due dates), collaborate via threaded comments, and recover soft-deleted items from a 30-day Trash.

Designed for container and Kubernetes `restricted` PodSecurity environments with multi-stage non-root Docker builds (`10001:10001`), dual-dialect PostgreSQL/SQLite versioned migrations, Redis-backed rate limiting and namespace-versioned caching, `X-Request-ID` correlation, and GitHub Actions CI/CD.

---

## Key Features

- **Pure JSON API Microservice**: Decoupled `application/json` backend (no server-rendered HTML templates or static UI assets).
- **Onboarding & Multi-Tenant Workspaces**: Registering a user atomically provisions a `"Personal"` workspace with `owner` role; users can create additional workspaces and invite collaborators.
- **5-Tier Workspace RBAC**: `owner > admin > editor > commenter > viewer`, with escalation guards and last-owner protection (`409 last_owner_protected`).
- **Hierarchical Pages & Structured Blocks**: Nested pages up to 20 levels deep with cycle detection (`409 cycle_detected`), optimistic concurrency (`expected_updated_at` -> `409 stale_revision`), and 11 validated block types (`paragraph`, `heading_1`–`3`, `bulleted_list`, `numbered_list`, `to_do`, `code`, `quote`, `callout`, `divider`).
- **Workspace-Scoped Tasks**: Filterable by `status`, `priority`, `assignee_id`, `page_id`, `tag`, `due_from`, `due_to`, and `trashed`, with integer `position` ordering, server-side pagination, and `/stats` aggregation (`overdue` count).
- **Threaded Comments**: Polymorphic comments on active `page` or `task` targets with 1-level reply threading (`parent_comment_id`) and resolution tracking (`is_resolved`).
- **30-Day Soft-Delete Trash & Restore**: Soft-deleting a page cascades across its active subtree; restoring re-parents to root if the original parent is trashed or deleted; permanent deletion (`?permanent=true`) requires `admin` or `owner`.
- **Production Hardening**: Fail-fast `JWT_SECRET` validation when `APP_ENV=production`, fixed-window rate limiting, `X-Request-ID` propagation, single-line structured JSON request logs, and standardized error envelopes.

---

## Requirements

- Python 3.12+
- Docker & Docker Compose (for containerized PostgreSQL + Redis local stack)
- `kubectl` (for Kubernetes Kustomize rendering / deployment via `./deploy.sh`)

---

## Running the Service

### 1. Local Python / Gunicorn (SQLite + In-Memory Cache)

```bash
./run.sh            # Creates .venv, installs requirements.txt, starts Flask on :5000
./run.sh --gunicorn # Starts Gunicorn on :5000
```

Or manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

### 2. Docker Compose (PostgreSQL 16 + Redis 7 + Gunicorn)

```bash
docker compose up --build
```

The API is available at `http://localhost:5000` with `APP_ENV=development` and `APP_VERSION=3.0.0-local`.

### 3. Running Tests

All automated tests use Python's standard-library `unittest` against in-memory SQLite and in-memory cache (`pytest` compatible, zero extra test dependencies in `requirements.txt`):

```bash
python -m unittest discover -s tests -v
```

---

## Configuration & Environment Variables

| Variable | Default | Description |
|---|---|---|
| `APP_NAME` | `flask-devops-sample` | Service name returned by `GET /` and `GET /api/info` |
| `APP_VERSION` | `3.0.0` | Service version string (`3.0.0-local` in `compose.yaml`, `3.0.0` in K8s) |
| `APP_ENV` | `development` | Runtime environment (`development` or `production`) |
| `DATABASE_URL` | `sqlite:////tmp/flask_tasks.db` | SQLite or PostgreSQL connection string (`postgresql://...`) |
| `REDIS_URL` | `""` | Redis URL (`redis://redis:6379/0`); empty falls back to in-memory cache |
| `JWT_SECRET` | Random per process in dev | HS256 signing secret (**required in production**, see below) |
| `JWT_EXPIRES_SECONDS` | `86400` | JWT lifetime in seconds (24 hours) |
| `RATE_LIMIT_AUTH_PER_MIN` | `20` | Requests/min per IP+route on `/api/auth/register` and `/api/auth/login` (`<= 0` disables) |
| `RATE_LIMIT_API_PER_MIN` | `120` | Requests/min per user (or IP) on authenticated API routes (`<= 0` disables) |
| `TRASH_RETENTION_DAYS` | `30` | Retention window exposed as `retention_days` and `expires_at` on trashed items |
| `PORT` | `5000` | HTTP listen port when running `python app.py` directly |

> **Production `JWT_SECRET` Fail-Fast Requirement**:
> When `APP_ENV=production` (and `TESTING` is false), startup raises `RuntimeError` if `JWT_SECRET` is unset, empty, or starts with `change-me`.
>
> **Kubernetes Production Note**: `k8s/base/secret.yaml` ships with placeholder `JWT_SECRET: change-me-jwt-secret-in-prod`. Before deploying `k8s/overlays/prod` (`APP_ENV: "production"`), override the secret via **SealedSecrets** or **ExternalSecrets** (or a cluster Secret override) with a strong random value.

---

## Request Correlation, Rate Limiting & Error Envelope

### Request Correlation (`X-Request-ID`) & Structured Logs
- Clients may send `X-Request-ID` matching `[A-Za-z0-9_-]{1,64}`; invalid or missing values generate a UUID4.
- Every response (including `4xx`/`5xx`) echoes `X-Request-ID`.
- Every completed request emits a single-line JSON log containing `request_id`, `method`, `path`, `status`, `duration_ms`, `user_id`, and `workspace_id`.

### Rate-Limit Headers
- Every rate-limited response includes `X-RateLimit-Limit` and `X-RateLimit-Remaining`.
- Exceeding the fixed 60-second window returns `429 Too Many Requests` with `Retry-After` (seconds).

### Standard JSON Error Envelope
All `4xx` and `5xx` responses return `application/json`:

```json
{
  "error": {
    "code": "conflict",
    "message": "Cannot move a page inside its own descendant",
    "request_id": "9f8c2c7e-4b3a-4e2f-9a1e-1d8a7b6c5d4e",
    "details": {}
  }
}
```

(`details` is included when contextual metadata applies, such as `{"current_updated_at": "..."}` on `409 stale_revision`.)

Common error codes:
- `400`: `validation_error`, `page_not_in_workspace`, `assignee_not_workspace_member`
- `401`: `unauthorized`
- `403`: `forbidden`
- `404`: `not_found`
- `405`: `method_not_allowed`
- `409`: `conflict`, `cycle_detected`, `cannot_nest_under_trashed_page`, `stale_revision`, `last_owner_protected`
- `422`: `unprocessable_entity`
- `429`: `rate_limited`
- `500`: `internal_error`

---

## 5-Tier Workspace RBAC Roles

| Capability | `owner` | `admin` | `editor` | `commenter` | `viewer` |
|---|:---:|:---:|:---:|:---:|:---:|
| View workspace, pages, tasks, comments & Trash | Yes | Yes | Yes | Yes | Yes |
| Post comments & edit/delete/resolve own comment | Yes | Yes | Yes | Yes | No |
| Resolve/reopen any comment thread | Yes | Yes | Yes | Own only | No |
| Create/edit/move pages & tasks; soft-delete & restore | Yes | Yes | Yes | No | No |
| Permanent delete (`?permanent=true`) pages & tasks | Yes | Yes | No | No | No |
| Edit workspace metadata; invite/update/remove non-owners | Yes | Yes | No | No | No |
| Edit/delete any comment | Yes | Yes | No | No | No |
| Assign/demote/remove `owner` & delete workspace | Yes | No | No | No | No |
| Self-leave workspace (if not sole remaining `owner`) | Yes | Yes | Yes | Yes | Yes |

---

## API Endpoint Reference

All API endpoints except `/`, `/health`, `/ready`, `/api/info`, `/api/auth/register`, and `/api/auth/login` require `Authorization: Bearer <access_token>`.

### Health & Service Metadata
| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/` | Public | Service metadata JSON (`application`, `version`, `status`, `api_base`) |
| `GET` | `/health` | Public | Liveness probe (`{"status": "healthy"}`) |
| `GET` | `/ready` | Public | Readiness probe checking DB & cache (`200` or `503`) |
| `GET` | `/api/info` | Public | Metadata + active `database` (`postgresql`\|`sqlite`) & `cache` (`redis`\|`memory`) |

### Authentication (`/api/auth`)
| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/api/auth/register` | Public (`auth` rate limit) | Register `{username, email, password}`; atomically provisions `"Personal"` workspace (`201`) |
| `POST` | `/api/auth/login` | Public (`auth` rate limit) | Authenticate with `{username \| email, password}` (`200`) |
| `POST` | `/api/auth/logout` | Bearer | Revoke current JWT `jti` (`200`) |
| `GET` | `/api/auth/me` | Bearer | Fetch authenticated user profile (`200`) |

### Workspaces & Members (`/api/workspaces`)
| Method | Path | Role | Description |
|---|---|---|---|
| `GET` | `/api/workspaces` | Bearer | List authenticated user's workspaces (`?limit=50&offset=0`) |
| `POST` | `/api/workspaces` | Bearer | Create workspace `{name, slug?}` with caller as `owner` (`201`) |
| `GET` | `/api/workspaces/<ws_id>` | `viewer+` | Workspace details, caller `role`, and `members` roster |
| `PATCH` | `/api/workspaces/<ws_id>` | `admin+` | Update `{name?, slug?}` |
| `DELETE` | `/api/workspaces/<ws_id>` | `owner` | Hard-delete workspace and cascaded data |
| `POST` | `/api/workspaces/<ws_id>/members` | `admin+` | Add user by `{email \| username, role}` (`owner` role requires `owner`) |
| `PATCH` | `/api/workspaces/<ws_id>/members/<user_id>` | `admin+` | Update member `{role}` (protects last `owner`) |
| `DELETE` | `/api/workspaces/<ws_id>/members/<user_id>` | `admin+` or self | Remove member or self-leave (protects last `owner`) |

### Hierarchical Pages & Blocks (`/api/workspaces/<ws_id>/pages`)
Supported block types: `paragraph`, `heading_1`, `heading_2`, `heading_3`, `bulleted_list`, `numbered_list`, `to_do` (`checked`), `code` (`language`), `quote`, `callout` (`icon`), `divider` (max 500 blocks, max 256 KB serialized, max nesting depth 20).

| Method | Path | Role | Description |
|---|---|---|---|
| `GET` | `/api/workspaces/<ws_id>/pages` | `viewer+` | List pages (`?parent_id=<id\|root>&trashed=false\|true&favorite=true\|false&limit=50&offset=0`); cached 30s |
| `POST` | `/api/workspaces/<ws_id>/pages` | `editor+` | Create page `{title?, parent_id?, icon?, blocks?, is_favorite?}` (`201`) |
| `GET` | `/api/workspaces/<ws_id>/pages/<page_id>` | `viewer+` | Fetch `page` with `blocks` plus non-trashed `children` summaries |
| `PATCH` | `/api/workspaces/<ws_id>/pages/<page_id>` | `editor+` | Update `{title?, icon?, parent_id?, blocks?, is_favorite?, expected_updated_at?}` |
| `DELETE` | `/api/workspaces/<ws_id>/pages/<page_id>` | `editor+` / `admin+` | Soft-delete subtree (`?permanent=false`, `editor+`) or hard-delete (`?permanent=true`, `admin+`) |
| `POST` | `/api/workspaces/<ws_id>/pages/<page_id>/restore` | `editor+` | Restore trashed page (re-parents to `null` if parent is missing/trashed) |

### Workspace-Scoped Tasks (`/api/workspaces/<ws_id>/tasks`)
| Method | Path | Role | Description |
|---|---|---|---|
| `GET` | `/api/workspaces/<ws_id>/tasks` | `viewer+` | List tasks (`?status=&priority=&assignee_id=&page_id=&tag=&due_from=&due_to=&trashed=false&limit=50&offset=0`); cached 30s |
| `GET` | `/api/workspaces/<ws_id>/tasks/stats` | `viewer+` | Active task counts (`total`, `by_status`, `by_priority`, `overdue`); cached 30s |
| `POST` | `/api/workspaces/<ws_id>/tasks` | `editor+` | Create task `{title, description?, status?, priority?, page_id?, assignee_id?, due_date?, tags?, position?}` (`201`) |
| `GET` | `/api/workspaces/<ws_id>/tasks/<task_id>` | `viewer+` | Fetch single task |
| `PATCH` | `/api/workspaces/<ws_id>/tasks/<task_id>` | `editor+` | Partial update (explicit `null` clears `page_id`, `assignee_id`, `due_date`) |
| `DELETE` | `/api/workspaces/<ws_id>/tasks/<task_id>` | `editor+` / `admin+` | Soft-delete (`?permanent=false`, `editor+`) or hard-delete (`?permanent=true`, `admin+`) |
| `POST` | `/api/workspaces/<ws_id>/tasks/<task_id>/restore` | `editor+` | Restore trashed task |

### Threaded Comments (`/api/workspaces/<ws_id>/comments`)
| Method | Path | Role | Description |
|---|---|---|---|
| `GET` | `/api/workspaces/<ws_id>/comments` | `viewer+` | List comments (`?target_type=page\|task&target_id=<id>&resolved=true\|false`) |
| `POST` | `/api/workspaces/<ws_id>/comments` | `commenter+` | Post comment `{target_type, target_id, body, parent_comment_id?}` on active target (`201`) |
| `PATCH` | `/api/workspaces/<ws_id>/comments/<comment_id>` | `commenter+` | Update `body` (author or `admin+`) and/or `is_resolved` (author or `editor+`) |
| `DELETE` | `/api/workspaces/<ws_id>/comments/<comment_id>` | `commenter+` | Delete comment (author or `admin+`) |

---

## `curl` Walkthrough (Journeys J1–J6)

Assuming the server is running on `http://localhost:5000`:

### Health & Service Info
```bash
curl -s http://localhost:5000/
curl -s http://localhost:5000/ready
curl -s http://localhost:5000/api/info
```

### J1: Register Users & Auto-Provision Personal Workspaces
```bash
# Register Ava (returns JWT + auto-created "Personal" workspace)
AVA_AUTH=$(curl -s -X POST http://localhost:5000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"ava","email":"ava@company.com","password":"password123"}')
echo "$AVA_AUTH"
AVA_TOKEN=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])' <<< "$AVA_AUTH")

# Register Jordan (collaborator)
JORDAN_AUTH=$(curl -s -X POST http://localhost:5000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"jordan","email":"jordan@company.com","password":"password123"}')
JORDAN_TOKEN=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])' <<< "$JORDAN_AUTH")
```

### J2: Create Team Workspace & Invite Member
```bash
WS_RESP=$(curl -s -X POST http://localhost:5000/api/workspaces \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"Platform Engineering"}')
echo "$WS_RESP"
WS_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["workspace"]["id"])' <<< "$WS_RESP")

# Invite Jordan as commenter
curl -s -X POST "http://localhost:5000/api/workspaces/$WS_ID/members" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"email":"jordan@company.com","role":"commenter"}'
```

### J3: Create Nested Pages & Structured Blocks
```bash
# Root page
ROOT_PAGE=$(curl -s -X POST "http://localhost:5000/api/workspaces/$WS_ID/pages" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title":"Kubernetes Runbooks","icon":"📘"}')
ROOT_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["page"]["id"])' <<< "$ROOT_PAGE")

# Child page with structured blocks
CHILD_PAGE=$(curl -s -X POST "http://localhost:5000/api/workspaces/$WS_ID/pages" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"title\": \"Postgres Failover\",
    \"parent_id\": $ROOT_ID,
    \"icon\": \"🐘\",
    \"is_favorite\": true,
    \"blocks\": [
      {\"id\": \"b1\", \"type\": \"heading_1\", \"content\": \"Failover Procedure\"},
      {\"id\": \"b2\", \"type\": \"to_do\", \"content\": \"Verify replication lag\", \"checked\": false},
      {\"id\": \"b3\", \"type\": \"code\", \"content\": \"pg_isready\", \"language\": \"bash\"}
    ]
  }")
echo "$CHILD_PAGE"
PAGE_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["page"]["id"])' <<< "$CHILD_PAGE")
UPDATED_AT=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["page"]["updated_at"])' <<< "$CHILD_PAGE")

# Optimistic update using expected_updated_at
curl -s -X PATCH "http://localhost:5000/api/workspaces/$WS_ID/pages/$PAGE_ID" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"title\":\"Postgres Failover v2\",\"expected_updated_at\":\"$UPDATED_AT\"}"
```

### J4: Create & Track Page-Linked Tasks
```bash
TASK_RESP=$(curl -s -X POST "http://localhost:5000/api/workspaces/$WS_ID/tasks" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{
    \"title\": \"Test pg_basebackup restore\",
    \"priority\": \"high\",
    \"due_date\": \"2026-12-20\",
    \"tags\": [\"sre\", \"db\"],
    \"page_id\": $PAGE_ID,
    \"position\": 0
  }")
echo "$TASK_RESP"
TASK_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["task"]["id"])' <<< "$TASK_RESP")

# Move card on Kanban board and inspect stats
curl -s -X PATCH "http://localhost:5000/api/workspaces/$WS_ID/tasks/$TASK_ID" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"status":"in_progress","position":0}'

curl -s "http://localhost:5000/api/workspaces/$WS_ID/tasks?tag=sre" \
  -H "Authorization: Bearer $AVA_TOKEN"

curl -s "http://localhost:5000/api/workspaces/$WS_ID/tasks/stats" \
  -H "Authorization: Bearer $AVA_TOKEN"
```

### J5: Post & Resolve Threaded Comments
```bash
# Jordan (commenter) posts a comment
COMMENT_RESP=$(curl -s -X POST "http://localhost:5000/api/workspaces/$WS_ID/comments" \
  -H "Authorization: Bearer $JORDAN_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"target_type\":\"page\",\"target_id\":$PAGE_ID,\"body\":\"Should we add an RTO < 5m target?\"}")
echo "$COMMENT_RESP"
COMMENT_ID=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["comment"]["id"])' <<< "$COMMENT_RESP")

# Ava (owner/editor+) resolves the thread
curl -s -X PATCH "http://localhost:5000/api/workspaces/$WS_ID/comments/$COMMENT_ID" \
  -H "Authorization: Bearer $AVA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"is_resolved":true}'
```

### J6: Soft-Delete to Trash, Restore & Permanent Purge
```bash
# Soft-delete page (moves to Trash with 30-day retention metadata)
curl -s -X DELETE "http://localhost:5000/api/workspaces/$WS_ID/pages/$PAGE_ID" \
  -H "Authorization: Bearer $AVA_TOKEN"

# List Trash
curl -s "http://localhost:5000/api/workspaces/$WS_ID/pages?trashed=true" \
  -H "Authorization: Bearer $AVA_TOKEN"

# Restore from Trash
curl -s -X POST "http://localhost:5000/api/workspaces/$WS_ID/pages/$PAGE_ID/restore" \
  -H "Authorization: Bearer $AVA_TOKEN"

# Permanently delete (admin/owner only)
curl -s -X DELETE "http://localhost:5000/api/workspaces/$WS_ID/pages/$PAGE_ID?permanent=true" \
  -H "Authorization: Bearer $AVA_TOKEN"
```

---

## Container, Kubernetes & CI/CD

### Docker Build & Security Posture
- Multi-stage `Dockerfile` installs production dependencies (`requirements.txt` only) into `/opt/venv` and copies app files with `--chown=10001:10001`.
- Runs as numeric non-root `USER 10001:10001` with `HEALTHCHECK` against `/health` and Gunicorn `--worker-tmp-dir /dev/shm`.

### Kubernetes Kustomize Overlays
- `k8s/base/deployment.yaml` enforces `restricted` PodSecurity (`runAsNonRoot: true`, `10001:10001`, `readOnlyRootFilesystem: true`, `/tmp` `emptyDir`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, `RuntimeDefault` seccomp) and `startupProbe` on `/ready`.
- `k8s/overlays/dev` sets `APP_ENV: "development"`, `replicas: 1`, and `newTag: main`.
- `k8s/overlays/prod` uses `APP_ENV: "production"` from `k8s/base/configmap.yaml`, `replicas: 3`, and `newTag: main`.

Render or deploy with `deploy.sh` (which resolves the GHCR repository dynamically from `git remote get-url origin` and tag from `--tag`, git tag, branch, or SHA):

```bash
./deploy.sh local --dry-run
./deploy.sh prod --dry-run
./deploy.sh local
./deploy.sh prod
```

### CI/CD Pipeline
`.github/workflows/ci-cd.yml` runs:
1. `python -m unittest discover -s tests -v`
2. `ruff` Python lint, `hadolint` Dockerfile lint, and `kubectl kustomize` + `kubeconform -strict` for `k8s/overlays/dev` and `k8s/overlays/prod`
3. Docker build, Trivy vulnerability scan (SARIF upload + `CRITICAL` gate), and GHCR publish on `main` and `v*` tags.
