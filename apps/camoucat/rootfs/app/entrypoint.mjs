import { launchServer } from "camoucat";

const envBool = (name, fallback) => {
  const raw = process.env[name];
  if (raw === undefined || raw === "") return fallback;
  return ["1", "true", "yes", "on"].includes(raw.trim().toLowerCase());
};

const host = process.env.CAMOUCAT_HOST || "0.0.0.0";
const port = Number.parseInt(process.env.CAMOUCAT_PORT || "3000", 10);
const wsPath = (process.env.CAMOUCAT_WS_PATH || "camoucat").replace(/^\/+/, "");
const headless = envBool("CAMOUCAT_HEADLESS", true);
const excludeUbo = envBool("CAMOUCAT_EXCLUDE_UBO", true);
const blockImages = envBool("CAMOUCAT_BLOCK_IMAGES", false);
const blockWebrtc = envBool("CAMOUCAT_BLOCK_WEBRTC", false);
const blockWebgl = envBool("CAMOUCAT_BLOCK_WEBGL", false);
const geoip = envBool("CAMOUCAT_GEOIP", false);
const canvasNoise =
  process.env.CAMOUCAT_CANVAS_NOISE !== undefined &&
  process.env.CAMOUCAT_CANVAS_NOISE !== ""
    ? envBool("CAMOUCAT_CANVAS_NOISE", false)
    : undefined;

const options = {
  host,
  port,
  ws_path: wsPath,
  headless,
  block_images: blockImages,
  block_webrtc: blockWebrtc,
  block_webgl: blockWebgl,
};

if (excludeUbo) {
  options.exclude_addons = ["UBO"];
}
if (canvasNoise !== undefined) {
  options.canvas_noise = canvasNoise;
}
if (process.env.CAMOUCAT_PROXY_SERVER) {
  options.proxy = {
    server: process.env.CAMOUCAT_PROXY_SERVER,
    ...(process.env.CAMOUCAT_PROXY_USERNAME
      ? { username: process.env.CAMOUCAT_PROXY_USERNAME }
      : {}),
    ...(process.env.CAMOUCAT_PROXY_PASSWORD
      ? { password: process.env.CAMOUCAT_PROXY_PASSWORD }
      : {}),
  };
  if (geoip) {
    options.geoip = true;
  }
}

const started = performance.now();
console.log(`Launching Camoucat server on ${host}:${port}/${wsPath}...`);
const server = await launchServer(options);
console.log(
  `Camoucat server ready in ${(performance.now() - started).toFixed(0)}ms: ${server.wsEndpoint()}`,
);

let closing = false;
const shutdown = async (signal) => {
  if (closing) return;
  closing = true;
  console.log(`Received ${signal}, shutting down Camoucat server...`);
  try {
    await server.close();
  } finally {
    process.exit(0);
  }
};

process.once("SIGINT", () => void shutdown("SIGINT"));
process.once("SIGTERM", () => void shutdown("SIGTERM"));
