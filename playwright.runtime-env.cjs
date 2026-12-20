const fs = require("node:fs");
const path = require("node:path");

// Older harness files may contain server credentials. Only the test runner's
// public endpoints and worktree database coordinates are valid inputs.
const runtimeKeys = new Set([
  "PLAYWRIGHT_BASE_URL", "PLAYWRIGHT_API_BASE_URL", "APP_PUBLIC_BASE_URL",
  "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PORT", "CADDY_PORT", "API_PORT"
]);

function readRuntimeEnv(repositoryRoot) {
  const runtimeEnvPath = path.join(repositoryRoot, ".harness/runtime.env");
  if (!fs.existsSync(runtimeEnvPath)) {
    return {};
  }

  const values = {};
  for (const rawLine of fs.readFileSync(runtimeEnvPath, "utf8").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#") || !line.includes("=")) {
      continue;
    }
    const [key, ...valueParts] = line.split("=");
    if (!runtimeKeys.has(key.trim())) continue;
    const raw = valueParts.join("=").trim();
    const value = raw.replace(/^['"]|['"]$/g, "");
    // Only double-quoted Compose output escapes literal dollar signs.
    values[key.trim()] = raw.startsWith('"') ? value.replaceAll("$$", "$") : value;
  }
  // The protected env file is replaced atomically before runtime.json. Derive
  // both public endpoints from the same read as the database coordinates.
  for (const [key, endpoint, host] of [
    ["CADDY_PORT", "PLAYWRIGHT_BASE_URL", "localhost"],
    ["API_PORT", "PLAYWRIGHT_API_BASE_URL", "127.0.0.1"]
  ]) {
    const port = values[key];
    delete values[key];
    if (port === undefined) continue;
    if (!/^[1-9][0-9]{0,4}$/.test(port) || Number(port) > 65535) {
      throw new Error(`Invalid worktree port for ${key}`);
    }
    if (!values[endpoint]) values[endpoint] = `http://${host}:${port}`;
  }
  return values;
}

function loadRuntimeEnv(repositoryRoot, targetEnv = process.env) {
  const values = readRuntimeEnv(repositoryRoot);
  for (const [key, value] of Object.entries(values)) {
    const worktreeCoordinate = key === "POSTGRES_DB" || key === "POSTGRES_PORT";
    if (worktreeCoordinate || targetEnv[key] === undefined || targetEnv[key] === "") {
      targetEnv[key] = value;
    }
  }
  if (targetEnv.PLAYWRIGHT_DATABASE_URL === undefined || targetEnv.PLAYWRIGHT_DATABASE_URL === "") {
    const databaseUrl = hostDatabaseUrlFromRuntimeEnv(targetEnv);
    if (databaseUrl !== null) {
      targetEnv.PLAYWRIGHT_DATABASE_URL = databaseUrl;
    }
  }
  return values;
}

function hostDatabaseUrlFromRuntimeEnv(targetEnv) {
  const requiredKeys = [
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PORT"
  ];
  if (requiredKeys.some((key) => targetEnv[key] === undefined || targetEnv[key] === "")) {
    return null;
  }

  const user = encodeURIComponent(targetEnv.POSTGRES_USER);
  // Only the local development role has a known bootstrap default.
  const passwordInput = targetEnv.POSTGRES_PASSWORD ??
    (targetEnv.POSTGRES_USER === "anytoolai" ? "anytoolai-local-only" : null);
  if (!passwordInput) return null;
  const password = encodeURIComponent(passwordInput);
  const database = encodeURIComponent(targetEnv.POSTGRES_DB);
  return `postgresql+psycopg://${user}:${password}@127.0.0.1:${targetEnv.POSTGRES_PORT}/${database}`;
}

module.exports = { loadRuntimeEnv, readRuntimeEnv };
