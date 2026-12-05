import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { KeyEntryForm } from "./KeyEntryForm";
import {
  listSessionSecrets,
  purgeSessionSecrets,
  saveSessionSecrets,
  setSessionSecret,
} from "@/api/sessionSecrets";

vi.mock("@/api/sessionSecrets", () => ({
  listSessionSecrets: vi.fn(),
  purgeSessionSecrets: vi.fn(),
  saveSessionSecrets: vi.fn(),
  setSessionSecret: vi.fn(),
}));

const VALUE = "fixture-value-not-a-real-key";

function renderForm(
  client = new QueryClient({
    defaultOptions: { mutations: { retry: false }, queries: { retry: false } },
  }),
) {
  render(
    <QueryClientProvider client={client}>
      <KeyEntryForm />
    </QueryClientProvider>,
  );
}

function liveResult() {
  return screen.getByRole("status", { name: "Key entry result" });
}

beforeEach(() => {
  vi.mocked(listSessionSecrets).mockReset().mockResolvedValue({ names: [], status: {} });
  vi.mocked(setSessionSecret).mockReset().mockResolvedValue({ name: "WANDB_API_KEY", state: "set" });
  vi.mocked(saveSessionSecrets).mockReset().mockResolvedValue({ kind: "env", file: ".env" });
  vi.mocked(purgeSessionSecrets).mockReset().mockResolvedValue({ purged: true, names: [] });
});

describe("KeyEntryForm", () => {
  it("uses a password field with autocomplete off", async () => {
    renderForm();

    const field = screen.getByLabelText("Value");
    expect(field).toHaveAttribute("type", "password");
    expect(field).toHaveAttribute("autocomplete", "off");
    await screen.findByText("not set");
  });

  it("sends the value in the request body, clears the field and leaves no value in the page", async () => {
    vi.mocked(listSessionSecrets)
      .mockResolvedValueOnce({ names: [], status: {} })
      .mockResolvedValue({ names: ["WANDB_API_KEY"], status: { WANDB_API_KEY: "set" } });
    renderForm();
    await screen.findByText("not set");

    fireEvent.change(screen.getByLabelText("Value"), { target: { value: VALUE } });
    fireEvent.click(screen.getByRole("button", { name: "Set key" }));

    await waitFor(() => expect(setSessionSecret).toHaveBeenCalledWith("WANDB_API_KEY", VALUE));
    expect(screen.getByLabelText("Value")).toHaveValue("");
    await screen.findByText("set");
    expect(document.body.innerHTML).not.toContain(VALUE);
  });

  it("announces the stored name in a live region", async () => {
    renderForm();
    await screen.findByText("not set");

    fireEvent.change(screen.getByLabelText("Value"), { target: { value: VALUE } });
    fireEvent.click(screen.getByRole("button", { name: "Set key" }));

    expect(liveResult()).toHaveAttribute("aria-live", "polite");
    await waitFor(() => expect(liveResult()).toHaveTextContent("WANDB_API_KEY is set for this session."));
  });

  it("shows set or not set and never a stored value", async () => {
    vi.mocked(listSessionSecrets).mockResolvedValue({
      names: ["WANDB_API_KEY"],
      status: { WANDB_API_KEY: "set" },
    });
    renderForm();

    await screen.findByText("set");
    expect(screen.getByLabelText("Value")).toHaveValue("");
    expect(screen.queryByText(/fixture-value-not-a-real-key/)).not.toBeInTheDocument();
  });

  it("shows not set for a name this session has not stored", async () => {
    renderForm();
    await screen.findByText("not set");

    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "OPENROUTER_API_KEY" } });

    expect(screen.getByText("not set")).toBeInTheDocument();
  });

  it("surfaces a refused value as an alert and clears the secret anyway", async () => {
    vi.mocked(setSessionSecret).mockRejectedValue(new Error("nothing was stored: the value was refused"));
    renderForm();
    await screen.findByText("not set");

    fireEvent.change(screen.getByLabelText("Value"), { target: { value: VALUE } });
    fireEvent.click(screen.getByRole("button", { name: "Set key" }));

    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/nothing was stored/i));
    expect(screen.getByLabelText("Value")).toHaveValue("");
    expect(document.body.innerHTML).not.toContain(VALUE);
  });

  it("surfaces a listing failure instead of showing a silent empty state", async () => {
    vi.mocked(listSessionSecrets).mockRejectedValue(new Error("401 on /api/session-secrets"));
    renderForm();

    await screen.findByText(/Keys could not be read: 401 on \/api\/session-secrets/);
  });

  it("offers both save targets with plain text and reports the written file", async () => {
    vi.mocked(saveSessionSecrets).mockResolvedValue({ kind: "session-env", file: ".env.abc123def456" });
    renderForm();
    await screen.findByText("not set");

    expect(screen.getByRole("group", { name: "Save targets" })).toBeInTheDocument();
    expect(screen.getByText(".env: written when .env has no filled value")).toBeInTheDocument();
    expect(screen.getByText(".env.<session>: written when .env already has values")).toBeInTheDocument();
    expect(screen.getByText(/has a filled value is never overwritten/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save to file" }));

    await waitFor(() => expect(liveResult()).toHaveTextContent(".env.abc123def456"));
    expect(liveResult()).toHaveTextContent(/\.env was left untouched/);
  });

  it("purges the session and announces it", async () => {
    renderForm();
    await screen.findByText("not set");

    fireEvent.click(screen.getByRole("button", { name: "Forget keys" }));

    await waitFor(() => expect(purgeSessionSecrets).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(liveResult()).toHaveTextContent(/Cleared every key/i));
  });

  it("claims neither set nor not set before the listing answers", () => {
    vi.mocked(listSessionSecrets).mockReturnValue(new Promise(() => {}));
    renderForm();

    expect(screen.getByText("loading")).toBeInTheDocument();
    expect(screen.queryByText("not set")).not.toBeInTheDocument();
  });

  it("says unavailable, not not-set, when the listing failed", async () => {
    vi.mocked(listSessionSecrets).mockRejectedValue(new Error("401 on /api/session-secrets"));
    renderForm();

    await screen.findByText("unavailable");
    expect(screen.queryByText("not set")).not.toBeInTheDocument();
  });

  it.each(["wandb_api_key", "A", "1KEY", "KEY-NAME"])(
    "refuses the name %s without clearing the typed value",
    async (name) => {
      renderForm();
      await screen.findByText("not set");
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: name } });
      fireEvent.change(screen.getByLabelText("Value"), { target: { value: VALUE } });

      fireEvent.click(screen.getByRole("button", { name: "Set key" }));

      expect(screen.getByRole("alert")).toHaveTextContent(/capital letters/i);
      expect(screen.getByLabelText("Value")).toHaveValue(VALUE);
      expect(setSessionSecret).not.toHaveBeenCalled();
    },
  );

  it.each([
    ["success", false],
    ["failure", true],
  ])("keeps no copy of the value in the mutation cache after %s", async (_label, fails) => {
    if (fails) vi.mocked(setSessionSecret).mockRejectedValue(new Error("refused"));
    const client = new QueryClient({
      defaultOptions: { mutations: { retry: false }, queries: { retry: false } },
    });
    renderForm(client);
    await screen.findByText("not set");
    fireEvent.change(screen.getByLabelText("Value"), { target: { value: VALUE } });

    fireEvent.click(screen.getByRole("button", { name: "Set key" }));

    await waitFor(() => expect(setSessionSecret).toHaveBeenCalledOnce());
    await waitFor(() => {
      const held = client.getMutationCache().getAll().map((m) => m.state.variables);
      expect(JSON.stringify(held)).not.toContain(VALUE);
    });
  });

  it("says when a .env is replaced and when it is left alone", async () => {
    renderForm();
    await screen.findByText("not set");

    expect(screen.getByText(/only blank lines, comments or empty entries is replaced/)).toBeInTheDocument();
  });
});
