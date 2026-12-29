import { describe, expect, it } from "vitest";
import { parseBackendCallbacks } from "@/shared/config/backend-authorization";

describe("public backend callbacks", () => {
  it("accepts only the explicit public projection", () => {
    expect(parseBackendCallbacks(undefined)).toEqual([]);
    expect(parseBackendCallbacks('[{"consumer_id":"platform-kernel","callback_url":"https://kernel.test/portal-session/callback"}]'))
      .toEqual([{ consumerId: "platform-kernel", callbackUrl: "https://kernel.test/portal-session/callback" }]);
  });
  it.each([
    '{"secret":"sensitive-input"',
    '[{"consumer_id":"platform-kernel","callback_url":"sensitive-input"}]',
    '[{"consumer_id":"platform-kernel","callback_url":"https://kernel.test/callback","secret":"sensitive-input"}]',
  ])("rejects malformed or private configuration without echoing it", (raw) => {
    expect(() => parseBackendCallbacks(raw)).toThrow(/^backend_configuration_invalid$/);
  });

  it("B04 preserves existing callbacks alongside Scope Creep Guard", () => {
    const callbacks = {
      "platform-kernel": "https://kernel.test/portal-session/callback",
      "synthetic-summary": "https://summary.test/callback",
      "scope-creep-guard": "https://scg.example.test/portal-session/callback",
    };
    const entries = Object.entries(callbacks);
    const apiProjection = entries.map(([consumer_id, callback_url]) => ({ consumer_id, callback_url }));
    expect(parseBackendCallbacks(JSON.stringify(apiProjection))).toEqual(
      entries.map(([consumerId, callbackUrl]) => ({ consumerId, callbackUrl })),
    );

    for (const [consumer_id, callback_url] of [
      ["scope-creep-guard", "https://scg.example.test/other"],
      ["invalid-query", callbacks["scope-creep-guard"] + "?next=x"],
      ["invalid-fragment", callbacks["scope-creep-guard"] + "#x"],
    ]) {
      expect(() => parseBackendCallbacks(JSON.stringify([...apiProjection, { consumer_id, callback_url }])))
        .toThrow(/^backend_configuration_invalid$/);
    }
  });
});
