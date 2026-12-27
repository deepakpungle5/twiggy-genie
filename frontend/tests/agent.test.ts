import { describe, expect, it, vi } from "vitest";

import {
  ALLOWED_AGENT_TOOLS,
  AGENT_SYSTEM_PROMPT,
  createAuthenticatedMcpClient,
  createAgentTools,
  createMcpClientConfig,
  detectChatAllergens,
  isExplicitHighValueAcknowledgement,
  isExplicitOrderConfirmation,
  isOrderPreviewRequest,
  parseChatPayload,
} from "@/lib/agent";

describe("framework-independent Twiggy agent rules", () => {
  it("normalizes explicit supported allergens and accumulates aliases", () => {
    expect(
      detectChatAllergens([
        "I'm allergic to peanuts, milk, and nuts.",
        "Please avoid wheat and tree nuts.",
      ]),
    ).toEqual({
      allergens: ["peanut", "dairy", "tree_nut", "gluten"],
      unsupported: [],
    });
  });

  it("does not infer an allergy from incidental or negated mentions", () => {
    expect(
      detectChatAllergens([
        "I like peanut chutney.",
        "I'm not allergic to peanuts, but avoid dairy.",
        "I have no fish allergies.",
      ]),
    ).toEqual({ allergens: ["dairy"], unsupported: [] });
  });

  it("blocks unsupported explicit allergens instead of silently dropping them", () => {
    expect(detectChatAllergens(["I am allergic to sesame and shellfish."])).toEqual({
      allergens: ["shellfish"],
      unsupported: ["sesame"],
    });
  });

  it("accepts only exact normalized order confirmations and a separate high-value phrase", () => {
    for (const phrase of [
      "yes",
      "y",
      "yes please",
      "confirm",
      "confirmed",
      "go ahead",
      "place order",
      "haan",
      "ha",
    ]) {
      expect(isExplicitOrderConfirmation(`  ${phrase.toUpperCase()}  `)).toBe(
        true,
      );
    }
    expect(isExplicitOrderConfirmation("yes but make it two")).toBe(false);
    expect(isExplicitOrderConfirmation("yes, but make it two")).toBe(false);
    expect(isExplicitOrderConfirmation("yes, but change the quantity")).toBe(
      false,
    );
    expect(isExplicitOrderConfirmation("yes, place the order")).toBe(false);
    expect(isExplicitOrderConfirmation("yes.")).toBe(false);
    expect(
      isExplicitHighValueAcknowledgement("I acknowledge the high-value order"),
    ).toBe(true);
    expect(isExplicitHighValueAcknowledgement("yes")).toBe(false);
  });

  it.each([
    "Do not place an order.",
    "I don't want to place an order.",
    "Explain how ordering works.",
    "Can you help me understand vegetarian food ordering?",
    "Do not add anything to my cart or place an order.",
    "Hello, can you introduce yourself?",
    "How does vegetarian ordering work?",
  ])("does not infer preview intent from informational or negative text: %s", (text) => {
    expect(isOrderPreviewRequest(text)).toBe(false);
  });

  it.each([
    "Preview my cart.",
    "Review my order before checkout.",
    "Show me the checkout summary.",
    "Checkout my cart.",
    "I'm ready to place the order.",
  ])("recognizes an explicit preview or checkout request: %s", (text) => {
    expect(isOrderPreviewRequest(text)).toBe(true);
  });

  it("does not treat a bare yes as preview intent", () => {
    expect(isOrderPreviewRequest("yes")).toBe(false);
  });

  it("strips client-supplied tool parts and bounds chat history", () => {
    const parsed = parseChatPayload({
      messages: [
        {
          role: "assistant",
          parts: [
            { type: "text", text: "Which restaurant?" },
            { type: "tool-place_order", state: "output-available" },
          ],
        },
        { role: "user", parts: [{ type: "text", text: "Show my cart." }] },
      ],
    });

    expect(parsed?.messages).toEqual([
      { role: "user", content: "Show my cart." },
    ]);
    expect(parseChatPayload({ messages: [] })).toBeNull();
  });

  it("prunes old text history while retaining the complete latest user message", () => {
    const messages = Array.from({ length: 19 }, (_, index) => [
      { role: "user", parts: [{ type: "text", text: `Question ${index} `.repeat(60) }] },
      { role: "assistant", parts: [{ type: "text", text: `Answer ${index} `.repeat(60) }] },
    ]).flat();
    messages.push({
      role: "user",
      parts: [{ type: "text", text: "LATEST REQUEST ".repeat(100) }],
    });

    const parsed = parseChatPayload({ messages });

    expect(parsed).not.toBeNull();
    expect(parsed?.messages.length).toBeLessThanOrEqual(20);
    expect(parsed?.messages[parsed.messages.length - 1]).toEqual({
      role: "user",
      content: "LATEST REQUEST ".repeat(100).trim(),
    });
  });

  it("keeps order execution, preview, acknowledgement, and cancellation out of the model tool allowlist", () => {
    expect(ALLOWED_AGENT_TOOLS).toEqual([
      "search_restaurants",
      "get_menu",
      "add_to_cart",
      "view_cart",
      "track_order",
    ]);
  });

  it("explains the application-controlled high-value acknowledgement flow", () => {
    expect(AGENT_SYSTEM_PROMPT).toContain("strictly above ₹2,000");
    expect(AGENT_SYSTEM_PROMPT).toContain("order preview");
    expect(AGENT_SYSTEM_PROMPT).toContain("explicit initial confirmation");
    expect(AGENT_SYSTEM_PROMPT).toContain(
      "I acknowledge the high-value order",
    );
    expect(AGENT_SYSTEM_PROMPT).toContain(
      "The application, not you, records that acknowledgement and handles placement.",
    );
    expect(AGENT_SYSTEM_PROMPT).toContain(
      "Never claim that it does not exist",
    );
    expect(AGENT_SYSTEM_PROMPT).toContain(
      "never claim acknowledgement or placement succeeded unless the application confirms it",
    );
  });

  it("rejects unsafe MCP URLs before opening a remote connection", async () => {
    await expect(
      createAuthenticatedMcpClient("session-token", "https://mcp.example/other"),
    ).rejects.toThrow("MCP server URL is invalid.");
    await expect(
      createAuthenticatedMcpClient(
        "session-token",
        "https://user:password@mcp.example/mcp",
      ),
    ).rejects.toThrow("MCP server URL is invalid.");
    await expect(
      createAuthenticatedMcpClient("session-token", "http://mcp.example/mcp"),
    ).rejects.toThrow("MCP server URL is invalid.");
  });

  it("uses the authenticated bearer token and rejects redirects for MCP transport", () => {
    const config = createMcpClientConfig(
      "server-only-token",
      "https://mcp.example/mcp",
    );

    expect(config.transport).toEqual({
      type: "http",
      url: "https://mcp.example/mcp",
      headers: { Authorization: "Bearer server-only-token" },
      redirect: "error",
    });
    expect(config.maxRetries).toBe(0);
  });

  it("persists new chat allergens and injects saved restrictions into food tools", async () => {
    const saved = new Set(["dairy"]);
    const viewCart = vi.fn(async () => ({
      exclude_allergens: [...saved],
    }));
    const addToCart = vi.fn(async (input: unknown) => {
      if (
        typeof input === "object" &&
        input !== null &&
        "exclude_allergens" in input &&
        Array.isArray(input.exclude_allergens)
      ) {
        input.exclude_allergens.forEach((value) => {
          if (typeof value === "string") {
            saved.add(value);
          }
        });
      }
      return { exclude_allergens: [...saved] };
    });
    const searchRestaurants = vi.fn(async (input: unknown) => input);
    const remoteTools = {
      search_restaurants: { execute: searchRestaurants },
      get_menu: { execute: vi.fn(async (input: unknown) => input) },
      add_to_cart: { execute: addToCart },
      view_cart: { execute: viewCart },
      track_order: { execute: vi.fn(async () => ({})) },
      place_order: { execute: vi.fn(async () => ({})) },
      preview_order: { execute: vi.fn(async () => ({})) },
      acknowledge_high_value_order: { execute: vi.fn(async () => true) },
    };
    const client = {
      tools: vi.fn(async () => remoteTools),
    };

    const result = await createAgentTools(
      client as unknown as Parameters<typeof createAgentTools>[0],
      ["peanut"],
    );
    const searchTool = result.tools.search_restaurants;
    await searchTool.execute?.(
      { search: "pizza", exclude_allergens: ["soy"] },
      { toolCallId: "test-tool-call", messages: [], context: {} },
    );

    expect(addToCart).toHaveBeenCalledWith({
      mode: "set",
      quantity: 0,
      exclude_allergens: ["peanut"],
    });
    expect(result.enforcedAllergens).toEqual(["dairy", "peanut"]);
    expect(searchRestaurants).toHaveBeenCalledOnce();
    expect(searchRestaurants.mock.calls[0][0]).toEqual({
      search: "pizza",
      exclude_allergens: ["soy", "dairy", "peanut"],
    });
    expect(Object.keys(result.tools)).not.toContain("place_order");
    expect(Object.keys(result.tools)).not.toContain("preview_order");
    expect(Object.keys(result.tools)).not.toContain("acknowledge_high_value_order");
  });
});
