# syntax=docker/dockerfile:1

# orb-agent overlay: netboxlabs/orb-agent + LLDP-neighbour -> NetBox Cable
# discovery in device-discovery (RouterOS `/ip neighbor`). Everything else is
# inherited untouched. apply_cables.py fails the build on anchor drift.

ARG VERSION=2.17.0
ARG BASE_IMAGE=docker.io/netboxlabs/orb-agent

FROM ${BASE_IMAGE}:${VERSION}

ARG VERSION
COPY overlay/device_discovery/cable.py /tmp/cable/device_discovery/cable.py
COPY overlay/custom_napalm/_neighbors.py /tmp/cable/custom_napalm/_neighbors.py
COPY patch/apply_cables.py /tmp/cable/apply_cables.py
RUN set -eux; \
    dd="$(python3 -c 'import device_discovery, os; print(os.path.dirname(device_discovery.__file__))')"; \
    cn="$(python3 -c 'import custom_napalm, os; print(os.path.dirname(custom_napalm.__file__))')"; \
    cp /tmp/cable/device_discovery/cable.py "$dd/cable.py"; \
    cp /tmp/cable/custom_napalm/_neighbors.py "$cn/_neighbors.py"; \
    python3 /tmp/cable/apply_cables.py "$dd" "$cn"; \
    python3 -c "import custom_napalm.mikrotik_routeros, device_discovery.cable, device_discovery.translate, device_discovery.policy.runner, device_discovery.policy.models"; \
    rm -rf /tmp/cable "$dd/__pycache__" "$dd/policy/__pycache__" "$cn/__pycache__"

LABEL org.opencontainers.image.title="orb-agent" \
      org.opencontainers.image.description="netboxlabs/orb-agent with LLDP-neighbour NetBox Cable discovery (device-discovery)" \
      org.opencontainers.image.vendor="astrateam-net" \
      org.opencontainers.image.version="${VERSION}"
