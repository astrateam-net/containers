# middleware-manager

`ghcr.io/astrateam-net/middleware-manager` — [Middleware Manager](https://github.com/hhftechnology/middleware-manager)
built from source at the upstream tag, plus [`patches/`](patches/). Build stages mirror upstream's
Dockerfile; only the source comes from a patched checkout.

## Patches

| Patch | What |
|---|---|
| `0001-bearer-token-for-traefik-config` | Bearer auth on both hops of `/traefik-config` (Pangolin 1.27.2 `traefik.config_token`). |

Pangolin's `/api/v1/traefik-config` carries every org's backends, header values and gateway trust
tokens; Middleware Manager proxies it to Traefik on its own `/api/v1/traefik-config`. Upstream sends
no token to Pangolin and checks none from Traefik. The patch adds:

| Env | Effect |
|---|---|
| `PANGOLIN_CONFIG_TOKEN` | Sent as `Authorization: Bearer …` on every request to Pangolin's `/traefik-config` (takes precedence over the data source's basic auth). Equals Pangolin's `traefik.config_token`. |
| `TRAEFIK_CONFIG_TOKEN` | Required as `Authorization: Bearer …` on `GET /api/traefik-config` and `GET /api/v1/traefik-config`, else `401`. Set the same value in Traefik's `providers.http.headers`. |

Each also reads `<NAME>_FILE` (e.g. a Docker secret under `/run/secrets`); an unreadable `_FILE` is
fatal. Unset = upstream behaviour.

A Renovate bump of `VERSION` fails the build if the patch no longer applies — rebase it then.

```bash
mise run local-build middleware-manager
```
