import { readFileSync, writeFileSync } from "node:fs";

const file = process.argv[2];
const src = readFileSync(file, "utf8");

const signature = "async function resolveExitNodes(hostname, publicKey) {";
const count = src.split(signature).length - 1;
if (count !== 1) throw new Error(`expected 1 "${signature}", found ${count}`);

const start = src.indexOf(signature);
const body = src.slice(start, src.indexOf("\n}\n", start));
const db = body.match(/await (\w+)\.select\(/)?.[1];
const resources = body.match(/\.from\((\w+)\)/)?.[1];
if (!db || !resources || !body.includes(`${resources}.fullDomain, hostname`)) {
  throw new Error("resolveExitNodes no longer matches the exact-fullDomain query this patch wraps");
}

const wrapper = `async function resolveExitNodes(hostname, publicKey) {
  const { inArray } = await import("drizzle-orm");
  const labels = hostname.split(".");
  const candidates = [hostname];
  for (let i = 1; i < labels.length - 1; i++) {
    candidates.push("*." + labels.slice(i).join("."));
  }
  const rows = await ${db}
    .select({ fullDomain: ${resources}.fullDomain })
    .from(${resources})
    .where(inArray(${resources}.fullDomain, candidates));
  const domain = candidates.find((c) => rows.some((r) => r.fullDomain === c));
  return domain ? resolveExitNodesExact(domain, publicKey) : [];
}
`;

writeFileSync(
  file,
  src.replace(signature, wrapper + "async function resolveExitNodesExact(hostname, publicKey) {")
);
