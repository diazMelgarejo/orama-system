import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiFetch } from "./client";
import {
  listSessionSecrets,
  purgeSessionSecrets,
  saveSessionSecrets,
  setSessionSecret,
} from "./sessionSecrets";

vi.mock("./client", () => ({
  apiFetch: vi.fn(),
}));

const VALUE = "fixture-value-not-a-real-key";

describe("session secrets api", () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset();
    vi.mocked(apiFetch).mockImplementation((_path: string, init?: { method?: string }) => {
      if (init?.method === "PUT") return Promise.resolve({ name: "WANDB_API_KEY", state: "set" });
      if (init?.method === "POST") return Promise.resolve({ kind: "env", file: ".env" });
      if (init?.method === "DELETE") return Promise.resolve({ purged: true, names: [] });
      return Promise.resolve({ names: [], status: {} });
    });
  });

  it("lists the session names through the authenticated fetch helper", async () => {
    await listSessionSecrets();

    expect(apiFetch).toHaveBeenCalledWith("/api/session-secrets", { signal: undefined });
  });

  it("puts the value in the body, never in the path", async () => {
    await setSessionSecret("WANDB_API_KEY", VALUE);

    expect(apiFetch).toHaveBeenCalledWith("/api/session-secrets/WANDB_API_KEY", {
      method: "PUT",
      body: { value: VALUE },
      signal: undefined,
    });
  });

  it("encodes the name so the server refuses an invalid one instead of a mangled path", async () => {
    await setSessionSecret("lower/name", "v");

    expect(apiFetch).toHaveBeenCalledWith("/api/session-secrets/lower%2Fname", {
      method: "PUT",
      body: { value: "v" },
      signal: undefined,
    });
  });

  it("asks the server to save without sending any value", async () => {
    await saveSessionSecrets();

    expect(apiFetch).toHaveBeenCalledWith("/api/session-secrets/save", {
      method: "POST",
      signal: undefined,
    });
  });

  it("purges the session without sending any value", async () => {
    await purgeSessionSecrets();

    expect(apiFetch).toHaveBeenCalledWith("/api/session-secrets", {
      method: "DELETE",
      signal: undefined,
    });
  });

  it.each([
    ["a listing without names", () => listSessionSecrets(), { status: {} }],
    ["a listing with a non-text name", () => listSessionSecrets(), { names: [1], status: {} }],
    ["a listing that carries a value", () => listSessionSecrets(), { names: ["A_KEY"], status: { A_KEY: VALUE } }],
    ["an empty save answer", () => setSessionSecret("A_KEY", "v"), {}],
    ["an unknown save target", () => saveSessionSecrets(), { kind: "other", file: ".env" }],
    ["a purge that did not say it purged", () => purgeSessionSecrets(), { names: [] }],
    ["a body that is not an object", () => listSessionSecrets(), "ok"],
  ])("rejects %s without echoing it", async (_label, call, body) => {
    vi.mocked(apiFetch).mockReset().mockResolvedValue(body);

    const failure = await call().then(() => undefined, (error: Error) => error);

    expect(failure?.message).toMatch(/unexpected answer/);
    expect(failure?.message).not.toContain(VALUE);
  });
});
