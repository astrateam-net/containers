# octodns

`ghcr.io/astrateam-net/octodns` — [octoDNS](https://github.com/octodns/octodns) with
[octodns-bind](https://github.com/octodns/octodns-bind) from PyPI, plus two classes of ours in
[`astra_octodns`](astra_octodns/__init__.py). Upstream is not patched: octoDNS loads providers by
class path, so ours subclass octodns-bind's.

| Class | What |
|---|---|
| `astra_octodns.TlsAxfrSource` | `AxfrSource` over XFR-over-TLS (RFC 9103) on `853`, TSIG-signed — how Technitium serves a zone to its replicas. |
| `astra_octodns.AdProvider` | `Rfc2136Provider` for Active Directory: GSS-TSIG (RFC 3645) as a "Secure only" zone demands, and it owns only the records it wrote, like `ddo-rfc2136`. |

## `TlsAxfrSource`

`AxfrSource` settings, plus:

| Key | Effect |
|---|---|
| `port` | Default `853`. |
| `tls_server_name` | Name the certificate is verified against. Required when `host` is an address — the `name (IP)` addressing Technitium uses for its own peers. |
| `tls_ca_file` | CA bundle instead of the system roots. |
| `tls_verify` | `false` turns verification off. |

## `AdProvider`

`Rfc2136Provider` settings without `key_*`, plus:

| Key | Effect |
|---|---|
| `hosts` | DC FQDNs, tried in order; the one that answered is tried first next time. Never addresses: Kerberos asks for `DNS/<host>`. |
| `owner` | Owner written into every marker, e.g. `octodns:technitium`. |

### Ownership

Every record it creates gets a TXT marker `ddo-<type>.<name>` = `owned-by=<owner>`, the
`ddo-rfc2136` format. Reading the zone, it sees only records that carry its own marker; AD's own
records (`_msdcs`, DCs, client registrations) and other writers' records do not exist for it, so
it can never update or delete them. A desired record whose name AD already holds without our
marker is skipped with a warning.

Each change is its own UPDATE, with prerequisites the DC checks itself:

| Change | Prerequisite | Then |
|---|---|---|
| create | record and marker absent | add record and marker |
| update | our marker present, with our value | replace the record |
| delete | our marker present, with our value | delete record and marker |

A refused change is logged and the rest still go out; the run then fails, and the next one
re-reads the zone. A marker left without its record is reused on the next create.

### What AD needs

- Credentials are the process's own: `KRB5_PRINCIPAL` + `KRB5_PASSWORD_FILE` (the entrypoint runs
  `kinit` before each sync), or a client keytab in `KRB5_CLIENT_KTNAME`. Mount a `krb5.conf` with
  the realm at `/etc/krb5.conf`; `rdns = false` keeps the SPN on the name you wrote.
- The zone must be **Secure only**. Under "Nonsecure and secure" AD takes the unsigned path and
  echoes our MIC back instead of signing its reply; here that fails verification.
- AD signs no zone transfer: the read is unsigned and authorised by the zone's
  `SecureSecondaries` list, so this host's address must be on it — and the list must not be
  `TransferAnyServer`.
- AD refuses wildcards over UPDATE (`REFUSED`); they are skipped with a warning.
- A deleted name stays in AD as a tombstoned node until `DsTombstoneInterval` (7 days by default).
  It resolves `NXDOMAIN` at once; only DNS Manager still shows it.

## Running

The entrypoint `octodns-loop` runs `octodns-sync` with the given arguments every
`OCTODNS_INTERVAL` seconds (default `60`; `0` runs once and exits with its status). The default
command is `--config-file=/config/octodns.yaml --doit`; without `--doit` it only logs the plan.

- `<VAR>_FILE` exports `<VAR>` from that file, so a Docker secret feeds an `env/<VAR>` reference
  in the config (`TSIG_SECRET_FILE=/run/secrets/…` → `key_secret: env/TSIG_SECRET`).
- Kerberos for `AdProvider`, refreshed before each run for `KRB5_PRINCIPAL`: a base64 keytab in
  `KRB5_KEYTAB_BASE64_FILE` (decoded to a private file once), or `KRB5_PASSWORD_FILE`. A plain
  keytab in `KRB5_CLIENT_KTNAME` needs neither.

Technitium to AD:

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
    hosts: [ivn-dc01.astrateam.net, ivn-dc02.astrateam.net]
    owner: octodns:technitium

processors:
  # Writers' TXT markers in Technitium are not records to copy.
  records:
    class: octodns.processor.filter.TypeAllowlistFilter
    allowlist: [A, AAAA, CNAME]

zones:
  astrateam.net.:
    sources: [technitium]
    processors: [records]
    targets: [ad]
```

## Build

`docker-bake.hcl` pins octoDNS, octodns-bind, dnspython and gssapi; Renovate bumps each. The build
runs [`tests/`](tests/) against the pinned versions — a TLS transfer against an in-process DoT
server; for `AdProvider` what it sees, the prerequisites on each change, DC failover and the
GSS-TSIG exchange against a fake DC — and ships without the test tooling.
