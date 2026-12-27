import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { POST as confirmOrder } from "@/app/api/orders/confirm/route";
import {
  DELETE as dismissPreview,
  POST as previewOrder,
} from "@/app/api/orders/preview/route";
import {
  PENDING_ORDER_COOKIE,
  readPendingOrderConfirmation,
} from "@/lib/server/order-confirmation";

const accessToken = "user-jwt-secret";
const confirmationId = "preview-confirmation-secret-with-more-than-32-chars";

function request(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    origin?: string;
    session?: string;
    pending?: string;
  } = {},
) {
  const headers = new Headers();
  if (options.origin !== undefined) {
    headers.set("origin", options.origin);
  }
  if (options.session) {
    const pending = options.pending
      ? `; ${PENDING_ORDER_COOKIE}=${options.pending}`
      : "";
    headers.set("cookie", `twiggy_session=${options.session}${pending}`);
  }
  if (options.body !== undefined) {
    headers.set("content-type", "application/json");
  }
  return new NextRequest(`http://localhost:3000${path}`, {
    method: options.method ?? "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
}

function previewPayload(highValue = false): Record<string, unknown> {
  const amount = highValue ? "2100.00" : "45.00";
  return {
    confirmation_id: confirmationId,
    expires_at: new Date(Date.now() + 4 * 60_000).toISOString(),
    restaurant_id: "00000000-0000-4000-8000-000000000001",
    subtotal: amount,
    delivery_fee: "0.00",
    total_amount: amount,
    delivery_eta_minutes: 30,
    items: [
      {
        dish_id: "00000000-0000-4000-8000-000000000003",
        dish_name: "Paneer curry",
        quantity: 1,
        unit_price: amount,
        line_total: amount,
      },
    ],
    high_value: highValue,
    over_budget: false,
  };
}

function configure() {
  vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
  vi.stubEnv("BACKEND_URL", "http://backend.test");
  vi.stubEnv("CONFIRMATION_SECRET", "test-secret-with-more-than-thirty-two-characters");
}

describe("server-held order confirmation", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("dismisses only the pending preview cookie without placing or cancelling an order", async () => {
    configure();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const response = await dismissPreview(
      request("/api/orders/preview", {
        method: "DELETE",
        origin: "http://localhost:3000",
        session: accessToken,
        pending: "opaque-pending-cookie",
      }),
    );

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ dismissed: true });
    expect(response.cookies.get(PENDING_ORDER_COOKIE)?.maxAge).toBe(0);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("keeps the backend confirmation ID out of the preview response and confirms from an encrypted cookie", async () => {
    configure();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(Response.json(previewPayload()))
      .mockResolvedValueOnce(
        Response.json({ blocked: false, unsupported_allergens: [] }),
      )
      .mockResolvedValueOnce(
        Response.json(
          {
            id: "00000000-0000-4000-8000-000000000002",
            status: "PLACED",
          },
          { status: 201 },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const preview = await previewOrder(
      request("/api/orders/preview", {
        method: "POST",
        origin: "http://localhost:3000",
        session: accessToken,
      }),
    );
    const previewJson = await preview.json();
    const pendingCookie = preview.cookies.get(PENDING_ORDER_COOKIE);

    expect(preview.status).toBe(200);
    expect(previewJson.confirmation_id).toBeUndefined();
    expect(JSON.stringify(previewJson)).not.toContain(confirmationId);
    expect(pendingCookie?.httpOnly).toBe(true);
    expect(pendingCookie?.sameSite).toBe("strict");
    expect(pendingCookie?.path).toBe("/api");
    expect(pendingCookie?.value).not.toContain(confirmationId);
    expect(
      readPendingOrderConfirmation(
        request("/api/chat", {
          session: accessToken,
          pending: pendingCookie?.value,
        }),
      )?.confirmationId,
    ).toBe(confirmationId);

    const confirmation = await confirmOrder(
      request("/api/orders/confirm", {
        method: "POST",
        origin: "http://localhost:3000",
        session: accessToken,
        pending: pendingCookie?.value,
        body: { action: "confirm" },
      }),
    );

    expect(confirmation.status).toBe(201);
    expect(confirmation.cookies.get(PENDING_ORDER_COOKIE)?.maxAge).toBe(0);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const [url, options] = fetchMock.mock.calls[2] as [URL, RequestInit];
    expect(url.pathname).toBe("/api/orders");
    expect(options.headers && new Headers(options.headers).get("authorization")).toBe(
      `Bearer ${accessToken}`,
    );
    expect(JSON.parse(String(options.body))).toEqual({
      confirmation_id: confirmationId,
    });
  });

  it.each([
    "malformed item",
    "empty items",
    "inconsistent line total",
    "inconsistent totals",
  ])(
    "does not save confirmation state for a preview with %s",
    async (problem) => {
      configure();
      const payload = previewPayload();
      if (problem === "malformed item") {
        payload.items = [
          {
            dish_name: "Paneer curry",
            quantity: 1,
            unit_price: "45.00",
            line_total: "45.00",
          },
        ];
      } else if (problem === "empty items") {
        payload.items = [];
      } else if (problem === "inconsistent line total") {
        payload.items = [
          {
            dish_id: "00000000-0000-4000-8000-000000000003",
            dish_name: "Paneer curry",
            quantity: 1,
            unit_price: "45.00",
            line_total: "44.00",
          },
        ];
      } else {
        payload.subtotal = "46.00";
      }
      const fetchMock = vi.fn().mockResolvedValue(Response.json(payload));
      vi.stubGlobal("fetch", fetchMock);

      const response = await previewOrder(
        request("/api/orders/preview", {
          method: "POST",
          origin: "http://localhost:3000",
          session: accessToken,
        }),
      );

      expect(response.status).toBe(502);
      expect(await response.json()).toEqual({
        detail: "Order preview service returned an invalid response.",
      });
      expect(response.cookies.get(PENDING_ORDER_COOKIE)).toBeUndefined();
      expect(fetchMock).toHaveBeenCalledOnce();
    },
  );

  it("requires a separate high-value acknowledgement and binds the cookie to the session", async () => {
    configure();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(Response.json(previewPayload(true)))
      .mockResolvedValueOnce(
        Response.json({ blocked: false, unsupported_allergens: [] }),
      )
      .mockResolvedValueOnce(
        Response.json({ blocked: false, unsupported_allergens: [] }),
      )
      .mockResolvedValueOnce(Response.json({ acknowledged: true }))
      .mockResolvedValueOnce(
        Response.json({ id: "order-id", status: "PLACED" }, { status: 201 }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const preview = await previewOrder(
      request("/api/orders/preview", {
        method: "POST",
        origin: "http://localhost:3000",
        session: accessToken,
      }),
    );
    const pendingCookie = preview.cookies.get(PENDING_ORDER_COOKIE)?.value;

    const wrongSession = await confirmOrder(
      request("/api/orders/confirm", {
        method: "POST",
        origin: "http://localhost:3000",
        session: "different-user-token",
        pending: pendingCookie,
        body: { action: "confirm" },
      }),
    );
    expect(wrongSession.status).toBe(409);
    expect(fetchMock).toHaveBeenCalledOnce();

    const firstConfirmation = await confirmOrder(
      request("/api/orders/confirm", {
        method: "POST",
        origin: "http://localhost:3000",
        session: accessToken,
        pending: pendingCookie,
        body: { action: "confirm" },
      }),
    );
    expect(firstConfirmation.status).toBe(202);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(
      firstConfirmation.cookies.get(PENDING_ORDER_COOKIE)?.value,
    ).not.toBe(pendingCookie);

    const updatedCookie =
      firstConfirmation.cookies.get(PENDING_ORDER_COOKIE)?.value;
    const placeOrder = await confirmOrder(
      request("/api/orders/confirm", {
        method: "POST",
        origin: "http://localhost:3000",
        session: accessToken,
        pending: updatedCookie,
        body: { action: "acknowledge_high_value" },
      }),
    );

    expect(placeOrder.status).toBe(201);
    expect(fetchMock).toHaveBeenCalledTimes(5);
    const [ackUrl, ackOptions] = fetchMock.mock.calls[3] as [URL, RequestInit];
    expect(ackUrl.pathname).toBe("/api/orders/acknowledge-high-value");
    expect(JSON.parse(String(ackOptions.body))).toEqual({
      confirmation_id: confirmationId,
    });
    const [, options] = fetchMock.mock.calls[4] as [URL, RequestInit];
    expect(JSON.parse(String(options.body))).toEqual({
      confirmation_id: confirmationId,
    });
  });

  it("rejects mutations with an invalid Origin before parsing or forwarding", async () => {
    configure();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const response = await confirmOrder(
      request("/api/orders/confirm", {
        method: "POST",
        origin: "https://attacker.example",
        session: accessToken,
      }),
    );

    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
