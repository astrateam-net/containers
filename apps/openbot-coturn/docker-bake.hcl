target "docker-metadata-action" {}

variable "VERSION" {
  // renovate: datasource=github-releases depName=nightly-labs/openbot extractVersion=^v(?<version>.+)$
  default = "0.89.0"
}

variable "SOURCE" {
  default = "https://github.com/nightly-labs/openbot"
}

group "default" {
  targets = ["image-local"]
}

target "image" {
  inherits = ["docker-metadata-action"]
  contexts = {
    openbot = "${SOURCE}.git#v${VERSION}"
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
