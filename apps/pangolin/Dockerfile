# syntax=docker/dockerfile:1
# check=skip=InvalidDefaultArgInFrom
ARG VERSION
FROM docker.io/fosrl/pangolin:ee-postgresql-${VERSION}

COPY patches /tmp/patches
RUN node /tmp/patches/wildcard-exit-nodes.mjs dist/server.mjs \
 && node --check dist/server.mjs \
 && rm -rf /tmp/patches
