# pangolin

`ghcr.io/astrateam-net/pangolin` — the upstream `fosrl/pangolin:ee-postgresql-<VERSION>` image with
[`patches/`](patches/) applied to its bundled `dist/server.mjs`.

## Patches

| Patch | What |
|---|---|
| `wildcard-exit-nodes.mjs` | Gerbil's `/gerbil/get-resolved-hostname` resolves wildcard resources. |

With several exit nodes, Gerbil asks Pangolin which node holds the site behind an SNI hostname.
Upstream `resolveExitNodes` matches `resources.fullDomain` exactly, so `x.a.b` never finds the
`*.a.b` resource: Gerbil serves it from its own Traefik, which on any node but the newt site's has no
router for it (404). The patch resolves the resource Traefik would route — exact `x.a.b`, else
`*.x.a.b` with `matchBaseDomain`, else wildcard `*.a.b` (one label, as `buildHostRule`'s
`HostRegexp`) — and runs upstream's query on that domain unchanged. Upstream:
[fosrl/pangolin#4305](https://github.com/fosrl/pangolin/issues/4305) — drop the patch once it is fixed.

The build fails if the bundle no longer contains the function as expected — re-check the patch
against the new upstream source then.

```bash
mise run local-build pangolin
```
