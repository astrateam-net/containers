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

for (const column of ["wildcard", "matchBaseDomain"]) {
  if (!src.includes(`${column}: boolean("${column}")`)) {
    throw new Error(`resources.${column} column not found in the bundle`);
  }
}

const wrapper = `async function resolveExitNodes(hostname, publicKey) {
  const { inArray } = await import("drizzle-orm");
  const parent = "*." + hostname.split(".").slice(1).join(".");
  const base = "*." + hostname;
  const rows = await ${db}
    .select({
      fullDomain: ${resources}.fullDomain,
      wildcard: ${resources}.wildcard,
      matchBaseDomain: ${resources}.matchBaseDomain
    })
    .from(${resources})
    .where(inArray(${resources}.fullDomain, [hostname, base, parent]));
  const match =
    rows.find((r) => r.fullDomain === hostname) ??
    rows.find((r) => r.fullDomain === base && r.wildcard && r.matchBaseDomain) ??
    rows.find((r) => r.fullDomain === parent && r.wildcard);
  return match ? resolveExitNodesExact(match.fullDomain, publicKey) : [];
}
`;

writeFileSync(
  file,
  src.replace(signature, wrapper + "async function resolveExitNodesExact(hostname, publicKey) {")
);
