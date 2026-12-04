import { afterEach, describe, expect, it } from "vitest";
import { backendBaseUrl } from "@/lib/backend-proxy";

describe("development backend boundary", () => {
  afterEach(() => { delete process.env.WEAVE_BACKEND_URL; });

  it("defaults to the loopback FastAPI origin", () => {
    expect(backendBaseUrl()).toBe("http://127.0.0.1:8000");
  });

  it("rejects a public backend origin", () => {
    process.env.WEAVE_BACKEND_URL = "https://api.example.com";
    expect(() => backendBaseUrl()).toThrow(/loopback/);
  });
});
