const assert = require("node:assert/strict");
const { test } = require("node:test");
const { dockerPath, validSession } = require("./journey-checks.cjs");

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
