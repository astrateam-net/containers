target "docker-metadata-action" {}

# Primary version = Gerbil. Drives the image tag (semver X.Y.Z / rolling).
variable "VERSION" {
  // renovate: datasource=docker depName=ghcr.io/fosrl/gerbil
  default = "1.6.0"
}

# Traefik binary lifted into the image. Tracks the line Pangolin's reference
# stack pins in its own compose.
variable "TRAEFIK_VERSION" {
  // renovate: datasource=docker depName=traefik
  default = "v3.7.21"
}

# Go toolchain for the patched Gerbil build; matches the `go` line of Gerbil's go.mod.
variable "GO_VERSION" {
  // renovate: datasource=docker depName=golang
  default = "1.26.9"
}

variable "S6_OVERLAY_VERSION" {
  // renovate: datasource=github-releases depName=just-containers/s6-overlay versioning=loose extractVersion=^v(?<version>.+)$
  default = "3.2.3.2"
}

variable "BADGER_VERSION" {
  // renovate: datasource=github-tags depName=fosrl/badger
  default = "v1.8.0"
}

variable "CROWDSEC_PLUGIN_VERSION" {
  // renovate: datasource=github-tags depName=maxlerebourg/crowdsec-bouncer-traefik-plugin
  default = "v1.8.3"
}

variable "SOURCE" {
  default = "https://github.com/fosrl/gerbil"
}

group "default" {
  targets = ["image-local"]
}

target "image" {
  inherits = ["docker-metadata-action"]
  args = {
    VERSION                 = "${VERSION}"
    TRAEFIK_VERSION         = "${TRAEFIK_VERSION}"
    GO_VERSION              = "${GO_VERSION}"
    S6_OVERLAY_VERSION      = "${S6_OVERLAY_VERSION}"
    BADGER_VERSION          = "${BADGER_VERSION}"
    CROWDSEC_PLUGIN_VERSION = "${CROWDSEC_PLUGIN_VERSION}"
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
