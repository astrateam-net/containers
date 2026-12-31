# Camoucat

Upstream [Camoucat](https://github.com/daijro/camoucat) (formerly Camoufox) anti-detect Firefox browser packaged as a Playwright WebSocket server and CLI/MCP image.

## Usage

### Playwright WebSocket server (default)

```bash
docker run -d --name camoucat \
  --shm-size=2g \
  -p 127.0.0.1:3000:3000 \
  ghcr.io/astrateam-net/camoucat:rolling
```

Connect from any Playwright client:

```js
import { firefox } from "playwright-core";

const browser = await firefox.connect("ws://127.0.0.1:3000/camoucat");
const page = await browser.newPage();
await page.goto("https://example.com");
console.log(await page.title());
await browser.close();
```

### MCP server

```bash
docker run -i --rm --shm-size=2g \
  ghcr.io/astrateam-net/camoucat:rolling \
  camoucat mcp
```

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `CAMOUCAT_HOST` | `0.0.0.0` | Listen address for the Playwright WebSocket server |
| `CAMOUCAT_PORT` | `3000` | Listen port for the Playwright WebSocket server |
| `CAMOUCAT_WS_PATH` | `camoucat` | WebSocket path segment (`ws://<host>:<port>/<ws_path>`) |
| `CAMOUCAT_HEADLESS` | `true` | Run Firefox in headless mode |
| `CAMOUCAT_EXCLUDE_UBO` | `true` | Exclude bundled uBlock Origin addon (saves ~220 MB RAM) |
| `CAMOUCAT_BLOCK_IMAGES` | `false` | Block image requests |
| `CAMOUCAT_BLOCK_WEBRTC` | `false` | Disable WebRTC |
| `CAMOUCAT_BLOCK_WEBGL` | `false` | Disable WebGL |
| `CAMOUCAT_CANVAS_NOISE` | unset | Override canvas readback noise (`true` / `false`) |
| `CAMOUCAT_PROXY_SERVER` | unset | Optional default launch proxy (`http://...` or `socks5://...`) |
| `CAMOUCAT_PROXY_USERNAME` | unset | Optional proxy username |
| `CAMOUCAT_PROXY_PASSWORD` | unset | Optional proxy password |
| `CAMOUCAT_GEOIP` | `false` | Match timezone/locale/geolocation/WebRTC to proxy exit IP |
