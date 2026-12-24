import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { POST as login } from "@/app/api/auth/login/route";
import { POST as quickStart } from "@/app/api/eval/token/route";
import { GET as getCart } from "@/app/api/cart/route";
import { POST as addCartItem } from "@/app/api/cart/items/route";
import { GET as getOrder } from "@/app/api/orders/[orderId]/route";
import { POST as cancelOrder } from "@/app/api/orders/[orderId]/cancel/route";
import { GET as getOrders } from "@/app/api/orders/route";
import { GET as getRestaurants } from "@/app/api/restaurants/route";
import { SESSION_COOKIE } from "@/lib/server/backend-proxy";
import {
  isUuid,
  validateCartItem,
  validateQuantityUpdate,
} from "@/lib/server/validation";

function request(
  path: string,
  options: {
    method?: string;
    origin?: string;
    body?: unknown;
    cookie?: string;
  } = {},
) {
  const headers = new Headers();
  if (options.origin !== undefined) {
    headers.set("origin", options.origin);
  }
  if (options.body !== undefined) {
    headers.set("content-type", "application/json");
  }
  if (options.cookie) {
    headers.set("cookie", options.cookie);
  }
  return new NextRequest(`http://localhost:3000${path}`, {
    method: options.method ?? "GET",
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
}

describe("same-origin backend routes", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("rejects missing and untrusted origins before reading or forwarding a mutation", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const body = { email: "person@example.com", password: "password123" };

    const missingOrigin = await login(request("/api/auth/login", {
      method: "POST",
      body,
    }));
    const untrustedOrigin = await login(request("/api/auth/login", {
      method: "POST",
      origin: "https://attacker.example",
      body,
    }));

    expect(missingOrigin.status).toBe(403);
    expect(untrustedOrigin.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("fails closed and logs safe diagnostics when quick-start has no configured app origin", async () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("APP_ORIGIN", "");
    const fetchMock = vi.fn();
    const diagnosticLog = vi.spyOn(console, "info").mockImplementation(() => {});
    vi.stubGlobal("fetch", fetchMock);

    const response = await quickStart(
      request("/api/eval/token", {
        method: "POST",
        origin: "http://localhost:3000",
        body: {
          diet: "veg",
          allergens: [],
          city: "Pune",
          budget: 500,
        },
      }),
    );

    expect(response.status).toBe(403);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(diagnosticLog).toHaveBeenCalledWith("[origin-validation]", {
      requestOrigin: "http://localhost:3000",
      appOrigin: "<missing>",
      allowed: false,
    });
  });

  it("sets an HttpOnly session cookie without disclosing the token in JSON", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json({ access_token: "secret-token", expires_in: 3600 }),
      ),
    );

    const response = await login(
      request("/api/auth/login", {
        method: "POST",
        origin: "http://localhost:3000",
        body: { email: "person@example.com", password: "password123" },
      }),
    );

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ ok: true });
    const cookie = response.cookies.get(SESSION_COOKIE);
    expect(cookie?.value).toBe("secret-token");
    expect(cookie?.httpOnly).toBe(true);
    expect(cookie?.sameSite).toBe("lax");
    expect(cookie?.path).toBe("/");
  });

  it.each(["http://localhost:3000", "http://127.0.0.1:3000"])(
    "allows the configured local quick-start origin %s",
    async (origin) => {
      vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
      vi.stubEnv("BACKEND_URL", "http://backend.test");
      vi.stubGlobal(
        "fetch",
        vi.fn().mockResolvedValue(
          Response.json({ access_token: "quick-start-token", expires_in: 3600 }),
        ),
      );

      const response = await quickStart(
        request("/api/eval/token", {
          method: "POST",
          origin,
          body: {
            diet: "veg",
            allergens: [],
            city: "Pune",
            budget: 500,
          },
        }),
      );

      expect(response.status).toBe(200);
      expect(response.cookies.get(SESSION_COOKIE)?.value).toBe(
        "quick-start-token",
      );
    },
  );

  it("keeps production origin validation exact for loopback hosts", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ access_token: "quick-start-token", expires_in: 3600 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const exactOriginResponse = await quickStart(
      request("/api/eval/token", {
        method: "POST",
        origin: "http://localhost:3000",
        body: {
          diet: "veg",
          allergens: [],
          city: "Pune",
          budget: 500,
        },
      }),
    );
    const aliasOriginResponse = await quickStart(
      request("/api/eval/token", {
        method: "POST",
        origin: "http://127.0.0.1:3000",
        body: {
          diet: "veg",
          allergens: [],
          city: "Pune",
          budget: 500,
        },
      }),
    );

    expect(exactOriginResponse.status).toBe(200);
    expect(aliasOriginResponse.status).toBe(403);
    expect(await aliasOriginResponse.json()).toEqual({
      detail: "Request origin is not allowed.",
    });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("requires authentication on private GET routes without an Origin header", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const response = await getCart(request("/api/cart"));

    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("allows public GET requests without Origin and does not forward a mutation", async () => {
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    const fetchMock = vi.fn().mockResolvedValue(Response.json({ items: [] }));
    vi.stubGlobal("fetch", fetchMock);

    const response = await getRestaurants(
      request("/api/restaurants?city=Pune"),
    );

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledOnce();
    const [url, options] = fetchMock.mock.calls[0] as [
      URL,
      RequestInit,
    ];
    expect(url.search).toBe("?city=Pune");
    expect(options.method).toBe("GET");
    expect(options.body).toBeUndefined();
    expect(new Headers(options.headers).has("authorization")).toBe(false);
  });

  it("does not relay backend 5xx details to the browser", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json({ detail: "internal traceback and secrets" }, { status: 500 }),
      ),
    );

    const response = await login(
      request("/api/auth/login", {
        method: "POST",
        origin: "http://localhost:3000",
        body: { email: "person@example.com", password: "password123" },
      }),
    );
    const payload = await response.json();

    expect(response.status).toBe(502);
    expect(JSON.stringify(payload)).not.toContain("internal traceback");
  });

  it("validates cart updates and rejects client-supplied ownership fields", () => {
    expect(validateCartItem({ dish_id: "dish-1", quantity: 1 })).toBeNull();
    expect(
      validateCartItem({
        mode: "set",
        quantity: 0,
        exclude_allergens: ["peanut"],
      }),
    ).toBeNull();
    expect(validateCartItem({ dish_id: "", quantity: 1 })).not.toBeNull();
    expect(
      validateCartItem({
        dish_id: "dish-1",
        quantity: 1,
        user_id: "another-user",
      }),
    ).not.toBeNull();
    expect(validateQuantityUpdate({ quantity: 99 })).toBeNull();
    expect(validateQuantityUpdate({ quantity: 0 })).not.toBeNull();
    expect(validateQuantityUpdate({ quantity: 1, user_id: "another-user" })).not.toBeNull();
  });

  it("validates UUID route identifiers", () => {
    expect(isUuid("00000000-0000-4000-8000-000000000001")).toBe(true);
    expect(isUuid("../../other-user")).toBe(false);
  });

  it("rejects client ownership fields before forwarding cart mutations", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const response = await addCartItem(
      request("/api/cart/items", {
        method: "POST",
        origin: "http://localhost:3000",
        cookie: `${SESSION_COOKIE}=session-token`,
        body: {
          dish_id: "dish-1",
          quantity: 1,
          user_id: "another-user",
        },
      }),
    );

    expect(response.status).toBe(422);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("uses the session bearer token for order history and cancellation", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    vi.stubEnv("BACKEND_URL", "http://backend.test");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ items: [], total: 0, offset: 0, limit: 20 }))
      .mockResolvedValueOnce(
        Response.json(
          { id: "00000000-0000-4000-8000-000000000001", status: "CANCELLED" },
          { status: 200 },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const history = await getOrders(
      request("/api/orders", {
        cookie: `${SESSION_COOKIE}=session-token`,
      }),
    );
    const cancelled = await cancelOrder(
      request("/api/orders/00000000-0000-4000-8000-000000000001/cancel", {
        method: "POST",
        origin: "http://localhost:3000",
        cookie: `${SESSION_COOKIE}=session-token`,
      }),
      {
        params: Promise.resolve({
          orderId: "00000000-0000-4000-8000-000000000001",
        }),
      },
    );

    expect(history.status).toBe(200);
    expect(cancelled.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    for (const [url, options] of fetchMock.mock.calls as [URL, RequestInit][]) {
      expect(new Headers(options.headers).get("authorization")).toBe(
        "Bearer session-token",
      );
      expect(String(url)).not.toContain("user_id");
    }
  });

  it("rejects invalid order IDs before proxying order reads or cancellation", async () => {
    vi.stubEnv("APP_ORIGIN", "http://localhost:3000");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const sessionCookie = `${SESSION_COOKIE}=session-token`;

    const read = await getOrder(
      request("/api/orders/not-an-id", { cookie: sessionCookie }),
      { params: Promise.resolve({ orderId: "not-an-id" }) },
    );
    const cancel = await cancelOrder(
      request("/api/orders/not-an-id/cancel", {
        method: "POST",
        origin: "http://localhost:3000",
        cookie: sessionCookie,
      }),
      { params: Promise.resolve({ orderId: "not-an-id" }) },
    );

    expect(read.status).toBe(422);
    expect(cancel.status).toBe(422);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
