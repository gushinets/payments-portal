const assert = require("node:assert/strict");
const { test } = require("node:test");
const { bindRun, dockerPath, ownedContainer, validSession } = require("./journey-checks.cjs");

test("Docker uses an absolute executable without searching PATH", () => {
  const trusted = process.platform === "win32" ? "E:/Docker/resources/bin/docker.exe" : "/opt/docker/bin/docker";
  assert.equal(dockerPath(trusted), trusted);
  for (const relative of ["docker", "./docker", "bin/docker"]) {
    assert.throws(() => dockerPath(relative), /absolute/);
  }
});

test("session fields are exact and independent of key order", () => {
  const user = { id: 1 };
  assert.ok(validSession({ user, csrfToken: null }));
  assert.ok(validSession({ csrfToken: null, user }));
  assert.ok(!validSession({ user }));
  assert.ok(!validSession({ user, csrfToken: null, extra: true }));
  assert.ok(!validSession({ user: {}, csrfToken: null }));
  assert.ok(!validSession({ "csrfToken,user": null, user }));
});


test("refuse missing or ambiguous Docker targets", () => {
  const id = "a".repeat(64);
  assert.equal(ownedContainer(id), id);
  for (const result of ["", "portal-api", id + "\n" + id]) {
    assert.throws(() => ownedContainer(result), /ownership/);
  }
});

const run = { context: "local", engine_id: "engine", project: "dev1022-" + "a".repeat(24), owner: "b".repeat(32) };

test("context and engine changes prevent provisioning", () => {
  assert.throws(() => bindRun(run, () => "other", {}), /context/);
  assert.throws(() => bindRun(run, () => "local", {}), /engine/);
  assert.throws(() => bindRun(run, assert.fail, { DOCKER_HOST: "other" }), /context/);
});

test("pin the verified database and API IDs for the entire browser run", () => {
  const calls = [];
  const db = "c".repeat(64);
  const api = "d".repeat(64);
  function docker(args) {
    if (args[0] === "context") return run.context;
    assert.deepEqual(args.slice(0, 2), ["--context", run.context]);
    if (args[2] === "info") return run.engine_id;
    if (args[2] === "ps") {
      assert.ok(args.includes("label=com.docker.compose.project=" + run.project));
      assert.ok(args.includes("label=dev1022.run=" + run.owner));
      return args.at(-1).endsWith("=portal-db") ? db : api;
    }
    calls.push(args.slice(2));
  }
  const targets = bindRun(run, docker, {});
  targets.verifyEmail("fixture");
  targets.pause();
  targets.unpause();
  assert.deepEqual(calls[0].slice(0, 3), ["exec", "-i", db]);
  assert.deepEqual(calls.slice(1), [["pause", api], ["unpause", api]]);
});
