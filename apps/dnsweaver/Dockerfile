# syntax=docker/dockerfile:1
# check=skip=InvalidDefaultArgInFrom

ARG VERSION

FROM docker.io/alpine/git:2.54.1 AS source
ARG VERSION
WORKDIR /src
RUN git init -q \
 && git remote add origin https://github.com/maxfield-allison/dnsweaver.git \
 && git fetch -q --depth 1 origin "refs/tags/v${VERSION}" \
 && git checkout -q FETCH_HEAD
COPY patches /patches
RUN git apply --verbose /patches/*.patch \
 && rm -rf .git


FROM --platform=$BUILDPLATFORM docker.io/library/golang:1.26.11-alpine AS build
ARG VERSION
ARG TARGETOS
ARG TARGETARCH
WORKDIR /src
COPY --from=source /src/go.mod /src/go.sum ./
RUN go mod download
COPY --from=source /src/ ./
RUN CGO_ENABLED=0 go test ./pkg/dnsupdate/ ./providers/rfc2136/ -count=1 \
 && CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -buildvcs=false -trimpath \
      -ldflags "-s -w -X main.Version=${VERSION}" \
      -o /out/dnsweaver ./cmd/dnsweaver


FROM docker.io/library/alpine:3.23.8
RUN apk add --no-cache ca-certificates tzdata su-exec \
 && addgroup -g 1000 dnsweaver \
 && adduser -u 1000 -G dnsweaver -s /bin/sh -D dnsweaver
COPY --from=build /out/dnsweaver /usr/local/bin/dnsweaver
COPY --from=source --chmod=0755 /src/docker/entrypoint.sh /usr/local/bin/entrypoint.sh
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["/usr/local/bin/dnsweaver", "--healthcheck"]
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
