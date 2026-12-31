const path = require("node:path");

function dockerPath(configured) {
  const executable = configured ?? (process.platform === "win32"
    ? "C:/Program Files/Docker/Docker/resources/bin/docker.exe"
    : "/usr/bin/docker");
  if (!path.isAbsolute(executable) || (process.platform === "win32" && !/^[A-Za-z]:[\\/]/.test(executable))) {
    throw new Error("Set DEV1022_DOCKER to an absolute Docker CLI path");
  }
  return executable;
}

function validSession(body) {
  return Object.keys(body).length === 2 && Object.hasOwn(body, "csrfToken")
    && Object.hasOwn(body, "user") && Boolean(body.user?.id);
}

module.exports = { dockerPath, validSession };
