import {
  createCipheriv,
  createDecipheriv,
  createHash,
  randomBytes,
} from "node:crypto";
import { NextRequest, NextResponse } from "next/server";

import {
  csrfError,
  proxyGet,
  proxyJsonPayloadMutation,
  proxyMutation,
  SESSION_COOKIE,
} from "@/lib/server/backend-proxy";
import type {
  ConfirmationStore,
  PendingPreview,
} from "@/lib/agent-runner";
import { isUuid } from "@/lib/server/validation";

export const PENDING_ORDER_COOKIE = "twiggy_order_confirmation";
const COOKIE_PATH = "/api";
const MAX_PENDING_SECONDS = 5 * 60;

export type ConfirmationAction = "confirm" | "acknowledge_high_value";

export type PendingOrderConfirmation = PendingPreview & {
  sessionHash: string;
};

export type EncryptedCookieConfirmationStore = ConfirmationStore & {
  apply(response: NextResponse): void;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function moneyInCents(value: unknown): number | null {
  const serialized =
    typeof value === "string"
      ? value
      : typeof value === "number" && Number.isFinite(value)
        ? String(value)
        : null;
  if (
    serialized === null ||
    !/^(?:0|[1-9]\d*)(?:\.\d{1,2})?$/.test(serialized)
  ) {
    return null;
  }
  const [whole, fraction = ""] = serialized.split(".");
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  return Number.isSafeInteger(cents) ? cents : null;
}

function previewItemsTotalInCents(items: unknown): number | null {
  if (!Array.isArray(items) || items.length === 0) {
    return null;
  }
  let total = 0;
  for (const item of items) {
    if (
      !isRecord(item) ||
      typeof item.dish_id !== "string" ||
      !isUuid(item.dish_id) ||
      typeof item.dish_name !== "string" ||
      item.dish_name.trim().length === 0 ||
      typeof item.quantity !== "number" ||
      !Number.isSafeInteger(item.quantity) ||
      item.quantity <= 0
    ) {
      return null;
    }
    const unitPrice = moneyInCents(item.unit_price);
    const lineTotal = moneyInCents(item.line_total);
    if (
      unitPrice === null ||
      lineTotal === null ||
      !Number.isSafeInteger(unitPrice * item.quantity) ||
      unitPrice * item.quantity !== lineTotal
    ) {
      return null;
    }
    total += lineTotal;
    if (!Number.isSafeInteger(total)) {
      return null;
    }
  }
  return total;
}

function encryptionKey() {
  const secret = process.env.CONFIRMATION_SECRET;
  if (!secret || secret.length < 32) {
    throw new Error("Confirmation encryption is not configured.");
  }
  return createHash("sha256").update(secret, "utf8").digest();
}

function sessionHash(accessToken: string) {
  return createHash("sha256").update(accessToken, "utf8").digest("hex");
}

function encryptConfirmation(value: PendingOrderConfirmation) {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", encryptionKey(), iv);
  const ciphertext = Buffer.concat([
    cipher.update(JSON.stringify(value), "utf8"),
    cipher.final(),
  ]);
  return [
    iv.toString("base64url"),
    cipher.getAuthTag().toString("base64url"),
    ciphertext.toString("base64url"),
  ].join(".");
}

function decryptConfirmation(
  value: string,
  accessToken: string,
): PendingOrderConfirmation | null {
  try {
    const [ivText, tagText, ciphertextText, extra] = value.split(".");
    if (!ivText || !tagText || !ciphertextText || extra !== undefined) {
      return null;
    }
    const decipher = createDecipheriv(
      "aes-256-gcm",
      encryptionKey(),
      Buffer.from(ivText, "base64url"),
    );
    decipher.setAuthTag(Buffer.from(tagText, "base64url"));
    const plaintext = Buffer.concat([
      decipher.update(Buffer.from(ciphertextText, "base64url")),
      decipher.final(),
    ]).toString("utf8");
    const parsed: unknown = JSON.parse(plaintext);
    if (
      !isRecord(parsed) ||
      typeof parsed.confirmationId !== "string" ||
      parsed.confirmationId.length < 32 ||
      parsed.confirmationId.length > 128 ||
      typeof parsed.expiresAt !== "number" ||
      parsed.expiresAt <= Date.now() ||
      typeof parsed.totalAmount !== "string" ||
      typeof parsed.highValue !== "boolean" ||
      (parsed.stage !== "confirm" && parsed.stage !== "high_value_ack") ||
      typeof parsed.sessionHash !== "string" ||
      parsed.sessionHash !== sessionHash(accessToken)
    ) {
      return null;
    }
    return parsed as PendingOrderConfirmation;
  } catch {
    return null;
  }
}

export function readPendingOrderConfirmation(request: NextRequest) {
  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;
  const cookie = request.cookies.get(PENDING_ORDER_COOKIE)?.value;
  if (!accessToken || !cookie) {
    return null;
  }
  return decryptConfirmation(cookie, accessToken);
}

export function createEncryptedCookieConfirmationStore(
  request: NextRequest,
): EncryptedCookieConfirmationStore {
  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;
  let pending = readPendingOrderConfirmation(request);
  let changed = false;
  return {
    async get() {
      return pending ? { ...pending } : null;
    },
    async set(preview) {
      if (!accessToken) {
        throw new Error("A session is required to store an order preview.");
      }
      pending = { ...preview, sessionHash: sessionHash(accessToken) };
      changed = true;
    },
    async clear() {
      pending = null;
      changed = true;
    },
    apply(response) {
      if (!changed) return;
      if (pending) {
        setPendingCookie(response, pending);
      } else {
        clearPendingOrderCookie(response);
      }
      changed = false;
    },
  };
}

function setPendingCookie(
  response: NextResponse,
  state: PendingOrderConfirmation,
) {
  const remainingSeconds = Math.max(
    1,
    Math.min(
      MAX_PENDING_SECONDS,
      Math.floor((state.expiresAt - Date.now()) / 1000),
    ),
  );
  response.cookies.set(PENDING_ORDER_COOKIE, encryptConfirmation(state), {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "strict",
    path: COOKIE_PATH,
    maxAge: remainingSeconds,
  });
}

export function clearPendingOrderCookie(response: NextResponse) {
  response.cookies.set(PENDING_ORDER_COOKIE, "", {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "strict",
    path: COOKIE_PATH,
    maxAge: 0,
  });
}

export function dismissPendingOrderPreview(request: NextRequest) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  if (!request.cookies.get(SESSION_COOKIE)?.value) {
    return NextResponse.json(
      { detail: "Please sign in to continue." },
      { status: 401 },
    );
  }

  const response = NextResponse.json({ dismissed: true });
  clearPendingOrderCookie(response);
  return response;
}

function publicPreview(payload: Record<string, unknown>) {
  return {
    expires_at: payload.expires_at,
    restaurant_id: payload.restaurant_id,
    subtotal: payload.subtotal,
    delivery_fee: payload.delivery_fee,
    total_amount: payload.total_amount,
    delivery_eta_minutes: payload.delivery_eta_minutes,
    items: payload.items,
    high_value: payload.high_value,
    over_budget: payload.over_budget,
  };
}

export async function createOrderPreview(
  request: NextRequest,
  confirmationStore = createEncryptedCookieConfirmationStore(request),
) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;
  if (!accessToken) {
    return NextResponse.json(
      { detail: "Please sign in to continue." },
      { status: 401 },
    );
  }

  const backendResponse = await proxyMutation(
    request,
    "/api/orders/preview",
    "POST",
  );
  if (!backendResponse.ok) {
    return backendResponse;
  }

  let payload: unknown;
  try {
    payload = await backendResponse.json();
  } catch {
    return NextResponse.json(
      { detail: "Order preview service returned an invalid response." },
      { status: 502 },
    );
  }
  if (!isRecord(payload)) {
    return NextResponse.json(
      { detail: "Order preview service returned an invalid response." },
      { status: 502 },
    );
  }
  const subtotalCents = moneyInCents(payload.subtotal);
  const deliveryFeeCents = moneyInCents(payload.delivery_fee);
  const totalCents = moneyInCents(payload.total_amount);
  const itemsTotalCents = previewItemsTotalInCents(payload.items);
  if (
    typeof payload.confirmation_id !== "string" ||
    payload.confirmation_id.length < 32 ||
    payload.confirmation_id.length > 128 ||
    typeof payload.expires_at !== "string" ||
    !Number.isFinite(Date.parse(payload.expires_at)) ||
    Date.parse(payload.expires_at) <= Date.now() ||
    typeof payload.restaurant_id !== "string" ||
    !isUuid(payload.restaurant_id) ||
    typeof payload.delivery_eta_minutes !== "number" ||
    !Number.isInteger(payload.delivery_eta_minutes) ||
    payload.delivery_eta_minutes < 1 ||
    typeof payload.high_value !== "boolean" ||
    typeof payload.over_budget !== "boolean" ||
    subtotalCents === null ||
    deliveryFeeCents === null ||
    totalCents === null ||
    itemsTotalCents === null ||
    subtotalCents !== itemsTotalCents ||
    totalCents !== subtotalCents + deliveryFeeCents ||
    !Number.isSafeInteger(subtotalCents + deliveryFeeCents) ||
    payload.high_value !== (subtotalCents > 200000)
  ) {
    return NextResponse.json(
      { detail: "Order preview service returned an invalid response." },
      { status: 502 },
    );
  }

  const expiresAt = Math.min(
    Date.parse(payload.expires_at),
    Date.now() + MAX_PENDING_SECONDS * 1000,
  );
  const response = NextResponse.json(publicPreview(payload), {
    status: backendResponse.status,
  });
  try {
    await confirmationStore.set({
      confirmationId: payload.confirmation_id,
      expiresAt,
      totalAmount: String(payload.total_amount),
      highValue: payload.high_value,
      stage: "confirm",
    });
    confirmationStore.apply(response);
  } catch {
    return NextResponse.json(
      { detail: "Order confirmation is not configured." },
      { status: 503 },
    );
  }
  return response;
}

export async function confirmPendingOrder(
  request: NextRequest,
  action: ConfirmationAction,
  confirmationStore = createEncryptedCookieConfirmationStore(request),
) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }

  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;
  if (!accessToken) {
    return NextResponse.json(
      { detail: "Please sign in to continue." },
      { status: 401 },
    );
  }
  const pending = await confirmationStore.get();
  if (!pending) {
    const response = NextResponse.json(
      { detail: "Order preview is missing or expired. Preview the cart again." },
      { status: 409 },
    );
    await confirmationStore.clear();
    confirmationStore.apply(response);
    return response;
  }

  const safetyResponse = await proxyGet(request, "/api/auth/allergen-safety");
  if (!safetyResponse.ok) {
    return safetyResponse;
  }
  const safetyPayload: unknown = await safetyResponse.json().catch(() => null);
  if (
    typeof safetyPayload !== "object" ||
    safetyPayload === null ||
    !("blocked" in safetyPayload) ||
    typeof safetyPayload.blocked !== "boolean"
  ) {
    return NextResponse.json(
      { detail: "Allergen safety state is unavailable." },
      { status: 503 },
    );
  }
  if (safetyPayload.blocked) {
    const response = NextResponse.json(
      {
        detail:
          "Ordering is paused because an allergen cannot be safely filtered by the catalog.",
      },
      { status: 409 },
    );
    await confirmationStore.clear();
    confirmationStore.apply(response);
    return response;
  }

  if (pending.stage === "confirm" && action !== "confirm") {
    return NextResponse.json(
      { detail: "Confirm the order before acknowledging its value." },
      { status: 409 },
    );
  }
  if (pending.stage === "high_value_ack" && action !== "acknowledge_high_value") {
    return NextResponse.json(
      { detail: "A separate high-value acknowledgement is required." },
      { status: 409 },
    );
  }

  if (pending.stage === "confirm" && pending.highValue) {
    const highValueConfirmation = { ...pending, stage: "high_value_ack" as const };
    const response = NextResponse.json(
      {
        requires_high_value_acknowledgement: true,
        total_amount: pending.totalAmount,
      },
      { status: 202 },
    );
    try {
      await confirmationStore.set(highValueConfirmation);
      confirmationStore.apply(response);
    } catch {
      return NextResponse.json(
        { detail: "Order confirmation is not configured." },
        { status: 503 },
      );
    }
    return response;
  }

  if (pending.stage === "high_value_ack") {
    const acknowledgementResponse = await proxyJsonPayloadMutation(
      request,
      "/api/orders/acknowledge-high-value",
      "POST",
      { confirmation_id: pending.confirmationId },
    );
    if (!acknowledgementResponse.ok) {
      if (acknowledgementResponse.status < 500) {
        await confirmationStore.clear();
        confirmationStore.apply(acknowledgementResponse);
      }
      return acknowledgementResponse;
    }
  }

  const backendResponse = await proxyJsonPayloadMutation(
    request,
    "/api/orders",
    "POST",
    {
      confirmation_id: pending.confirmationId,
    },
  );
  if (backendResponse.ok) {
    await confirmationStore.clear();
    confirmationStore.apply(backendResponse);
  } else if (backendResponse.status < 500) {
    await confirmationStore.clear();
    confirmationStore.apply(backendResponse);
  }
  return backendResponse;
}
