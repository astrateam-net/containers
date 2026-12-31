# syntax=docker/dockerfile:1
# check=skip=InvalidDefaultArgInFrom

ARG NODE_VERSION=22.24.0-bookworm-slim

FROM node:${NODE_VERSION}

# Runtime shared libraries required by Firefox / Camoucat on Linux (amd64 & arm64)
# plus tini for clean PID 1 signal forwarding and zombie reaping.
# Kept above VERSION/PLAYWRIGHT_VERSION ARGs and ENV defaults so GHCR BuildKit
# registry cache (`type=registry,mode=max`) reuses this layer across app bumps.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      ca-certificates \
      fonts-liberation \
      fonts-noto-color-emoji \
      libasound2 \
      libatk-bridge2.0-0 \
      libatk1.0-0 \
      libcairo-gobject2 \
      libcairo2 \
      libcups2 \
      libdbus-1-3 \
      libdbus-glib-1-2 \
      libdrm2 \
      libegl1 \
      libfontconfig1 \
      libfreetype6 \
      libgbm1 \
      libgdk-pixbuf-2.0-0 \
      libgl1 \
      libglib2.0-0 \
      libgtk-3-0 \
      libnspr4 \
      libnss3 \
      libpango-1.0-0 \
      libpci3 \
      libx11-6 \
      libx11-xcb1 \
      libxcb-shm0 \
      libxcb1 \
      libxcomposite1 \
      libxcursor1 \
      libxdamage1 \
      libxext6 \
      libxfixes3 \
      libxi6 \
      libxkbcommon0 \
      libxrandr2 \
      libxrender1 \
      libxt6 \
      tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN chown node:node /app

USER node

# Separate playwright-core layer so Renovate bumps of camoucat reuse it.
ARG PLAYWRIGHT_VERSION
RUN npm init -y >/dev/null && \
    npm install --omit=dev --no-audit --no-fund "playwright-core@${PLAYWRIGHT_VERSION}" && \
    npm cache clean --force

# Camoucat package + pre-fetched browser binary and GeoIP database.
# Kept above runtime ENV defaults and entrypoint COPY so config/entrypoint edits
# get a 100% cache hit on this heavy (~3.4 GB) layer.
ARG VERSION
RUN npm install --omit=dev --no-audit --no-fund "camoucat@${VERSION}" && \
    npm cache clean --force && \
    npx camoucat fetch

ENV NODE_ENV=production \
    CAMOUCAT_HOST=0.0.0.0 \
    CAMOUCAT_PORT=3000 \
    CAMOUCAT_WS_PATH=camoucat \
    CAMOUCAT_HEADLESS=true \
    CAMOUCAT_EXCLUDE_UBO=true \
    PATH="/app/node_modules/.bin:${PATH}"

COPY --chown=node:node rootfs/app/entrypoint.mjs /app/entrypoint.mjs

EXPOSE 3000

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["node", "/app/entrypoint.mjs"]
