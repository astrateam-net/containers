# sourcemeta-one-apicurio

[Sourcemeta One](https://one.sourcemeta.com) dynamically synchronized from an Apicurio Registry v3 instance — no image rebuilds required when schemas are published.

## How It Works

An embedded Python 3 supervisor (`apicurio-one-sync`, stdlib only) polls Apicurio Registry REST API v3, materializes public groups (configured via `PUBLIC_GROUPS`) and any group or artifact labeled `visibility=public` into a Sourcemeta One workspace, runs `/usr/bin/sourcemeta-one-index` into an isolated output slot, and reloads `/usr/bin/sourcemeta-one-server` only when indexing succeeds.

## Ports

- `8000` — Sourcemeta One HTTP server (HTML Explorer UI, JSON Schema & OpenAPI endpoints, `/self/v1/*`)
- `8081` — Admin & observability server:
  - `GET /healthz` — liveness check
  - `GET /readyz` — readiness check (verifies live `sourcemeta-one-server` `/self/v1/health`)
  - `GET /status` — JSON sync snapshot (collections, schemas, SHA-256, index latency, last error)
  - `GET /catalog` — clean JSON listing of all published public schemas (with portal, schema, and bundle URLs)
  - `GET /search-proxy` — filtered proxy over `/self/v1/api/search` that excludes internal `/self/*` meta-schemas
  - `GET /metrics` — Prometheus exposition metrics
  - `POST /reload` — trigger an immediate re-sync

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `APICURIO_URL` | *(required)* | Base URL of Apicurio Registry (e.g. `http://apicurio-registry:8080`) |
| `PUBLIC_URL` | *(required)* | Public origin of the catalog (e.g. `https://schemas.astrateam.net`) |
| `APICURIO_API_KEY` / `APICURIO_API_KEY_FILE` | `""` | Optional read-only API key for discovering labeled schemas in private groups |
| `APICURIO_AUTH_HEADER` | `X-Api-Key` | Header used to send `APICURIO_API_KEY` |
| `APICURIO_AUTH_SCHEME` | `""` | Optional auth scheme prefix (e.g. `Bearer`) |
| `PUBLIC_LABELS` | `visibility=public,public=true,public` | Comma-separated label selectors (`key=value` or bare `key`) that mark groups or artifacts as public |
| `PUBLIC_GROUPS` | `""` | Optional comma-separated group IDs always published regardless of labels |
| `EXCLUDED_ARTIFACTS` | `index` | Comma-separated artifact IDs skipped during schema indexing |
| `ARTIFACT_TYPES` | `JSON,OPENAPI` | Comma-separated Apicurio artifact types ingested |
| `BRANCH_PATTERN` | `^v[0-9]+$` | Regex for published branches (falls back to `latest` if none match) |
| `SITE_NAME` | `AstraTeam Public` | Title displayed in Sourcemeta One navbar |
| `SITE_DESCRIPTION` | `Public JSON Schema catalog` | Meta description |
| `ACTION_TITLE` / `ACTION_ICON` / `ACTION_URL` | `""` | Optional navbar CTA button |
| `HIDE_VENDOR_FOOTER` | `true` | Replace upstream Sourcemeta footer and "Need Help?" link with clean branded footer |
| `HIDE_SELF_DIRECTORY` | `false` | Hide the "Special directories / self" section on the home page |
| `FOOTER_TEXT` | `""` | Custom left footer text |
| `FOOTER_LINK_TITLE` / `FOOTER_LINK_URL` | `""` | Optional right footer link |
| `BRAND_LOGO_DATA_URI` / `FAVICON_DATA_URI` | `""` | Optional inline SVG data URIs for navbar monogram and browser favicon |
| `HTML_HEAD` | `""` | Optional extra HTML injected into `<head>` |
| `SYNC_INTERVAL_SECONDS` | `15` | Poll interval in seconds |
| `SOURCEMETA_ONE_PORT` | `8000` | Port for `sourcemeta-one-server` |
| `ADMIN_PORT` | `8081` | Port for admin/metrics/health server |
| `LOG_LEVEL` | `INFO` | Structured JSON log level |
