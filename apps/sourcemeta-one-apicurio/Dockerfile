ARG VERSION=8.0.0
ARG SCALAR_VERSION=1.89.0
FROM ghcr.io/sourcemeta/one:${VERSION}

ARG SCALAR_VERSION

RUN apt-get update \
  && apt-get install -y --no-install-recommends python3 ca-certificates \
  && rm -rf /var/lib/apt/lists/* \
  && mkdir -p /usr/local/share/scalar \
  && python3 -c "import urllib.request; urllib.request.urlretrieve('https://cdn.jsdelivr.net/npm/@scalar/api-reference@${SCALAR_VERSION}/dist/browser/standalone.js', '/usr/local/share/scalar/standalone.js')" \
  && test -s /usr/local/share/scalar/standalone.js

COPY src/apicurio_one_sync.py /usr/local/bin/apicurio-one-sync
RUN chmod 0755 /usr/local/bin/apicurio-one-sync \
  && mkdir -p /tmp/sourcemeta-sync \
  && chown -R 1001:0 /tmp/sourcemeta-sync \
  && chmod -R g=u /tmp/sourcemeta-sync

ENV SOURCEMETA_ONE_PORT=8000 \
    ADMIN_PORT=8081 \
    WORK_DIR=/tmp/sourcemeta-sync \
    SCALAR_BUNDLE_PATH=/usr/local/share/scalar/standalone.js \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 8000 8081

USER 1001

HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/readyz', timeout=2)"

ENTRYPOINT ["/usr/local/bin/apicurio-one-sync"]
