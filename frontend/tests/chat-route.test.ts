import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { POST as chat } from "@/app/api/chat/route";
import { POST as previewOrder } from "@/app/api/orders/preview/route";
import { PENDING_ORDER_COOKIE } from "@/lib/server/order-confirmation";

const session = "valid-session-token";
const confirmationId = "chat-preview-confirmation-secret-with-more-than-32-chars";

function request(
  path = "/api/chat",
  options: {
    origin?: string;
    body?: unknown;
    pending?: string;
  } = {},
) {
  const headers = new Headers({
    cookie: `twiggy_session=${session}${
      options.pending ? `; ${PENDING_ORDER_COOKIE}=${options.pending}` : ""
    }`,
    "content-type": "application/json",
  });
  if (options.origin !== undefined) {
    headers.set("origin", options.origin);
  }
  return new NextRequest(`http://localhost:3000${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(options.body ?? {
      messages: [
        { role: "user", parts: [{ type: "text", text: "Find dinner." }] },
      ],
    }),
  });
}

describe("authenticated chat route", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("rejects an untrusted Origin before accessing the model or MCP server", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const response = await chat(
      request("/api/chat", { origin: "https://attacker.example" }),
    );

    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("returns an explicit 503 when model configuration is absent", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    vi.stubEnv("LLM_API_KEY", "");
    vi.stubEnv("LLM_MODEL", "");
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ blocked: false, unsupported_allergens: [] }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await chat(
      request("/api/chat", { origin: "http://localhost:3000" }),
    );

    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({
      detail: "The language model is not configured.",
    });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("places an order only after a plain yes with a server-held preview", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    vi.stubEnv(
      "CONFIRMATION_SECRET",
      "test-secret-with-more-than-thirty-two-characters",
    );
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({
          confirmation_id: confirmationId,
          expires_at: new Date(Date.now() + 4 * 60_000).toISOString(),
          restaurant_id: "00000000-0000-4000-8000-000000000001",
          subtotal: "45.00",
          delivery_fee: "0.00",
          total_amount: "45.00",
          delivery_eta_minutes: 25,
          items: [],
          high_value: false,
          over_budget: false,
        }),
      )
      .mockResolvedValueOnce(
        Response.json({ blocked: false, unsupported_allergens: [] }),
      )
      .mockResolvedValueOnce(
        Response.json({ blocked: false, unsupported_allergens: [] }),
      )
      .mockResolvedValueOnce(
        Response.json(
          {
            id: "00000000-0000-4000-8000-000000000002",
            status: "PLACED",
            delivery_eta_minutes: 25,
          },
          { status: 201 },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const preview = await previewOrder(
      request("/api/orders/preview", {
        origin: "http://localhost:3000",
      }),
    );
    const pending = preview.cookies.get(PENDING_ORDER_COOKIE)?.value;
    const response = await chat(
      request("/api/chat", {
        origin: "http://localhost:3000",
        pending,
        body: {
          messages: [
            {
              role: "assistant",
              parts: [{ type: "text", text: "Order preview (not placed)." }],
            },
            { role: "user", parts: [{ type: "text", text: "yes" }] },
          ],
        },
      }),
    );
    const streamText = await response.text();

    expect(response.status).toBe(200);
    expect(streamText).toContain("is PLACED");
    expect(streamText).not.toContain(confirmationId);
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(response.headers.get("set-cookie")).toContain("Max-Age=0");
  });

  it("persists unsupported allergens and blocks a pending preview even if history is omitted", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    vi.stubEnv(
      "CONFIRMATION_SECRET",
      "test-secret-with-more-than-thirty-two-characters",
    );
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({
          confirmation_id: confirmationId,
          expires_at: new Date(Date.now() + 4 * 60_000).toISOString(),
          restaurant_id: "00000000-0000-4000-8000-000000000001",
          subtotal: "45.00",
          delivery_fee: "0.00",
          total_amount: "45.00",
          delivery_eta_minutes: 25,
          items: [],
          high_value: false,
          over_budget: false,
        }),
      )
      .mockResolvedValueOnce(
        Response.json({ blocked: false, unsupported_allergens: [] }),
      )
      .mockResolvedValueOnce(
        Response.json({
          blocked: true,
          unsupported_allergens: ["sesame"],
        }),
      )
      .mockResolvedValueOnce(
        Response.json({
          blocked: true,
          unsupported_allergens: ["sesame"],
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const preview = await previewOrder(
      request("/api/orders/preview", {
        origin: "http://localhost:3000",
      }),
    );
    const pending = preview.cookies.get(PENDING_ORDER_COOKIE)?.value;
    const unsafeMessage = await chat(
      request("/api/chat", {
        origin: "http://localhost:3000",
        pending,
        body: {
          messages: [
            {
              role: "user",
              parts: [{ type: "text", text: "I have a sesame allergy." }],
            },
          ],
        },
      }),
    );
    expect(unsafeMessage.status).toBe(200);
    expect(await unsafeMessage.text()).toContain("paused");

    const editedHistory = await chat(
      request("/api/chat", {
        origin: "http://localhost:3000",
        pending,
        body: {
          messages: [{ role: "user", parts: [{ type: "text", text: "yes" }] }],
        },
      }),
    );
    expect(editedHistory.status).toBe(200);
    expect(await editedHistory.text()).toContain("paused");
    expect(
      fetchMock.mock.calls.some(
        ([url]) => new URL(String(url)).pathname === "/api/orders",
      ),
    ).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });
});
