# openbot-signal

`ghcr.io/astrateam-net/openbot-signal` packages the [OpenBot Signal service](https://github.com/nightly-labs/openbot/tree/v0.89.0/remote/api). Bake supplies the upstream Git tag as the named context `openbot`. When updating VERSION, compare the Dockerfile with upstream `remote/api/Dockerfile`.

Run `mise run local-build openbot-signal` from the repository root.

Configure the control plane URL, ticket verification keys, session and webhook secrets at runtime. Set TURN_HOST to the local relay and TURN_EXTRA_HOSTS to comma-separated alternatives. All advertised relays must accept the same TURN_SHARED_SECRET. Signal defaults to TLS on 8443. Behind a TLS terminator set REMOTE_TLS_DISABLED=true for HTTP/WebSocket on 8081. Readiness is available inside the container on 127.0.0.1:8080/health/ready.
