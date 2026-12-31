target "docker-metadata-action" {}

variable "VERSION" {
  // renovate: datasource=npm depName=camoucat
  default = "0.5.13"
}

// Camoucat declares peerDependencies.playwright-core < 1.63; keep pinned to the
// latest compatible minor and bump manually when camoucat raises the ceiling.
variable "PLAYWRIGHT_VERSION" {
  default = "1.62.1"
}

variable "NODE_VERSION" {
  // renovate: datasource=docker depName=node versioning=node
  default = "22.24.0-bookworm-slim"
}

variable "SOURCE" {
  default = "https://github.com/daijro/camoucat"
}

group "default" {
  targets = ["image-local"]
}

target "image" {
  inherits = ["docker-metadata-action"]
  args = {
    VERSION            = "${VERSION}"
    PLAYWRIGHT_VERSION = "${PLAYWRIGHT_VERSION}"
    NODE_VERSION       = "${NODE_VERSION}"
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
  inherits = ["image"]
  platforms = [
    "linux/amd64",
    "linux/arm64"
  ]
}
