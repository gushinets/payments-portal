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

function ownedContainer(result) {
  if (!/^[a-f0-9]{64}$/.test(result)) throw new Error("Cannot verify container ownership");
  return result;
}

function bindRun(run, docker, env = process.env) {
  const { context, engine_id: engineId, project, owner } = run;
  if (env.DOCKER_HOST || !/^dev1022-[0-9a-f]{24}$/.test(project) || !/^[0-9a-f]{32}$/.test(owner)
      || !context || !engineId || docker(["context", "show"]) !== context) {
    throw new Error("Invalid run or Docker context");
  }
  const command = (args, input) => docker(["--context", context, ...args], input);
  if (command(["info", "--format", "{{.ID}}"]) !== engineId) throw new Error("Docker engine changed");
  const target = service => ownedContainer(command([
    "ps", "-q", "--no-trunc",
    "--filter", "label=com.docker.compose.project=" + project,
    "--filter", "label=dev1022.run=" + owner,
    "--filter", "label=com.docker.compose.service=" + service,
  ]));
  // Check all browser entry points before provisioning. Keep immutable IDs
  // so a replacement container cannot receive a later command.
  for (const service of ["edge", "portal-web", "fit-api", "fit-web"]) target(service);
  const db = target("portal-db");
  const api = target("portal-api");
  return {
    verifyEmail: sql => command(["exec", "-i", db, "psql", "-XAtq", "-U", "portal", "-d", "portal"], sql),
    pause: () => command(["pause", api]),
    unpause: () => command(["unpause", api]),
  };
}

module.exports = { dockerPath, validSession, ownedContainer, bindRun };
