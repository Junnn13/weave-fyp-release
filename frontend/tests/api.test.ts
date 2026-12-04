import { describe, expect, it, vi } from "vitest";
import { ApiFailure, buildTaskRequest, executeTask } from "@/lib/api";
import { validateInputs } from "@/components/task-composer";
import { successResult } from "./fixtures";

describe("task input and request construction", () => {
  it("rejects an empty task", () => {
    expect(validateInputs("   ", "{}").error).toMatch(/Describe/);
  });

  it("rejects malformed or non-object provided_inputs", () => {
    expect(validateInputs("Review this", "{oops").error).toMatch(/valid JSON/);
    expect(validateInputs("Review this", "[]").error).toMatch(/JSON object/);
  });

  it("accepts named JSON inputs", () => {
    expect(validateInputs("Review this", '{"matter":"SYN-1"}').inputs).toEqual({ matter: "SYN-1" });
  });

  it("constructs the exact public request boundary", () => {
    expect(buildTaskRequest({ taskId: " task-1 ", taskText: " Review this ", providedInputs: { fact: true } })).toEqual({
      task_id: "task-1",
      task_text: "Review this",
      execution_mode: "executable_now",
      provided_inputs: { fact: true },
      provided_files: [],
      metadata: { source: "weave-browser-workspace" },
    });
  });
});

describe("HTTP failures", () => {
  const request = buildTaskRequest({ taskId: "task", taskText: "Review", providedInputs: {} });

  it("returns a typed successful result", async () => {
    const fetcher = vi.fn(async () => Response.json(successResult()));
    await expect(executeTask(request, fetcher as typeof fetch)).resolves.toMatchObject({ orchestration_status: "success" });
    expect(fetcher).toHaveBeenCalledWith("/api/weave/execute", expect.objectContaining({ method: "POST" }));
  });

  it("surfaces HTTP 422 validation details", async () => {
    const fetcher = vi.fn(async () => Response.json({ detail: [{ msg: "Field required" }] }, { status: 422 }));
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({ kind: "validation", message: "Check the request fields and attachments, then try again." });
  });

  it("surfaces HTTP 503 overload and Retry-After without retrying", async () => {
    const fetcher = vi.fn(async () => Response.json(
      { detail: { code: "service_overloaded", message: "Workflow execution capacity is temporarily unavailable" } },
      { status: 503, headers: { "Retry-After": "1" } },
    ));
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({ kind: "overloaded", retryAfterSeconds: 1 });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("keeps HTTP 500 details generic", async () => {
    const fetcher = vi.fn(async () => Response.json({ detail: "Internal server error" }, { status: 500 }));
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({
      kind: "server",
      message: "The backend could not complete the request safely.",
    });
  });

  it("keeps non-JSON HTTP 500 failures generic", async () => {
    const fetcher = vi.fn(async () => new Response("private server traceback", { status: 500 }));
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({ kind: "server" });
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it("handles network failure", async () => {
    const fetcher = vi.fn(async () => { throw new Error("secret socket path"); });
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toBeInstanceOf(ApiFailure);
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({ kind: "network" });
  });

  it("distinguishes user cancellation from a network failure", async () => {
    const controller = new AbortController();
    const fetcher = vi.fn(async () => {
      controller.abort();
      throw new DOMException("Aborted", "AbortError");
    });
    await expect(executeTask(request, fetcher as typeof fetch, controller.signal)).rejects.toMatchObject({
      kind: "cancelled",
      message: "The browser request was cancelled.",
    });
  });

  it("maps a disconnected proxy response to the network state", async () => {
    const fetcher = vi.fn(async () => Response.json(
      { detail: { code: "backend_unreachable", message: "The local Weave backend is unreachable" } },
      { status: 502 },
    ));
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({ kind: "network" });
  });

  it("rejects malformed successful responses", async () => {
    const fetcher = vi.fn(async () => Response.json({
      ...successResult(),
      classification: { trigger: null },
    }));
    await expect(executeTask(request, fetcher as typeof fetch)).rejects.toMatchObject({ kind: "malformed" });
  });
});
