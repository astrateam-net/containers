# syntax=docker/dockerfile:1
# check=skip=InvalidDefaultArgInFrom

ARG VERSION
FROM docker.io/infisical/cli:${VERSION}

RUN apk add --no-cache openssl

COPY --chmod=0755 pem-to-pkcs12 /usr/local/bin/pem-to-pkcs12

ENTRYPOINT ["/sbin/tini", "--", "/bin/infisical"]
CMD ["cert-manager", "agent"]
