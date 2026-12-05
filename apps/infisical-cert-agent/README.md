# infisical-cert-agent

`ghcr.io/astrateam-net/infisical-cert-agent` — the [Infisical CLI](https://github.com/Infisical/cli)
`cert-manager agent`, built from source at the upstream tag plus [`patches/`](patches/).

## Patches

| Patch | What |
|---|---|
| `0001-agent-pkcs12-output` | `file-output.pkcs12`: the agent writes a PKCS#12 bundle (key, leaf, chain as in the PEM outputs) next to its PEM files. |
| `0002-agent-routeros-deploy` | `routeros`: the agent installs the certificate on a MikroTik router and points services at it. |

### `0001-agent-pkcs12-output`

| Key | Effect |
|---|---|
| `path` | Where the bundle is written, atomically. |
| `password-file` / `password-env` | File, or environment variable, holding the bundle password. Exactly one; the agent refuses to start if it is empty. |
| `permission` | File mode, default `0600`. |

The bundle is derived output: if it is missing or changed when the agent starts, it is rebuilt
from Infisical and the certificate is kept. A lost PEM file still means a new certificate.

### `0002-agent-routeros-deploy`

`routeros`: after every issuance or renewal, on start and on each `status-check-interval`, the
agent installs the certificate on a MikroTik router through its REST API — PEM in the request
body, no files on the router. Needs RouterOS 7.26 or later: earlier `/certificate/import` takes
only a file.

| Key | Effect |
|---|---|
| `url` | REST endpoint of the router (`www-ssl`, or `www` limited to the container's address). |
| `username`, `password-file` / `password-env` | RouterOS user with `read,write,sensitive,api,rest-api` (REST logs in through the API); the password comes from the file or the variable. |
| `server-name`, `insecure-skip-verify` | TLS name to verify, or no verification. |
| `certificate-name` | Prefix of the entries the agent owns: `<certificate-name>-<serial>`. |
| `services` | `/ip/service` entries pointed at the current certificate (`www-ssl`, `api-ssl`). |

Each step checks the router first and changes only what differs. The leaf is imported alone under
its own name with `trusted=no`, so a service set to it always gets the entry with the key; chain
certificates go in under `<certificate-name>-ca-<fingerprint>` and are never removed. The agent
removes only entries whose name is `<certificate-name>-` plus their own serial and that no service
uses. If the certificate is already on the router under another name, the agent stops and logs it.
A failed install is logged and retried; it never causes a new certificate.

## Volumes

| Path | Holds |
|---|---|
| `/var/lib/infisical-agent` | The agent's PEM files and resume state. Mount it persistently and give it to nothing else, or every start issues a new certificate. |
| `/certs` | What consumers read (`file-output.pkcs12.path`). Mount it where the consumer expects it. |

```yaml
file-output:
  certificate:
    path: /var/lib/infisical-agent/example.crt
  private-key:
    path: /var/lib/infisical-agent/example.key
  combine-certificate-chain: true
  pkcs12:
    path: /certs/example.p12
    password-file: /run/secrets/pkcs12-password
```

On RouterOS use `*-file` and mount the secrets read-only: RouterOS writes the value of every
container environment variable it adds or changes to the system log.

A Renovate bump of `VERSION` fails the build if the patch no longer applies or its tests fail.

```bash
mise run local-build infisical-cert-agent
```
