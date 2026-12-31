# containers

Custom container images for homelab and office infrastructure, published to `ghcr.io/astrateam-net`.

Images are built for `linux/amd64` and `linux/arm64`, versioned with semver tags, and updated automatically by Renovate.

---

## Images

| App | Image | Version |
|-----|-------|---------|
| [actions-runner](apps/actions-runner/) | `ghcr.io/astrateam-net/actions-runner` | `2.338.2` |
| [astravaultnet](apps/astravaultnet/) | `ghcr.io/astrateam-net/astravaultnet` | `0.45.19` |
| [bird-maxmind](apps/bird-maxmind/) | `ghcr.io/astrateam-net/bird-maxmind` | `0.1.2` |
| [camoucat](apps/camoucat/) | `ghcr.io/astrateam-net/camoucat` | `0.5.13` |
| [ci-ansible](apps/ci-ansible/) | `ghcr.io/astrateam-net/ci-ansible` | `1.2.0` |
| [ci-opentofu](apps/ci-opentofu/) | `ghcr.io/astrateam-net/ci-opentofu` | `1.13.11` |
| [cnpg-pg-cron](apps/cnpg-pg-cron/) | `ghcr.io/astrateam-net/cnpg-pg-cron` | `1.6.8` |
| [dnsweaver](apps/dnsweaver/) | `ghcr.io/astrateam-net/dnsweaver` | `3.6.1` |
| [gerbil-traefik-s6](apps/gerbil-traefik-s6/) | `ghcr.io/astrateam-net/gerbil-traefik-s6` | `1.6.0` |
| [gh-actions-runner](apps/gh-actions-runner/) | `ghcr.io/astrateam-net/gh-actions-runner` | `0.3.0` |
| [gotenberg](apps/gotenberg/) | `ghcr.io/astrateam-net/gotenberg` | `8.40.0` |
| [inbox-zero](apps/inbox-zero/) | `ghcr.io/astrateam-net/inbox-zero` | `122474b7d3197822e951d56f43d1b5f14141c335` |
| [inbox-zero-unsubscribe-router](apps/inbox-zero-unsubscribe-router/) | `ghcr.io/astrateam-net/inbox-zero-unsubscribe-router` | `122474b7d3197822e951d56f43d1b5f14141c335` |
| [inbox-zero-unsubscribe-runner](apps/inbox-zero-unsubscribe-runner/) | `ghcr.io/astrateam-net/inbox-zero-unsubscribe-runner` | `122474b7d3197822e951d56f43d1b5f14141c335` |
| [infisical-cert-agent](apps/infisical-cert-agent/) | `ghcr.io/astrateam-net/infisical-cert-agent` | `0.45.19` |
| [k8s-sidecar](apps/k8s-sidecar/) | `ghcr.io/astrateam-net/k8s-sidecar` | `2.14.3` |
| [middleware-manager](apps/middleware-manager/) | `ghcr.io/astrateam-net/middleware-manager` | `v5.2.0` |
| [n8n-mcp](apps/n8n-mcp/) | `ghcr.io/astrateam-net/n8n-mcp` | `2.104.2` |
| [netbox](apps/netbox/) | `ghcr.io/astrateam-net/netbox` | `4.7.6` |
| [newt-swarm](apps/newt-swarm/) | `ghcr.io/astrateam-net/newt-swarm` | `1.22.0` |
| [obsync](apps/obsync/) | `ghcr.io/astrateam-net/obsync` | `3.5.3` |
| [octodns](apps/octodns/) | `ghcr.io/astrateam-net/octodns` | `1.22.0` |
| [openbot-coturn](apps/openbot-coturn/) | `ghcr.io/astrateam-net/openbot-coturn` | `0.89.0` |
| [openbot-signal](apps/openbot-signal/) | `ghcr.io/astrateam-net/openbot-signal` | `0.89.0` |
| [orb-agent](apps/orb-agent/) | `ghcr.io/astrateam-net/orb-agent` | `2.17.0` |
| [pangolin](apps/pangolin/) | `ghcr.io/astrateam-net/pangolin` | `1.28.3` |
| [postgres-pgbackrest](apps/postgres-pgbackrest/) | `ghcr.io/astrateam-net/postgres-pgbackrest` | `17.8.0` |
| [postiz](apps/postiz/) | `ghcr.io/astrateam-net/postiz` | `v2.26.1` |
| [sourcemeta-one-apicurio](apps/sourcemeta-one-apicurio/) | `ghcr.io/astrateam-net/sourcemeta-one-apicurio` | `8.0.0` |
| [vlmcsd](apps/vlmcsd/) | `ghcr.io/astrateam-net/vlmcsd` | `svn1113` |
| [xtrabackup](apps/xtrabackup/) | `ghcr.io/astrateam-net/xtrabackup` | `9.7.2-3.1` |

---

## Using Images

### Tags

Each image is published with the following tags:

| Tag | Example | Mutable |
|-----|---------|---------|
| Full version | `2.332.0` | No |
| Minor version | `2.332` | Yes |
| Major version | `2` | Yes |
| Rolling | `rolling` | Yes |

Pin to a `sha256` digest for true immutability:

```sh
docker pull ghcr.io/astrateam-net/actions-runner:2.332.0@sha256:<digest>
```

### Verify Attestation

Images are signed with GitHub's [attest-build-provenance](https://github.com/actions/attest-build-provenance). Verify with:

```sh
gh attestation verify --repo astrateam-net/containers \
  oci://ghcr.io/astrateam-net/<app>:<tag>
```

---

## Adding an App

1. Create `apps/<name>/` with these files:

   ```
   apps/<name>/
   ├── Dockerfile
   ├── docker-bake.hcl
   └── tests.yaml
   ```

2. **`docker-bake.hcl`** — follow the standard pattern:

   ```hcl
   target "docker-metadata-action" {}

   variable "VERSION" {
     // renovate: datasource=docker depName=<upstream-image>
     default = "1.2.3"
   }

   variable "SOURCE" {
     default = "https://github.com/upstream/repo"
   }

   group "default" {
     targets = ["image-local"]
   }

   target "image" {
     inherits = ["docker-metadata-action"]
     args = { VERSION = "${VERSION}" }
     labels = { "org.opencontainers.image.source" = "${SOURCE}" }
   }

   target "image-local" {
     inherits = ["image"]
     output = ["type=docker"]
   }

   target "image-all" {
     inherits = ["image"]
     platforms = ["linux/amd64", "linux/arm64"]
   }
   ```

3. **`tests.yaml`** — use [GOSS](https://github.com/goss-org/goss) format (default) or [Container Structure Test](https://github.com/GoogleContainerTools/container-structure-test) format (requires `schemaVersion` key). The Taskfile auto-detects which to use.

4. **Renovate** — the `// renovate: datasource=...` comment in `docker-bake.hcl` enables automatic version updates. See [Renovate docs](https://docs.renovatebot.com/modules/datasource/) for datasource options.

5. Push to `main` — the Release workflow triggers automatically on changes to `apps/**`.

---

## Local Development

```sh
# Install test tools (goss/dgoss)
task init

# Build and test locally
task local-build-<app-name>

# Trigger remote build via GitHub Actions (no release)
task remote-build-<app-name>

# Trigger remote build + publish release
task remote-build-<app-name> RELEASE=true
```

**Prerequisites:** `docker`, `gh`, `jq`, `yq`, `container-structure-test` (for CST apps)
