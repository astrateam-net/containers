target "docker-metadata-action" {}

variable "VERSION" {
  // renovate: datasource=docker depName=ghcr.io/sourcemeta/one
  default = "8.0.0"
}

variable "SCALAR_VERSION" {
  // renovate: datasource=npm depName=@scalar/api-reference
  default = "1.89.0"
}

variable "SOURCE" {
  default = "https://github.com/sourcemeta/one"
}

group "default" {
  targets = ["image-local"]
}

target "image" {
  inherits = ["docker-metadata-action"]
  args = {
    VERSION        = "${VERSION}"
    SCALAR_VERSION = "${SCALAR_VERSION}"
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
