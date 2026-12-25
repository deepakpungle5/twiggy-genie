import { jsonSchema } from "ai";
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

function createModel(text: string) {
  return new MockLanguageModelV4({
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
  const client = {
    tools: vi.fn(async () => ({
      search_restaurants: tool(async () => ({})),
      get_menu: tool(async () => ({})),
      add_to_cart: tool(async () => ({})),
      view_cart: tool(async () => ({ exclude_allergens: [] })),
      track_order: tool(async () => ({})),
      place_order: tool(async () => ({})),
      preview_order: tool(async () => ({})),
      cancel_order: tool(async () => ({})),
    })),
    close: vi.fn(async () => {}),
  };
  return client;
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

  it("requires the exact separate acknowledgement before high-value placement", async () => {
    const store = new InMemoryConfirmationStore();
    await store.set({ ...preview, highValue: true, stage: "high_value_ack" });
    const confirm = vi.fn();
    const turn = await runAgentTurn({
      accessToken: "test-session",
      messages: [{ role: "user", content: "confirm" }],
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
