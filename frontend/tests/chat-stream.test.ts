import { APICallError, jsonSchema } from "ai";
import { MockLanguageModelV4, simulateReadableStream } from "ai/test";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

const chatMocks = vi.hoisted(() => ({
  createLanguageModel: vi.fn(),
  createFallbackLanguageModel: vi.fn(),
  createAuthenticatedMcpClient: vi.fn(),
}));

vi.mock("@/lib/agent", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/agent")>();
  return {
    ...actual,
    createLanguageModel: chatMocks.createLanguageModel,
    createFallbackLanguageModel: chatMocks.createFallbackLanguageModel,
    createAuthenticatedMcpClient: chatMocks.createAuthenticatedMcpClient,
  };
});

import { POST as chat } from "@/app/api/chat/route";

const modelUsage = {
  inputTokens: {
    total: 5,
    noCache: 5,
    cacheRead: undefined,
    cacheWrite: undefined,
  },
  outputTokens: {
    total: 3,
    text: 3,
    reasoning: undefined,
  },
};

function textModel(
  text: string,
  provider = "mock-provider",
  modelId = "mock-model",
  onRequest?: (request: unknown) => void,
) {
  return new MockLanguageModelV4({
    provider,
    modelId,
    doStream: async (request) => {
      onRequest?.(request);
      return {
        stream: simulateReadableStream({
          chunks: [
            { type: "stream-start", warnings: [] },
            { type: "text-start", id: "text-1" },
            { type: "text-delta", id: "text-1", delta: text },
            { type: "text-end", id: "text-1" },
            {
              type: "finish",
              finishReason: { unified: "stop", raw: undefined },
              usage: modelUsage,
            },
          ],
        }),
      };
    },
  });
}

function failingModel(
  error: Error,
  provider = "mock-provider",
  modelId = "mock-model",
) {
  return new MockLanguageModelV4({
    provider,
    modelId,
    doStream: async () => {
      throw error;
    },
  });
}

function fakeMcpClient(options: { cartFailure?: Error } = {}) {
  const inputSchema = jsonSchema({
    type: "object",
    properties: {},
    additionalProperties: false,
  });
  const makeTool = (execute: () => Promise<unknown>) => ({
    description: "Mock tool.",
    inputSchema,
    execute,
  });
  const search = vi.fn(async () => ({ restaurants: [] }));
  const client = {
    tools: vi.fn(async () => ({
      search_restaurants: makeTool(search),
      get_menu: makeTool(async () => ({})),
      add_to_cart: makeTool(async () => ({})),
      view_cart: makeTool(async () => {
        if (options.cartFailure) throw options.cartFailure;
        return { items: [], exclude_allergens: [] };
      }),
      track_order: makeTool(async () => ({})),
    })),
    close: vi.fn(async () => {}),
  };
  return { client, search };
}

function request(text: string) {
  return new NextRequest("http://localhost:3000/api/chat", {
    method: "POST",
    headers: {
      origin: "http://localhost:3000",
      cookie: "twiggy_session=test-session",
      "content-type": "application/json",
    },
    body: JSON.stringify({
      messages: [
        { role: "user", parts: [{ type: "text", text }] },
      ],
    }),
  });
}

function configureChat(client = fakeMcpClient().client) {
  vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
  vi.stubEnv("BACKEND_URL", "http://backend.test");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({ blocked: false, unsupported_allergens: [] }),
    ),
  );
  chatMocks.createAuthenticatedMcpClient.mockResolvedValue(client);
}

function googleProviderError(statusCode: number) {
  const status = statusCode === 503 ? "UNAVAILABLE" : "RESOURCE_EXHAUSTED";
  return new APICallError({
    message: "Mock transient Google error.",
    url: "https://generativelanguage.googleapis.com/v1beta/mock",
    requestBodyValues: {},
    statusCode,
    data: {
      error: {
        code: statusCode,
        status,
        message: "Mock transient Google error.",
      },
    },
  });
}

describe("chat streaming startup and failures", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    configureChat();
    chatMocks.createLanguageModel.mockReturnValue(textModel("Hello, I'm Twiggy Genie."));
    chatMocks.createFallbackLanguageModel.mockReturnValue(undefined);
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it.each([
    ["Hello! Introduce yourself as Twiggy Genie.", "Hello, I'm Twiggy Genie."],
    [
      "Explain how vegetarian food ordering works.",
      "I can help find vegetarian dishes and restaurants.",
    ],
  ])("returns assistant text for a normal informational prompt: %s", async (prompt, answer) => {
    chatMocks.createLanguageModel.mockReturnValue(textModel(answer));

    const response = await chat(request(prompt));
    const stream = await response.text();

    expect(response.status).toBe(200);
    expect(response.headers.get("x-request-id")).toMatch(
      /^[0-9a-f-]{36}$/i,
    );
    expect(stream).toContain(answer);
    expect(stream).toContain('"type":"finish"');
  });

  it("answers general high-value acknowledgement questions through the instructed model path", async () => {
    const answer =
      "For totals above ₹2,000, the app provides a preview, asks for your initial confirmation, then requests the separate exact acknowledgement before it handles placement.";
    let modelRequest: unknown;
    chatMocks.createLanguageModel.mockReturnValue(
      textModel(answer, "mock-provider", "mock-model", (request) => {
        modelRequest = request;
      }),
    );

    const response = await chat(
      request("Does Twiggy Genie have a separate high-value acknowledgement?"),
    );
    const stream = await response.text();

    expect(response.status).toBe(200);
    expect(stream).toContain(answer);
    expect(chatMocks.createLanguageModel).toHaveBeenCalledOnce();
    expect(JSON.stringify(modelRequest) ?? "").toContain(
      "Never claim that it does not exist",
    );
    const fetchCalls = vi.mocked(fetch).mock.calls;
    expect(
      fetchCalls.some(([url]) =>
        /\/api\/orders(?:\/|$)/.test(new URL(String(url)).pathname),
      ),
    ).toBe(false);
  });

  it("returns a safe non-success response when MCP setup fails", async () => {
    chatMocks.createAuthenticatedMcpClient.mockRejectedValue(
      new Error("private MCP transport detail"),
    );
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const response = await chat(request("Hello!"));
    const body = await response.text();

    expect(response.status).toBe(503);
    expect(body).toContain("The chat or commerce service is unavailable.");
    expect(body).not.toContain("private MCP transport detail");
    expect(info.mock.calls.map(([line]) => String(line)).join("\n")).toContain(
      '"phase":"mcp_connect"',
    );
  });

  it("returns a safe non-success response when the initial cart read fails", async () => {
    const { client } = fakeMcpClient({
      cartFailure: new Error("private cart response detail"),
    });
    configureChat(client);
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const response = await chat(request("Hello!"));
    const body = await response.text();

    expect(response.status).toBe(503);
    expect(body).toContain("The chat or commerce service is unavailable.");
    expect(body).not.toContain("private cart response detail");
    expect(info.mock.calls.map(([line]) => String(line)).join("\n")).toContain(
      '"phase":"mcp_cart_read"',
    );
  });

  it("returns a safe non-success response when model generation fails before output", async () => {
    chatMocks.createLanguageModel.mockReturnValue(
      failingModel(new Error("private provider authentication detail")),
    );
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const response = await chat(request("Hello!"));
    const body = await response.text();

    expect(response.status).toBe(502);
    expect(body).toContain("The assistant could not generate a response.");
    expect(body).not.toContain("private provider authentication detail");
    expect(info.mock.calls.map(([line]) => String(line)).join("\n")).toContain(
      '"phase":"model_generation"',
    );
  });

  it("uses the configured fallback model after an initial transient error", async () => {
    const { client } = fakeMcpClient();
    configureChat(client);
    chatMocks.createLanguageModel.mockReturnValue(
      failingModel(
        googleProviderError(503),
        "google.generative-ai",
        "gemini-primary-test",
      ),
    );
    chatMocks.createFallbackLanguageModel.mockReturnValue(
      textModel(
        "The fallback model answered.",
        "google.generative-ai",
        "gemini-fallback-test",
      ),
    );
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const response = await chat(request("Hello!"));
    const body = await response.text();

    expect(response.status).toBe(200);
    expect(body).toContain("The fallback model answered.");
    expect(chatMocks.createFallbackLanguageModel).toHaveBeenCalledOnce();
    expect(client.tools).toHaveBeenCalledOnce();
    expect(info.mock.calls.map(([line]) => String(line)).join("\n")).toContain(
      '"phase":"model_fallback_generation"',
    );
  });

  it("returns a safe failure when the configured fallback also fails", async () => {
    chatMocks.createLanguageModel.mockReturnValue(
      failingModel(
        googleProviderError(503),
        "google.generative-ai",
        "gemini-primary-test",
      ),
    );
    chatMocks.createFallbackLanguageModel.mockReturnValue(
      failingModel(
        googleProviderError(429),
        "google.generative-ai",
        "gemini-fallback-test",
      ),
    );

    const response = await chat(request("Hello!"));
    const body = await response.text();

    expect(response.status).toBe(502);
    expect(body).toContain("The assistant could not generate a response.");
    expect(chatMocks.createFallbackLanguageModel).toHaveBeenCalledOnce();
    expect(body).not.toContain("Mock transient Google error.");
  });

  it("falls back when hidden reasoning arrives but no user-visible output follows", async () => {
    vi.useFakeTimers();
    let markModelStarted!: () => void;
    const modelStarted = new Promise<void>((resolve) => {
      markModelStarted = resolve;
    });
    const { client, search } = fakeMcpClient();
    configureChat(client);
    chatMocks.createLanguageModel.mockReturnValue(
      new MockLanguageModelV4({
        provider: "google.generative-ai",
        modelId: "gemini-primary-test",
        doStream: async ({ abortSignal }) => {
          markModelStarted();
          if (!abortSignal) throw new Error("Missing SDK abort signal.");
          return {
            stream: new ReadableStream({
              start(controller) {
                controller.enqueue({ type: "stream-start", warnings: [] });
                controller.enqueue({ type: "reasoning-start", id: "reason-1" });
                controller.enqueue({
                  type: "reasoning-delta",
                  id: "reason-1",
                  delta: "private reasoning",
                });
                const abortStream = () =>
                  controller.error(abortSignal.reason);
                if (abortSignal.aborted) {
                  abortStream();
                } else {
                  abortSignal.addEventListener("abort", abortStream, {
                    once: true,
                  });
                }
              },
            }),
          };
        },
      }),
    );
    chatMocks.createFallbackLanguageModel.mockReturnValue(
      textModel(
        "Fallback response after hidden reasoning.",
        "google.generative-ai",
        "gemini-fallback-test",
      ),
    );
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const responsePromise = chat(request("Hello!"));
    await modelStarted;
    await vi.advanceTimersByTimeAsync(15_001);
    await vi.advanceTimersByTimeAsync(10);
    const response = await responsePromise;
    const body = await response.text();
    const diagnostics = info.mock.calls
      .map(([line]) => JSON.parse(String(line)) as Record<string, unknown>)
      .filter((event) => String(event.phase).includes("fallback"));

    expect(response.status).toBe(200);
    expect(body).toContain("Fallback response after hidden reasoning.");
    expect(chatMocks.createFallbackLanguageModel).toHaveBeenCalledOnce();
    expect(client.tools).toHaveBeenCalledOnce();
    expect(search).not.toHaveBeenCalled();
    expect(diagnostics).toContainEqual(
      expect.objectContaining({ phase: "model_fallback_selected" }),
    );
    expect(diagnostics).toContainEqual(
      expect.objectContaining({
        phase: "model_fallback_generation",
        status: "success",
      }),
    );
  });

  it("logs sanitized Google API error metadata without request data or secrets", async () => {
    const apiKey = "AIzaSyD-ThisIsAFakeKeyForTestingOnly123456";
    const privateText = "private user prompt";
    const errorMessage =
      `Model gemini-3.8-flash was not found; API key: ${apiKey}; ` +
      `user@example.com "${privateText}" https://example.test/path?key=${apiKey}`;
    chatMocks.createLanguageModel.mockReturnValue(
      failingModel(
        new APICallError({
          message: errorMessage,
          url: "https://example.test/path?key=private",
          requestBodyValues: { prompt: privateText },
          statusCode: 404,
          responseHeaders: { authorization: "Bearer private-token" },
          responseBody: errorMessage,
          data: {
            error: {
              code: 404,
              status: "NOT_FOUND",
              message: errorMessage,
              details: [{ privateText }],
            },
          },
        }),
        "google.generative-ai",
        "gemini-3.8-flash",
      ),
    );
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const response = await chat(request("Hello!"));
    const diagnostics = info.mock.calls
      .map(([line]) => JSON.parse(String(line)) as Record<string, unknown>)
      .filter((event) => event.phase === "model_generation");
    const diagnosticText = JSON.stringify(diagnostics);

    expect(response.status).toBe(502);
    expect(diagnostics).toHaveLength(1);
    expect(diagnostics[0]).toMatchObject({
      status: "failure",
      httpStatus: 404,
      googleErrorCode: 404,
      googleErrorStatus: "NOT_FOUND",
      errorCategory: "model_not_found",
    });
    expect(diagnostics[0]?.provider).toEqual(expect.any(String));
    expect(diagnostics[0]?.modelId).toEqual(expect.any(String));
    expect(diagnostics[0]?.safeErrorMessage).toEqual(expect.any(String));
    expect(diagnosticText).not.toContain(apiKey);
    expect(diagnosticText).not.toContain(privateText);
    expect(diagnosticText).not.toContain("user@example.com");
    expect(diagnosticText).not.toContain("private-token");
    expect(diagnosticText).not.toContain("example.test");
  });

  it("fails safely when the supported first-output timeout expires", async () => {
    vi.useFakeTimers();
    let markModelStarted!: () => void;
    const modelStarted = new Promise<void>((resolve) => {
      markModelStarted = resolve;
    });
    chatMocks.createLanguageModel.mockReturnValue(
      new MockLanguageModelV4({
        doStream: async ({ abortSignal }) => {
          markModelStarted();
          if (!abortSignal) throw new Error("Missing SDK abort signal.");
          return {
            stream: new ReadableStream({
              start(controller) {
                const abortStream = () =>
                  controller.error(abortSignal.reason);
                if (abortSignal.aborted) {
                  abortStream();
                } else {
                  abortSignal.addEventListener("abort", abortStream, {
                    once: true,
                  });
                }
              },
            }),
          };
        },
      }),
    );

    const responsePromise = chat(request("Hello!"));
    await modelStarted;
    await vi.advanceTimersByTimeAsync(15_001);
    const response = await responsePromise;

    expect(response.status).toBe(502);
    expect(await response.text()).toContain(
      "The assistant could not generate a response.",
    );
  });

  it("reports a provider failure after tool execution as a safe stream error", async () => {
    const { client, search } = fakeMcpClient();
    configureChat(client);
    let callNumber = 0;
    chatMocks.createLanguageModel.mockReturnValue(
      new MockLanguageModelV4({
        doStream: async () => {
          callNumber += 1;
          if (callNumber > 1) {
            throw new Error("private follow-up provider detail");
          }
          return {
            stream: simulateReadableStream({
              chunks: [
                { type: "stream-start", warnings: [] },
                {
                  type: "tool-call",
                  toolCallId: "search-call",
                  toolName: "search_restaurants",
                  input: "{}",
                },
                {
                  type: "finish",
                  finishReason: { unified: "tool-calls", raw: undefined },
                  usage: modelUsage,
                },
              ],
            }),
          };
        },
      }),
    );
    const info = vi.spyOn(console, "info").mockImplementation(() => {});

    const prompt = "Find vegetarian restaurants without exposing user text.";
    const response = await chat(request(prompt));
    const stream = await response.text();
    const diagnosticLines = info.mock.calls.map(([line]) => String(line));
    const diagnostics = diagnosticLines.map((line) => JSON.parse(line) as {
      requestId: string;
      phase: string;
      durationMs: number;
      status: string;
      toolName?: string;
    });

    expect(response.status).toBe(200);
    expect(search).toHaveBeenCalledOnce();
    expect(stream).toContain("Twiggy Genie could not complete this response.");
    expect(stream).not.toContain("private follow-up provider detail");
    expect(diagnostics).toContainEqual(
      expect.objectContaining({
        requestId: response.headers.get("x-request-id"),
        phase: "mcp_tool_execution",
        status: "success",
        toolName: "search_restaurants",
      }),
    );
    expect(diagnostics).toContainEqual(
      expect.objectContaining({
        requestId: response.headers.get("x-request-id"),
        phase: "chat_stream",
        status: "failure",
      }),
    );
    expect(diagnostics.every((event) => event.durationMs >= 0)).toBe(true);
    expect(diagnosticLines.join("\n")).not.toContain(prompt);
  });
});
