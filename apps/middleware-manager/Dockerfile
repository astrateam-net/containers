# syntax=docker/dockerfile:1
# check=skip=InvalidDefaultArgInFrom

# Middleware Manager built from source: upstream Dockerfile at ${VERSION}, with every context COPY
# taken from the `source` stage, which applies patches/.
ARG VERSION

FROM alpine/git:2.54.1 AS source
ARG VERSION
WORKDIR /src
RUN git init -q \
 && git remote add origin https://github.com/hhftechnology/middleware-manager.git \
 && git fetch -q --depth 1 origin "refs/tags/${VERSION}" \
 && git checkout -q FETCH_HEAD
COPY patches /patches
RUN git apply --verbose /patches/*.patch \
 && rm -rf .git


FROM node:18-alpine AS ui-builder
WORKDIR /app
COPY --from=source /src/ui/package.json /src/ui/package-lock.json* ./
RUN npm install
COPY --from=source /src/ui/ ./
RUN npm run build


FROM golang:1.24-bookworm AS go-builder
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=source /src/go.mod /src/go.sum ./
RUN go mod download
COPY --from=source /src/ ./
RUN go mod tidy \
 && CGO_ENABLED=1 GOOS=linux go build -ldflags="-s -w -extldflags '-static'" -o middleware-manager .


FROM alpine:3.18
RUN apk add --no-cache ca-certificates sqlite curl tzdata
WORKDIR /app
COPY --from=go-builder /app/middleware-manager /app/middleware-manager
COPY --from=ui-builder /app/dist /app/ui/dist
COPY --from=go-builder /app/config/templates.yaml /app/config/templates.yaml
COPY --from=go-builder /app/config/templates_services.yaml /app/config/templates_services.yaml
COPY --from=go-builder /app/database/migrations.sql /app/database/migrations.sql
COPY --from=go-builder /app/database/migrations.sql /app/migrations.sql
RUN mkdir -p /data /conf
ENV PANGOLIN_API_URL=http://pangolin:3001/api/v1 \
    TRAEFIK_CONF_DIR=/conf \
    DB_PATH=/data/middleware.db \
    PORT=3456
EXPOSE 3456
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:3456/health || exit 1
CMD ["/app/middleware-manager"]
