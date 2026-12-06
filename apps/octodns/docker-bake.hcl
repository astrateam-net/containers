target "docker-metadata-action" {}

variable "VERSION" {
  // renovate: datasource=pypi depName=octodns
  default = "1.22.0"
}

variable "OCTODNS_BIND_VERSION" {
  // renovate: datasource=pypi depName=octodns-bind
  default = "1.1.0"
}

variable "DNSPYTHON_VERSION" {
  // renovate: datasource=pypi depName=dnspython
  default = "2.9.2"
}

variable "GSSAPI_VERSION" {
  // renovate: datasource=pypi depName=gssapi
  default = "1.12.0"
}

variable "SOURCE" {
  default = "https://github.com/octodns/octodns"
}

group "default" {
  targets = ["image-local"]
}

target "image" {
  inherits = ["docker-metadata-action"]
  args = {
    OCTODNS_VERSION      = "${VERSION}"
    OCTODNS_BIND_VERSION = "${OCTODNS_BIND_VERSION}"
    DNSPYTHON_VERSION    = "${DNSPYTHON_VERSION}"
    GSSAPI_VERSION       = "${GSSAPI_VERSION}"
  }
  labels = {
    "org.opencontainers.image.source" = "${SOURCE}"
  }
}

target "image-local" {
  inherits = ["image"]
  output   = ["type=docker"]
}

target "image-all" {
  inherits  = ["image"]
  platforms = ["linux/amd64", "linux/arm64"]
}
