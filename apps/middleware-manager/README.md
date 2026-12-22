# middleware-manager

`ghcr.io/astrateam-net/middleware-manager` builds [Middleware Manager](https://github.com/hhftechnology/middleware-manager)
from the release pinned in `docker-bake.hcl`. The UI uses upstream's pinned pnpm
and lockfile. The Go binary uses the pure-Go SQLite driver. The release tag
sets the version returned by `/api/version` and used for database backups.

## Patches

| Patch | Purpose |
|---|---|
| `0001-bearer-token-for-traefik-config` | Connects Docker secrets to the upstream bearer and provider token checks. |
| `0002-peer-router-federation` | Routes HTTP/2 requests for resources owned by another node over authenticated TLS. |

## Configuration credentials

The configuration contains backend addresses and headers. Keep the provider
and management interfaces private. Tower mounts secrets at runtime.

| Setting | Behaviour |
|---|---|
| `PANGOLIN_API_URL` | Set the local API base ending in `/api/v1`. The Pangolin data source in `config.json` must match it. |
| `PANGOLIN_CONFIG_TOKEN_FILE` | Secret used for the pinned Pangolin configuration endpoint and explicitly configured peer Pangolins. Local watchers and connection checks use the same credentials. The mounted value stays out of `config.json`. |
| `TRAEFIK_CONFIG_TOKEN_FILE` | Expected bearer for both `/api/traefik-config` and `/api/v1/traefik-config`. Traefik sends it in `providers.http.headers.Authorization`. |
| `ADMIN_TOKEN_FILE` | Upstream management API and dashboard token. Use a separate secret of at least 16 characters, different from the provider token. |

The two configuration tokens can also be supplied without the `_FILE` suffix.
The mounted file takes precedence. An empty or unreadable configured file
stops startup. Without a Traefik token override the upstream `PROVIDER_TOKEN`
applies. Credentials on a configuration request never follow a redirect.

## Peer federation

Set `PANGOLIN_PEERS` to a comma-separated list of
`<name>=<pangolin_api_url>|<https_peer_url>` entries. Omit the local node.
Without this setting the provider serves its local configuration only.

Set `PANGOLIN_PEER_TRUSTED_IPS` to the comma-separated CIDRs of the peer
network. The peer entrypoint must verify client certificates. The receiving
Badger middleware uses `X-Real-Ip` from trusted peers. Keep the public
entrypoint's original Badger configuration and client-IP trust settings.

## Verification

The build applies both patches to a clean upstream checkout and runs focused
Go tests. A Renovate bump needs a rebase if either patch fails to apply.

```bash
mise run local-build middleware-manager
```

## Traefik contract

The file provider supplies the `peer-sni@file` parent router with required
client authentication and `peer-transport@file` with the peer CA, client
certificate and verified server name. The manager attaches local peer
children via `parentRefs`, including wildcard rules. Standalone wildcard
routers could fall back to default TLS. Custom resource TLS options stay
local. Peers must use HTTPS. The old `PANGOLIN_PEER_ENTRYPOINT` setting
is superseded by the file-provider parent.

On a peer configuration outage, fresh owners take precedence over cached
ones. A cached peer snapshot expires after 30 seconds on subsequent builds.
