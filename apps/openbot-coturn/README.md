# openbot-coturn

`ghcr.io/astrateam-net/openbot-coturn` packages [OpenBot’s entrypoint and TURN configuration](https://github.com/nightly-labs/openbot/tree/v0.89.0/remote/coturn). VERSION tracks OpenBot. When updating it, compare the coturn base with upstream `remote/coturn/Dockerfile`.

Run `mise run local-build openbot-coturn` from the repository root.

Supply TURN_PUBLIC_IP, TURN_REALM and TURN_SHARED_SECRET at runtime. The secret must match Signal. The upstream configuration uses 3478/UDP+TCP and UDP relay ports 16384–65535 (TURN_MIN_PORT and TURN_MAX_PORT). Mount the certificate and key and set TURN_TLS_CERT_PATH and TURN_TLS_KEY_PATH to enable TLS on 5349. Keep the advertised ports in Signal consistent with the listeners.
