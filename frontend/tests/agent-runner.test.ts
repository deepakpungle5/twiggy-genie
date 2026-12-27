import { APICallError, jsonSchema } from "ai";
import { MockLanguageModelV4, simulateReadableStream } from "ai/test";
import type { MCPClient } from "@ai-sdk/mcp";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createLanguageModel } from "@/lib/agent";
import {
  InMemoryConfirmationStore,
  runAgentTurn,
  type PendingPreview,
} from "@/lib/agent-runner";

afterEach(() => {
  vi.unstubAllEnvs();
});

const preview: PendingPreview = {
  confirmationId: "private-confirmation-id",
  expiresAt: Date.now() + 60_000,
  totalAmount: "120.00",
  highValue: false,
  stage: "confirm",
};

function createModel(
  text: string,
  provider = "mock-provider",
  modelId = "mock-model",
) {
  return new MockLanguageModelV4({
    provider,
    modelId,
    doStream: async () => ({
      stream: simulateReadableStream({
        chunks: [
          { type: "stream-start", warnings: [] },
          { type: "text-start", id: "text-1" },
          { type: "text-delta", id: "text-1", delta: text },
          { type: "text-end", id: "text-1" },
          {
            type: "finish",
            finishReason: { unified: "stop", raw: undefined },
            usage: {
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
            },
          },
        ],
      }),
    }),
  });
}

function createProviderError(statusCode: number) {
  const status =
    statusCode === 429
      ? "RESOURCE_EXHAUSTED"
      : statusCode === 503
        ? "UNAVAILABLE"
        : statusCode === 401
          ? "UNAUTHENTICATED"
        : statusCode === 403
          ? "PERMISSION_DENIED"
          : "INVALID_ARGUMENT";
  return new APICallError({
    message: "Mock provider error.",
    url: "https://generativelanguage.googleapis.com/v1beta/mock",
    requestBodyValues: {},
    statusCode,
    data: {
      error: { code: statusCode, status, message: "Mock provider error." },
    },
  });
}

function createFailingGoogleModel(statusCode: number, modelId: string) {
  return new MockLanguageModelV4({
    provider: "google.generative-ai",
    modelId,
    doStream: async () => {
      throw createProviderError(statusCode);
    },
  });
}

function createFakeClient() {
  const inputSchema = jsonSchema({
    type: "object",
    properties: {},
    additionalProperties: false,
  });
  const tool = (execute: () => Promise<unknown>) => ({
    description: "Mock tool.",
    inputSchema,
    execute,
  });
  const searchRestaurants = vi.fn(async () => ({}));
  const addToCart = vi.fn(async () => ({ exclude_allergens: ["dairy"] }));
  const viewCart = vi.fn(async () => ({ exclude_allergens: [] }));
  const client = {
    tools: vi.fn(async () => ({
      search_restaurants: tool(searchRestaurants),
      get_menu: tool(async () => ({})),
      add_to_cart: tool(addToCart),
      view_cart: tool(viewCart),
      track_order: tool(async () => ({})),
      place_order: tool(async () => ({})),
      preview_order: tool(async () => ({})),
      cancel_order: tool(async () => ({})),
    })),
    close: vi.fn(async () => {}),
  };
  return Object.assign(client, { addToCart, searchRestaurants, viewCart });
}

describe("injectable agent runner", () => {
  it("streams a mock response and usage without live model credentials", async () => {
    vi.stubEnv("LLM_API_KEY", "");
    vi.stubEnv("LLM_MODEL", "");
    const client = createFakeClient();
    const events: string[] = [];
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Find a restaurant." }],
      confirmationStore: new InMemoryConfirmationStore(),
      model: createModel("Here are some options."),
      createClient: async () => client as unknown as MCPClient,
      onEvent: (event) => {
        if (event.type === "text") events.push(event.text);
      },
    });

    expect(turn.kind).toBe("stream");
    if (turn.kind !== "stream") return;
    for await (const part of turn.stream) void part;
    expect(events.join("")).toBe("Here are some options.");
    expect(turn.toolCallCount).toBe(0);
    expect((await turn.usage).inputTokens).toBe(5);
    await turn.close();
    expect(client.close).toHaveBeenCalledOnce();
  });

  it("loads the authenticated cart in a new chat with no prior history", async () => {
    const client = createFakeClient();
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Show my cart." }],
      confirmationStore: new InMemoryConfirmationStore(),
      model: createModel("Your cart is empty."),
      createClient: async () => client as unknown as MCPClient,
    });

    expect(turn.kind).toBe("stream");
    if (turn.kind !== "stream") return;
    for await (const part of turn.stream) void part;
    expect(client.viewCart).toHaveBeenCalledOnce();
    await turn.close();
  });

  it.each([429, 503])(
    "uses the configured fallback after transient HTTP %s",
    async (statusCode) => {
      const client = createFakeClient();
      const fallbackModel = createModel(
        "Fallback response.",
        "google.generative-ai",
        "gemini-fallback-test",
      );
      const fallbackFactory = vi.fn(() => fallbackModel);
      const turn = await runAgentTurn({
        accessToken: "test-session",
        messages: [{ role: "user", content: "Hello!" }],
        confirmationStore: new InMemoryConfirmationStore(),
        model: createFailingGoogleModel(statusCode, "gemini-primary-test"),
        fallbackModel: fallbackFactory,
        createClient: async () => client as unknown as MCPClient,
      });

      expect(turn.kind).toBe("stream");
      if (turn.kind !== "stream") return;
      for await (const part of turn.stream) void part;
      const fallbackStream = await turn.fallbackBeforeOutput?.();
      expect(fallbackStream).toBeDefined();
      const text: string[] = [];
      if (fallbackStream) {
        for await (const part of fallbackStream) {
          if (part.type === "text-delta") text.push(part.text);
        }
      }

      expect(text.join("")).toBe("Fallback response.");
      expect(fallbackFactory).toHaveBeenCalledOnce();
      expect(client.tools).toHaveBeenCalledOnce();
      expect(client.searchRestaurants).not.toHaveBeenCalled();
      await turn.close();
    },
  );

  it("does not try a second fallback when the fallback generation fails", async () => {
    const client = createFakeClient();
    const fallbackFactory = vi.fn(() =>
      createFailingGoogleModel(503, "gemini-fallback-test"),
    );
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Hello!" }],
      confirmationStore: new InMemoryConfirmationStore(),
      model: createFailingGoogleModel(503, "gemini-primary-test"),
      fallbackModel: fallbackFactory,
      createClient: async () => client as unknown as MCPClient,
    });

    expect(turn.kind).toBe("stream");
    if (turn.kind !== "stream") return;
    for await (const part of turn.stream) void part;
    const fallbackStream = await turn.fallbackBeforeOutput?.();
    expect(fallbackStream).toBeDefined();
    if (fallbackStream) {
      for await (const part of fallbackStream) void part;
    }

    expect(fallbackFactory).toHaveBeenCalledOnce();
    expect(await turn.fallbackBeforeOutput?.()).toBeUndefined();
    expect(fallbackFactory).toHaveBeenCalledOnce();
    await turn.close();
  });

  it.each([400, 401, 403])(
    "does not fall back for non-transient HTTP %s",
    async (statusCode) => {
      const client = createFakeClient();
      const fallbackFactory = vi.fn(() => createModel("Should not run."));
      const turn = await runAgentTurn({
        accessToken: "test-session",
        messages: [{ role: "user", content: "Hello!" }],
        confirmationStore: new InMemoryConfirmationStore(),
        model: createFailingGoogleModel(statusCode, "gemini-primary-test"),
        fallbackModel: fallbackFactory,
        createClient: async () => client as unknown as MCPClient,
      });

      expect(turn.kind).toBe("stream");
      if (turn.kind !== "stream") return;
      for await (const part of turn.stream) void part;

      expect(await turn.fallbackBeforeOutput?.()).toBeUndefined();
      expect(fallbackFactory).not.toHaveBeenCalled();
      await turn.close();
    },
  );

  it("does not fall back after a tool call has executed", async () => {
    const client = createFakeClient();
    let modelCall = 0;
    const primaryModel = new MockLanguageModelV4({
      provider: "google.generative-ai",
      modelId: "gemini-primary-test",
      doStream: async () => {
        modelCall += 1;
        if (modelCall > 1) throw createProviderError(503);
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
                usage: {
                  inputTokens: {
                    total: 5,
                    noCache: 5,
                    cacheRead: undefined,
                    cacheWrite: undefined,
                  },
                  outputTokens: {
                    total: 1,
                    text: 1,
                    reasoning: undefined,
                  },
                },
              },
            ],
          }),
        };
      },
    });
    const fallbackFactory = vi.fn(() =>
      createModel("Must not run.", "google.generative-ai", "gemini-fallback-test"),
    );
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Find restaurants." }],
      confirmationStore: new InMemoryConfirmationStore(),
      model: primaryModel,
      fallbackModel: fallbackFactory,
      createClient: async () => client as unknown as MCPClient,
    });

    expect(turn.kind).toBe("stream");
    if (turn.kind !== "stream") return;
    for await (const part of turn.stream) void part;

    expect(client.searchRestaurants).toHaveBeenCalledOnce();
    expect(await turn.fallbackBeforeOutput?.()).toBeUndefined();
    expect(fallbackFactory).not.toHaveBeenCalled();
    await turn.close();
  });

  it("does not fall back after assistant text has started", async () => {
    const client = createFakeClient();
    const fallbackFactory = vi.fn(() =>
      createModel("Must not run.", "google.generative-ai", "gemini-fallback-test"),
    );
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Hello!" }],
      confirmationStore: new InMemoryConfirmationStore(),
      model: createModel(
        "Primary text.",
        "google.generative-ai",
        "gemini-primary-test",
      ),
      fallbackModel: fallbackFactory,
      createClient: async () => client as unknown as MCPClient,
    });

    expect(turn.kind).toBe("stream");
    if (turn.kind !== "stream") return;
    for await (const part of turn.stream) void part;

    expect(
      await turn.fallbackBeforeOutput?.(createProviderError(503)),
    ).toBeUndefined();
    expect(fallbackFactory).not.toHaveBeenCalled();
    await turn.close();
  });

  it("does not fall back after the allergen restriction update starts", async () => {
    const client = createFakeClient();
    const fallbackFactory = vi.fn(() =>
      createModel("Must not run.", "google.generative-ai", "gemini-fallback-test"),
    );
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Find dairy-free food." }],
      confirmationStore: new InMemoryConfirmationStore(),
      model: createFailingGoogleModel(503, "gemini-primary-test"),
      fallbackModel: fallbackFactory,
      chatAllergens: ["dairy"],
      createClient: async () => client as unknown as MCPClient,
    });

    expect(turn.kind).toBe("stream");
    if (turn.kind !== "stream") return;
    for await (const part of turn.stream) void part;

    expect(client.addToCart).toHaveBeenCalledOnce();
    expect(await turn.fallbackBeforeOutput?.()).toBeUndefined();
    expect(fallbackFactory).not.toHaveBeenCalled();
    await turn.close();
  });

  it("reports missing live provider configuration without exposing values", () => {
    vi.stubEnv("LLM_API_KEY", "");
    vi.stubEnv("LLM_MODEL", "");

    expect(() => createLanguageModel()).toThrow(
      "The language model is not configured.",
    );
  });

  it("keeps a pending preview when a response contains extra words", async () => {
    const store = new InMemoryConfirmationStore();
    await store.set(preview);
    const client = createFakeClient();
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "yes, but make it two" }],
      confirmationStore: store,
      model: createModel("I can update the quantity."),
      createClient: async () => client as unknown as MCPClient,
    });

    expect(turn.kind).toBe("stream");
    expect(await store.get()).toEqual(preview);
    if (turn.kind === "stream") {
      for await (const part of turn.stream) void part;
      await turn.close();
    }
  });

  it("routes an exact pending-preview confirmation away from the model", async () => {
    const store = new InMemoryConfirmationStore();
    await store.set(preview);
    const createClient = vi.fn();
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Yes please" }],
      confirmationStore: store,
      model: createModel("This must not run."),
      createClient,
    });

    expect(turn).toEqual({
      kind: "confirmation-required",
      decision: { kind: "confirm" },
    });
    expect(createClient).not.toHaveBeenCalled();
  });

  it.each([
    "yes",
    "y",
    "yes please",
    "confirm",
    "confirmed",
    "go ahead",
    "place order",
    "haan",
    "ha",
  ])("handles the standalone confirmation phrase %s", async (phrase) => {
    const store = new InMemoryConfirmationStore();
    await store.set(preview);
    const events: string[] = [];
    const confirm = vi.fn(async () => ({
      message: "Order placed.",
      pendingPreview: null,
      orderPlaced: { orderId: "order-1", status: "PLACED" },
    }));
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: `  ${phrase.toUpperCase()}  ` }],
      confirmationStore: store,
      model: createModel("This model must not run."),
      onEvent: (event) => events.push(event.type),
      orderActions: {
        preview: vi.fn(),
        confirm,
      },
    });

    expect(turn).toMatchObject({
      kind: "handled",
      message: "Order placed.",
      toolCallCount: 0,
    });
    expect(confirm).toHaveBeenCalledWith("confirm");
    expect(await store.get()).toBeNull();
    expect(events).toEqual(["text", "order-placed"]);
  });

  it.each([
    "yes but make it two",
    "yes, but change the quantity",
  ])("does not treat an edited confirmation as consent: %s", async (text) => {
    const store = new InMemoryConfirmationStore();
    await store.set(preview);
    const confirm = vi.fn();
    const client = createFakeClient();
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: text }],
      confirmationStore: store,
      model: createModel("I can update the cart first."),
      createClient: async () => client as unknown as MCPClient,
      orderActions: {
        preview: vi.fn(),
        confirm,
      },
    });

    expect(turn.kind).toBe("stream");
    expect(confirm).not.toHaveBeenCalled();
    expect(await store.get()).toEqual(preview);
    if (turn.kind === "stream") {
      for await (const part of turn.stream) void part;
      await turn.close();
    }
  });

  it("emits a preview lifecycle event through the typed handler", async () => {
    const store = new InMemoryConfirmationStore();
    const events: string[] = [];
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "Please preview my order." }],
      confirmationStore: store,
      model: createModel("This model must not run."),
      onEvent: (event) => events.push(event.type),
      orderActions: {
        preview: async () => ({
          message: "Preview ready.",
          preview,
          pendingPreview: preview,
        }),
        confirm: vi.fn(),
      },
    });

    expect(turn).toMatchObject({ kind: "handled", message: "Preview ready." });
    expect(await store.get()).toEqual(preview);
    expect(events).toEqual(["text", "preview"]);
  });

  it.each([
    "Do not place an order.",
    "I don't want to place an order.",
    "Explain how ordering works.",
    "Can you help me understand vegetarian food ordering?",
    "Do not add anything to my cart or place an order.",
    "Hello, can you introduce yourself?",
    "How does vegetarian ordering work?",
  ])("uses the model path instead of previewing for: %s", async (text) => {
    const store = new InMemoryConfirmationStore();
    const client = createFakeClient();
    const model = vi.fn(() => createModel("I can explain how ordering works."));
    const previewOrder = vi.fn();
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: text }],
      confirmationStore: store,
      model,
      createClient: async () => client as unknown as MCPClient,
      orderActions: {
        preview: previewOrder,
        confirm: vi.fn(),
      },
    });

    expect(turn.kind).toBe("stream");
    expect(previewOrder).not.toHaveBeenCalled();
    expect(model).toHaveBeenCalledOnce();
    expect(client.tools).toHaveBeenCalledOnce();
    if (turn.kind === "stream") {
      for await (const part of turn.stream) void part;
      await turn.close();
    }
  });

  it.each(["yes", "confirm", "go ahead"])(
    "requires the exact separate acknowledgement before high-value placement after %s",
    async (text) => {
      const store = new InMemoryConfirmationStore();
      await store.set({ ...preview, highValue: true, stage: "high_value_ack" });
      const confirm = vi.fn();
      const turn = await runAgentTurn({
        accessToken: "test-session",
        messages: [{ role: "user", content: text }],
        confirmationStore: store,
        model: createModel("This model must not run."),
        orderActions: {
          preview: vi.fn(),
          confirm,
        },
      });

      expect(turn).toEqual({
        kind: "confirmation-required",
        decision: { kind: "high_value_ack_required" },
      });
      expect(confirm).not.toHaveBeenCalled();
    },
  );

  it("does not let the acknowledgement phrase skip initial high-value confirmation", async () => {
    const store = new InMemoryConfirmationStore();
    const highValuePreview = {
      ...preview,
      highValue: true,
      stage: "confirm" as const,
    };
    await store.set(highValuePreview);
    const confirm = vi.fn();
    const client = createFakeClient();
    const events: string[] = [];
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [
        { role: "user", content: "I acknowledge the high-value order" },
      ],
      confirmationStore: store,
      model: createModel("I can explain the checkout flow."),
      createClient: async () => client as unknown as MCPClient,
      onEvent: (event) => events.push(event.type),
      orderActions: {
        preview: vi.fn(),
        confirm,
      },
    });

    expect(turn.kind).toBe("stream");
    expect(confirm).not.toHaveBeenCalled();
    expect(await store.get()).toEqual(highValuePreview);
    expect(events).not.toContain("order-placed");
    if (turn.kind === "stream") {
      for await (const part of turn.stream) void part;
      await turn.close();
    }
  });

  it("accepts only the exact high-value acknowledgement phrase", async () => {
    const store = new InMemoryConfirmationStore();
    await store.set({ ...preview, highValue: true, stage: "high_value_ack" });
    const confirm = vi.fn(async () => ({
      message: "Order placed.",
      pendingPreview: null,
      orderPlaced: { orderId: "order-1", status: "PLACED" },
    }));
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [
        { role: "user", content: "I acknowledge the high-value order" },
      ],
      confirmationStore: store,
      model: createModel("This model must not run."),
      orderActions: {
        preview: vi.fn(),
        confirm,
      },
    });

    expect(turn).toMatchObject({ kind: "handled", message: "Order placed." });
    expect(confirm).toHaveBeenCalledWith("acknowledge_high_value");
  });
});
