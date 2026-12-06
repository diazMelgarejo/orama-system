import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { ReadinessStrip } from "./ReadinessStrip";
import { UNAVAILABLE_STATE } from "./dataProvenance";

describe("ReadinessStrip", () => {
  it("stacks the four readiness cards on narrow screens and spreads them on wider ones", () => {
    const { container } = render(<ReadinessStrip state={UNAVAILABLE_STATE} />);
    const grid = container.querySelector(".grid") as HTMLElement;
    expect(grid.className).toMatch(/grid-cols-1/);
    expect(grid.className).toMatch(/sm:grid-cols-2/);
    expect(grid.className).toMatch(/md:grid-cols-4/);
  });

  it("shows all four readiness labels, with an unavailable portal reported as Offline", () => {
    render(<ReadinessStrip state={UNAVAILABLE_STATE} />);
    for (const label of ["PT Runtime", "Portal", "Gateway", "Hardware Policy"]) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getByText("Offline")).toBeInTheDocument();
  });

  const hardwareTile = () => screen.getByText("Hardware Policy").closest("div")?.parentElement as HTMLElement;
  const withRuntime = (data: Record<string, unknown> | null) => ({
    ...UNAVAILABLE_STATE,
    portal: { available: true, source: "test", data: {} },
    runtime: { available: data !== null, source: "test", data },
  });

  it.each([
    ["no runtime data", null],
    ["runtime data without a policy result", { ollama_mac: "online" }],
    ["a policy value it cannot read", { hardware_policy: { ok: false } }],
  ])("reports the hardware policy as Unknown with %s", (_label, data) => {
    render(<ReadinessStrip state={withRuntime(data)} />);

    expect(hardwareTile()).toHaveTextContent("Unknown");
    expect(hardwareTile()).toHaveTextContent("no policy result");
    expect(hardwareTile()).not.toHaveTextContent("all rules pass");
  });

  it("does not call a clean policy OK while the portal is offline", () => {
    render(
      <ReadinessStrip
        state={{ ...withRuntime({ hardware_policy: "ok" }), portal: UNAVAILABLE_STATE.portal }}
      />,
    );

    expect(hardwareTile()).toHaveTextContent("Unknown");
    expect(hardwareTile()).not.toHaveTextContent("OK");
  });

  it.each([
    ["a clean result", { hardware_policy: "ok" }, "OK", "all rules pass"],
    ["zero violations", { hw_violations: 0 }, "OK", "all rules pass"],
    ["a warning", { hardware_policy: "warn" }, "Warning", "violation count unavailable"],
    ["counted violations", { hw_violations: 3 }, "Warning", "3 rules blocked"],
  ])("keeps the label for %s", (_label, data, status, detail) => {
    render(<ReadinessStrip state={withRuntime(data)} />);

    expect(hardwareTile()).toHaveTextContent(status);
    expect(hardwareTile()).toHaveTextContent(detail);
  });
});
