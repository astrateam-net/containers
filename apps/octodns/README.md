# octodns

`ghcr.io/astrateam-net/octodns` — [octoDNS](https://github.com/octodns/octodns) with
[octodns-bind](https://github.com/octodns/octodns-bind) from PyPI, plus two classes of ours in
[`astra_octodns`](astra_octodns/__init__.py). Upstream is not patched: octoDNS loads providers by
class path, so ours subclass octodns-bind's.

| Class | What |
|---|---|
| `astra_octodns.TlsAxfrSource` | `AxfrSource` over XFR-over-TLS (RFC 9103) on `853`, TSIG-signed — how Technitium serves a zone to its replicas. |
| `astra_octodns.AdProvider` | `Rfc2136Provider` that signs UPDATEs with GSS-TSIG (RFC 3645), as an Active Directory zone set to "Secure only" demands. |

## `TlsAxfrSource`

`AxfrSource` settings, plus:

| Key | Effect |
|---|---|
| `port` | Default `853`. |
| `tls_server_name` | Name the certificate is verified against. Required when `host` is an address — the `name (IP)` addressing Technitium uses for its own peers. |
| `tls_ca_file` | CA bundle instead of the system roots. |
| `tls_verify` | `false` turns verification off. |

## `AdProvider`

`Rfc2136Provider` settings without `key_*`. What AD needs from it:

- `host` is the DC's FQDN, never an address: Kerberos asks for `DNS/<host>`.
- Credentials are the process's own: `KRB5_PRINCIPAL` + `KRB5_PASSWORD_FILE` (the entrypoint runs
  `kinit` before each sync), or a client keytab in `KRB5_CLIENT_KTNAME`. Mount a `krb5.conf` with
  the realm at `/etc/krb5.conf`; `rdns = false` keeps the SPN on the name you wrote.
- The zone must be **Secure only**. Under "Nonsecure and secure" AD takes the unsigned path and
  echoes our MIC back instead of signing its reply; the update lands owned by `SYSTEM`, and here
  it fails verification.
- AD signs no zone transfer: the read is unsigned and authorised by the zone's
  `SecureSecondaries` list, so this host's address must be on it.
- AD refuses wildcards over UPDATE (`REFUSED`), and one refused record fails its whole batch —
  filter them out at the source.
- A deleted name stays in AD as a tombstoned node until `DsTombstoneInterval` (7 days by default).
  It resolves `NXDOMAIN` at once; only DNS Manager still shows it.

## Running

The entrypoint `octodns-loop` runs `octodns-sync` with the given arguments every
`OCTODNS_INTERVAL` seconds (default `60`; `0` runs once and exits with its status). The default
command is `--config-file=/config/octodns.yaml --doit`.

Technitium to AD, owning only what it writes:

```yaml
providers:
  technitium:
    class: astra_octodns.TlsAxfrSource
    host: 10.3.0.10
    tls_server_name: dns-msk.astrateam.net
    key_name: env/TSIG_KEY_NAME
    key_secret: env/TSIG_SECRET
    key_algorithm: hmac-sha256
  ad:
    class: astra_octodns.AdProvider
    host: ivn-dc01.astrateam.net

processors:
  # Writers' own TXT markers and AD-only types stay out; include_target: false
  # leaves AD's records visible, so ownership can tell them from ours.
  records:
    class: octodns.processor.filter.TypeAllowlistFilter
    allowlist: [A, AAAA, CNAME]
    include_target: false
  no-wildcards:
    class: octodns.processor.filter.NameRejectlistFilter
    rejectlist: ['/^\*/']
    include_target: false
  owner:
    class: octodns.processor.ownership.OwnershipProcessor
    txt_value: octodns-technitium

zones:
  astrateam.net.:
    sources: [technitium]
    processors: [records, no-wildcards, owner]
    targets: [ad]
```

The `OwnershipProcessor` writes an `_owner.<type>.<name>` TXT beside each record it creates and
never touches a record without one, so AD's own records (`_msdcs`, DCs, client registrations)
are left alone. A name that already exists in AD unmarked is updated and marked on the first run.

## Build

`docker-bake.hcl` pins octoDNS, octodns-bind, dnspython and gssapi; Renovate bumps each. The build
runs [`tests/`](tests/) against the pinned versions — a TLS transfer against an in-process DoT
server and the GSS-TSIG exchange against a fake context — and ships without the test tooling.
