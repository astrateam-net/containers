# syntax=docker/dockerfile:1

ARG VERSION

FROM --platform=$BUILDPLATFORM alpine/git:2.54.1 AS source
ARG VERSION
WORKDIR /src
RUN git init -q \
 && git remote add origin https://github.com/hhftechnology/middleware-manager.git \
 && git fetch -q --depth 1 origin "refs/tags/${VERSION}" \
 && git checkout -q FETCH_HEAD
COPY patches /patches
RUN git apply --verbose /patches/*.patch \
 && rm -rf .git


FROM --platform=$BUILDPLATFORM node:22-alpine AS ui-builder
WORKDIR /app
RUN corepack enable
COPY --from=source /src/ui/package.json /src/ui/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY --from=source /src/ui/ ./
RUN pnpm run build


FROM --platform=$BUILDPLATFORM golang:1.27-alpine AS go-builder
WORKDIR /app
COPY --from=source /src/go.mod /src/go.sum ./
RUN go mod download
COPY --from=source /src/ ./
RUN CGO_ENABLED=0 go test ./api ./app ./services -run 'Test(Tower|ParsePeer|Peer|ServerProviderToken|AdminTokenGuardsTheAPI)' -count=1
ARG VERSION
ARG TARGETOS
ARG TARGETARCH
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -trimpath \
    -ldflags "-s -w -X github.com/hhftechnology/middleware-manager/internal/buildinfo.Version=${VERSION#v}" \
    -o middleware-manager .


FROM alpine:3.23
RUN apk add --no-cache ca-certificates sqlite curl tzdata
WORKDIR /app
COPY --from=go-builder /app/middleware-manager /app/middleware-manager
COPY --from=ui-builder /app/dist /app/ui/dist
COPY --from=source /src/config/templates.yaml /src/config/templates_services.yaml /app/config/
COPY --from=source /src/database/migrations.sql /app/database/migrations.sql
COPY --from=source /src/database/migrations.sql /app/migrations.sql
RUN mkdir -p /data /conf
ENV PANGOLIN_API_URL=http://pangolin:3001/api/v1 \
    TRAEFIK_CONF_DIR=/conf \
    DB_PATH=/data/middleware.db \
    PORT=3456 \
    LISTEN_ADDR=0.0.0.0
EXPOSE 3456
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:3456/health || exit 1
CMD ["/app/middleware-manager"]
