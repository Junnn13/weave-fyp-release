import { readFileSync } from "node:fs";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PageNavigation } from "@/components/page-navigation";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let host: HTMLDivElement;
let root: Root;
let scrollTo: ReturnType<typeof vi.fn>;

function setPageMetrics({
  scrollHeight,
  innerHeight,
  scrollY,
}: {
  scrollHeight: number;
  innerHeight: number;
  scrollY: number;
}) {
  Object.defineProperty(document.documentElement, "scrollHeight", {
    configurable: true,
    value: scrollHeight,
  });
  Object.defineProperty(document.documentElement, "clientHeight", {
    configurable: true,
    value: innerHeight,
  });
  Object.defineProperty(document.body, "scrollHeight", {
    configurable: true,
    value: scrollHeight,
  });
  Object.defineProperty(window, "innerHeight", {
    configurable: true,
    value: innerHeight,
  });
  Object.defineProperty(window, "scrollY", {
    configurable: true,
    writable: true,
    value: scrollY,
  });
}

function setScrollY(value: number) {
  Object.defineProperty(window, "scrollY", {
    configurable: true,
    writable: true,
    value,
  });
}

async function render(view = "detail") {
  await act(async () => {
    root.render(<PageNavigation view={view} />);
  });
}

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  scrollTo = vi.fn();
  Object.defineProperty(window, "scrollTo", {
    configurable: true,
    value: scrollTo,
  });
  Object.defineProperty(window, "requestAnimationFrame", {
    configurable: true,
    value: (callback: FrameRequestCallback) => {
      callback(0);
      return 0;
    },
  });
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
});

describe("page position controls", () => {
  it("hides itself when the page has no scrollable content", async () => {
    setPageMetrics({ scrollHeight: 800, innerHeight: 800, scrollY: 0 });
    await render();
    expect(host.querySelector("nav.page-jump")).toBeNull();
  });

  it("shows both buttons, disables the current edge and scrolls instantly", async () => {
    setPageMetrics({ scrollHeight: 2400, innerHeight: 800, scrollY: 0 });
    await render();

    const top = host.querySelector('button[aria-label="Back to top"]') as HTMLButtonElement;
    const bottom = host.querySelector('button[aria-label="Jump to bottom"]') as HTMLButtonElement;
    expect(top).not.toBeNull();
    expect(bottom).not.toBeNull();
    expect(top.title).toBe("Back to top");
    expect(bottom.title).toBe("Jump to bottom");
    expect(top.disabled).toBe(true);
    expect(bottom.disabled).toBe(false);

    await act(async () => bottom.click());
    expect(scrollTo).toHaveBeenCalledWith({ top: 1600, left: 0, behavior: "auto" });

    setScrollY(1600);
    await act(async () => window.dispatchEvent(new Event("scroll")));
    expect(bottom.disabled).toBe(true);
    expect(top.disabled).toBe(false);

    await act(async () => top.click());
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 0, left: 0, behavior: "auto" });
  });

  it("keeps keyboard labels and focus behavior on the real buttons", async () => {
    setPageMetrics({ scrollHeight: 2400, innerHeight: 800, scrollY: 700 });
    await render();
    const top = host.querySelector('button[aria-label="Back to top"]') as HTMLButtonElement;
    top.focus();
    expect(document.activeElement).toBe(top);
  });

  it("re-evaluates when a page becomes long after a view change", async () => {
    setPageMetrics({ scrollHeight: 700, innerHeight: 800, scrollY: 0 });
    await render("overview");
    expect(host.querySelector("nav.page-jump")).toBeNull();

    setPageMetrics({ scrollHeight: 2200, innerHeight: 800, scrollY: 0 });
    await render("history");
    expect(host.querySelector("nav.page-jump")).not.toBeNull();
  });

  it("defines fixed, theme-aware, mobile-safe navigation styles", () => {
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).toMatch(/\.page-jump \{[^}]*position: fixed/);
    expect(css).toMatch(/\.page-jump \{[^}]*right: max\(18px, env\(safe-area-inset-right\)\)/);
    expect(css).toMatch(/\.page-jump \{[^}]*bottom: max\(18px, env\(safe-area-inset-bottom\)\)/);
    expect(css).toMatch(/\.page-jump \{[^}]*background: var\(--surface\)/);
    expect(css).toContain(".page-jump-button:disabled");
    expect(css).toMatch(/@media \(max-width: 760px\)[^{]*\{[^}]*\.page-jump \{/s);
    const workspace = readFileSync("components/workspace.tsx", "utf8");
    expect(workspace).toContain("<PageNavigation view={view} hidden={mobileNavOpen} />");
  });
});
