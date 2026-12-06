# syntax=docker/dockerfile:1

FROM docker.io/library/python:3.14-slim AS build
ARG OCTODNS_VERSION
ARG OCTODNS_BIND_VERSION
ARG DNSPYTHON_VERSION
ARG GSSAPI_VERSION
RUN apt-get update && apt-get install -y --no-install-recommends gcc libkrb5-dev \
 && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/octodns \
 && /opt/octodns/bin/pip install --no-cache-dir \
      octodns==${OCTODNS_VERSION} \
      octodns-bind==${OCTODNS_BIND_VERSION} \
      dnspython==${DNSPYTHON_VERSION} \
      gssapi==${GSSAPI_VERSION}
COPY astra_octodns /opt/octodns/lib/astra_octodns
COPY tests /tmp/tests
RUN /opt/octodns/bin/pip install --no-cache-dir pytest trustme \
 && cd /tmp && PYTHONPATH=/opt/octodns/lib /opt/octodns/bin/python -m pytest -q -p no:cacheprovider tests \
 && /opt/octodns/bin/pip uninstall -y -q pytest trustme \
 && rm -rf /tmp/tests


FROM docker.io/library/python:3.14-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      krb5-user libgssapi-krb5-2 tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 1000 --home-dir /config octodns
COPY --from=build /opt/octodns /opt/octodns
COPY --chmod=0755 octodns-loop /usr/local/bin/octodns-loop
ENV PATH=/opt/octodns/bin:$PATH \
    PYTHONPATH=/opt/octodns/lib \
    KRB5CCNAME=FILE:/tmp/krb5cc_octodns
USER octodns
WORKDIR /config
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/octodns-loop"]
CMD ["--config-file=/config/octodns.yaml", "--doit"]
