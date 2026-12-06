# dnsweaver

`ghcr.io/astrateam-net/dnsweaver` — [dnsweaver](https://github.com/maxfield-allison/dnsweaver),
built from source at the upstream tag plus [`patches/`](patches/).

## Patches

| Patch | What |
|---|---|
| `0001-rfc2136-dns-over-tls` | `USE_TLS` on the `rfc2136` provider: UPDATE, queries and AXFR over DNS over TLS. |

### `0001-rfc2136-dns-over-tls`

With `DNSWEAVER_<NAME>_USE_TLS=true` the `rfc2136` provider carries every message over TLS
(RFC 7858; XFR-over-TLS per RFC 9103) and offers ALPN `dot`; TSIG still signs each message
inside the session. The port defaults to `853` unless `SERVER` names one.

Certificate settings are dnsweaver's unified per-instance `TLS_*` variables, the ones its HTTP
providers already read:

| Variable | Effect |
|---|---|
| `TLS_SERVER_NAME` | Name the certificate is verified against. Defaults to the host of `SERVER`; set it when `SERVER` is an address. |
| `TLS_CA_FILE` | CA bundle added to the system roots. |
| `TLS_MIN_VERSION` | `1.2` (default) or `1.3`. |
| `TLS_SKIP_VERIFY` | No verification; logged as a warning. |

`UseTCP`, which ownership TXT sets turn on, never downgrades a TLS client, and the UDP-truncation
retry applies only to UDP.

```bash
DNSWEAVER_TECH_MSK_TYPE=rfc2136
DNSWEAVER_TECH_MSK_SERVER=10.3.0.10
DNSWEAVER_TECH_MSK_ZONE=astrateam.net.
DNSWEAVER_TECH_MSK_USE_TLS=true
DNSWEAVER_TECH_MSK_TLS_SERVER_NAME=dns-msk.astrateam.net
DNSWEAVER_TECH_MSK_TSIG_KEY_NAME=dnsweaver.
DNSWEAVER_TECH_MSK_TSIG_SECRET_FILE=/run/secrets/tsig
```

The build runs the patched packages' tests, including UPDATE and AXFR against an in-process DoT
server, before compiling.
