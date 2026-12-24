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

export const PENDING_ORDER_COOKIE = "twiggy_order_confirmation";
const COOKIE_PATH = "/api";
const MAX_PENDING_SECONDS = 5 * 60;

export type ConfirmationAction = "confirm" | "acknowledge_high_value";
type ConfirmationStage = "confirm" | "high_value_ack";

export type PendingOrderConfirmation = {
  confirmationId: string;
  expiresAt: number;
  totalAmount: string;
  highValue: boolean;
  stage: ConfirmationStage;
  sessionHash: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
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

export async function createOrderPreview(request: NextRequest) {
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
  if (
    !isRecord(payload) ||
    typeof payload.confirmation_id !== "string" ||
    payload.confirmation_id.length < 32 ||
    payload.confirmation_id.length > 128 ||
    typeof payload.expires_at !== "string" ||
    !Number.isFinite(Date.parse(payload.expires_at)) ||
    Date.parse(payload.expires_at) <= Date.now() ||
    typeof payload.total_amount !== "string" &&
      typeof payload.total_amount !== "number" ||
    !Number.isFinite(Number(payload.total_amount)) ||
    Number(payload.total_amount) < 0 ||
    (typeof payload.subtotal !== "string" &&
      typeof payload.subtotal !== "number") ||
    !Number.isFinite(Number(payload.subtotal)) ||
    Number(payload.subtotal) < 0 ||
    (typeof payload.delivery_fee !== "string" &&
      typeof payload.delivery_fee !== "number") ||
    !Number.isFinite(Number(payload.delivery_fee)) ||
    Number(payload.delivery_fee) < 0 ||
    typeof payload.restaurant_id !== "string" ||
    typeof payload.delivery_eta_minutes !== "number" ||
    !Number.isInteger(payload.delivery_eta_minutes) ||
    payload.delivery_eta_minutes < 1 ||
    !Array.isArray(payload.items) ||
    typeof payload.high_value !== "boolean" ||
    typeof payload.over_budget !== "boolean"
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
    setPendingCookie(response, {
      confirmationId: payload.confirmation_id,
      expiresAt,
      totalAmount: String(payload.total_amount),
      highValue: payload.high_value,
      stage: "confirm",
      sessionHash: sessionHash(accessToken),
    });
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
  const pending = readPendingOrderConfirmation(request);
  if (!pending) {
    const response = NextResponse.json(
      { detail: "Order preview is missing or expired. Preview the cart again." },
      { status: 409 },
    );
    clearPendingOrderCookie(response);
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
    clearPendingOrderCookie(response);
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
    pending.stage = "high_value_ack";
    const response = NextResponse.json(
      {
        requires_high_value_acknowledgement: true,
        total_amount: pending.totalAmount,
      },
      { status: 202 },
    );
    try {
      setPendingCookie(response, pending);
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
        clearPendingOrderCookie(acknowledgementResponse);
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
    clearPendingOrderCookie(backendResponse);
  } else if (backendResponse.status < 500) {
    clearPendingOrderCookie(backendResponse);
  }
  return backendResponse;
}
