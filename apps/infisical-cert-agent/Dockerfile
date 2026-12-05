# syntax=docker/dockerfile:1
# check=skip=InvalidDefaultArgInFrom

ARG VERSION

FROM docker.io/alpine/git:2.54.1 AS source
ARG VERSION
WORKDIR /src
RUN git init -q \
 && git remote add origin https://github.com/Infisical/cli.git \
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
RUN CGO_ENABLED=0 go test ./packages/cmd/ -run 'PKCS12|RouterOS|ResumeCertificateFromDisk|WriteCertificateFiles' -count=1 \
 && CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -trimpath -tags osusergo,netgo \
      -ldflags "-s -w -X github.com/Infisical/infisical-merge/packages/util.CLI_VERSION=${VERSION}" \
      -o /out/infisical .


FROM docker.io/library/alpine:3.23.8
RUN apk add --no-cache tini \
 && mkdir -m 0700 /var/lib/infisical-agent \
 && mkdir /certs
COPY --from=build /out/infisical /bin/infisical
VOLUME ["/var/lib/infisical-agent", "/certs"]
ENTRYPOINT ["/sbin/tini", "--", "/bin/infisical"]
CMD ["cert-manager", "agent"]
