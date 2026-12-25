import { randomUUID } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import {
  createUIMessageStream,
  createUIMessageStreamResponse,
  toUIMessageStream,
} from "ai";

import {
  CartRestrictionConflictError,
  createAgentTools,
  createAuthenticatedMcpClient,
  createLanguageModel,
  detectChatAllergens,
  parseChatPayload,
} from "@/lib/agent";
import {
  runAgentTurn,
  type AgentOrderActionResult,
  type AgentOrderActions,
} from "@/lib/agent-runner";
import {
  csrfError,
  proxyGet,
  proxyJsonPayloadMutation,
  SESSION_COOKIE,
} from "@/lib/server/backend-proxy";
import {
  confirmPendingOrder,
  createEncryptedCookieConfirmationStore,
  createOrderPreview,
  type ConfirmationAction,
} from "@/lib/server/order-confirmation";

function textStreamResponse(
  text: string,
  headers?: HeadersInit,
): Response {
  const stream = createUIMessageStream({
    execute({ writer }) {
      const id = randomUUID();
      writer.write({ type: "start" });
      writer.write({ type: "text-start", id });
      writer.write({ type: "text-delta", id, delta: text });
      writer.write({ type: "text-end", id });
      writer.write({ type: "finish", finishReason: "stop" });
    },
  });
  return createUIMessageStreamResponse({ stream, headers });
}

function responseDetail(value: unknown) {
  if (
    typeof value === "object" &&
    value !== null &&
    "detail" in value &&
    typeof value.detail === "string"
  ) {
    return value.detail;
  }
  return "The request could not be completed.";
}

function isPreviewLineItem(
  value: unknown,
): value is Record<string, unknown> & {
  dish_name: string;
  quantity: number;
  line_total: string | number;
} {
  return (
    typeof value === "object" &&
    value !== null &&
    !Array.isArray(value) &&
    "dish_name" in value &&
    typeof value.dish_name === "string" &&
    value.dish_name.trim().length > 0 &&
    "quantity" in value &&
    typeof value.quantity === "number" &&
    Number.isInteger(value.quantity) &&
    value.quantity > 0 &&
    "line_total" in value &&
    (typeof value.line_total === "string" ||
      typeof value.line_total === "number")
  );
}

function formatPreview(value: unknown) {
  if (
    typeof value !== "object" ||
    value === null ||
    Array.isArray(value) ||
    !("items" in value) ||
    !Array.isArray(value.items) ||
    value.items.length === 0 ||
    !value.items.every(isPreviewLineItem) ||
    !("subtotal" in value) ||
    (typeof value.subtotal !== "string" &&
      typeof value.subtotal !== "number") ||
    !("delivery_fee" in value) ||
    (typeof value.delivery_fee !== "string" &&
      typeof value.delivery_fee !== "number") ||
    !("total_amount" in value) ||
    (typeof value.total_amount !== "string" &&
      typeof value.total_amount !== "number") ||
    !("delivery_eta_minutes" in value) ||
    typeof value.delivery_eta_minutes !== "number" ||
    !Number.isInteger(value.delivery_eta_minutes) ||
    value.delivery_eta_minutes < 1
  ) {
    return "I couldn't create a complete order preview, so I won't ask you to confirm or place the order.";
  }
  const preview = value as Record<string, unknown>;
  const items = value.items.map(
    (item) => `${item.dish_name} × ${item.quantity}: ₹${item.line_total}`,
  );
  const lines = [
    "Order preview (not placed):",
    ...items,
    `Subtotal: ₹${value.subtotal}`,
    `Delivery fee: ₹${value.delivery_fee}`,
    `Total: ₹${value.total_amount}`,
    `Estimated delivery: ${value.delivery_eta_minutes} minutes.`,
  ];
  if (preview.over_budget === true) {
    lines.push("This total is above your saved budget.");
  }
  if (preview.high_value === true) {
    lines.push(
      "This order is above ₹2,000 and needs a separate high-value acknowledgement after you confirm.",
    );
  }
  lines.push('Reply exactly “yes” to confirm. This will not place the order yet.');
  return lines.join("\n");
}

function safeErrorResponse(detail: string, status = 503) {
  return NextResponse.json({ detail }, { status });
}

async function confirmationActionResult(
  request: NextRequest,
  action: ConfirmationAction,
  confirmationStore: ReturnType<typeof createEncryptedCookieConfirmationStore>,
): Promise<AgentOrderActionResult> {
  const response = await confirmPendingOrder(
    request,
    action,
    confirmationStore,
  );
  let payload: unknown;
  try {
    payload = await response.clone().json();
  } catch {
    payload = null;
  }

  let message: string;
  if (response.status === 202) {
    message =
      "This order is above ₹2,000. To place it, reply exactly “I acknowledge the high-value order”.";
  } else if (response.ok && typeof payload === "object" && payload !== null) {
    const order = payload as Record<string, unknown>;
    const orderId = typeof order.id === "string" ? order.id : "confirmed";
    const status = typeof order.status === "string" ? order.status : "PLACED";
    const eta =
      typeof order.delivery_eta_minutes === "number"
        ? ` Estimated delivery: ${order.delivery_eta_minutes} minutes.`
        : "";
    message = `Order ${orderId} is ${status}.${eta}`;
  } else {
    message = responseDetail(payload);
  }

  const payloadRecord =
    typeof payload === "object" && payload !== null && !Array.isArray(payload)
      ? payload as Record<string, unknown>
      : null;
  const pendingPreview =
    response.status === 202
      ? await confirmationStore.get()
      : response.status < 500
        ? null
        : undefined;
  const orderPlaced =
    response.ok &&
    payloadRecord &&
    typeof payloadRecord.id === "string" &&
    typeof payloadRecord.status === "string"
      ? { orderId: payloadRecord.id, status: payloadRecord.status }
      : undefined;
  return {
    message,
    response,
    pendingPreview,
    orderPlaced,
  };
}

export async function POST(request: NextRequest) {
  const originFailure = csrfError(request);
  if (originFailure) {
    return originFailure;
  }
  const accessToken = request.cookies.get(SESSION_COOKIE)?.value;
  if (!accessToken) {
    return safeErrorResponse("Please sign in to continue.", 401);
  }

  const contentLength = Number(request.headers.get("content-length") ?? 0);
  if (contentLength > 64_000) {
    return safeErrorResponse("Chat request is too large.", 413);
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return safeErrorResponse("Request body must be valid JSON.", 400);
  }
  const chat = parseChatPayload(body);
  if (!chat) {
    return safeErrorResponse("Chat messages are invalid or too large.", 422);
  }

  const detected = detectChatAllergens(chat.userTexts);
  const safetyResponse = await proxyGet(request, "/api/auth/allergen-safety");
  if (!safetyResponse.ok) {
    return safeErrorResponse(
      responseDetail(await safetyResponse.json().catch(() => null)),
      safetyResponse.status,
    );
  }
  let safetyPayload: unknown = await safetyResponse.json().catch(() => null);
  if (detected.unsupported.length > 0) {
    const updatedSafety = await proxyJsonPayloadMutation(
      request,
      "/api/auth/allergen-safety",
      "POST",
      { unsupported_allergens: detected.unsupported },
    );
    if (!updatedSafety.ok) {
      return safeErrorResponse(
        "I couldn't securely record the unsupported allergen restriction, so I won't continue with food recommendations or ordering.",
        updatedSafety.status,
      );
    }
    safetyPayload = await updatedSafety.json().catch(() => null);
  }
  if (
    typeof safetyPayload !== "object" ||
    safetyPayload === null ||
    !("blocked" in safetyPayload) ||
    typeof safetyPayload.blocked !== "boolean"
  ) {
    return safeErrorResponse("Allergen safety state is unavailable.", 503);
  }
  if (safetyPayload.blocked) {
    return textStreamResponse(
      "Food recommendations and ordering are paused because an allergen cannot be safely filtered by the catalog. Please contact the restaurant directly.",
    );
  }

  const confirmationStore = createEncryptedCookieConfirmationStore(request);
  try {
    const orderActions: AgentOrderActions = {
      async preview() {
        let client: Awaited<
          ReturnType<typeof createAuthenticatedMcpClient>
        > | undefined;
        try {
          client = await createAuthenticatedMcpClient(accessToken);
          await createAgentTools(client, detected.allergens);
          await client.close();
          client = undefined;
        } catch (error) {
          if (client) {
            try {
              await client.close();
            } catch (closeError) {
              console.error(
                "MCP client cleanup failed:",
                closeError instanceof Error ? closeError.name : "UnknownError",
              );
            }
          }
          throw error;
        }

        const response = await createOrderPreview(request, confirmationStore);
        let payload: unknown;
        try {
          payload = await response.clone().json();
        } catch {
          payload = null;
        }
        const preview = response.ok
          ? await confirmationStore.get()
          : null;
        const result: AgentOrderActionResult = {
          message: response.ok
            ? formatPreview(payload)
            : `I couldn't create a secure order preview: ${responseDetail(payload)}`,
          response,
          ...(preview ? { preview, pendingPreview: preview } : {}),
        };
        return result;
      },
      confirm: (action) =>
        confirmationActionResult(request, action, confirmationStore),
    };

    const turn = await runAgentTurn({
      accessToken,
      messages: chat.messages,
      confirmationStore,
      model: () => createLanguageModel(),
      chatAllergens: detected.allergens,
      abortSignal: request.signal,
      orderActions,
    });
    if (turn.kind === "handled") {
      const response = textStreamResponse(turn.message, {
        "Cache-Control": "no-store",
      });
      const pendingCookie = turn.response?.headers.get("set-cookie");
      if (pendingCookie) {
        response.headers.set("set-cookie", pendingCookie);
      }
      return response;
    }
    if (turn.kind === "confirmation-required") {
      const text =
        turn.decision.kind === "high_value_ack_required"
          ? "The order is above ₹2,000. A separate acknowledgement is required. Reply exactly “I acknowledge the high-value order”."
          : "Please confirm the pending order using one of the exact confirmation phrases.";
      return textStreamResponse(text);
    }
    const stream = toUIMessageStream({
      stream: turn.stream,
      tools: turn.tools,
      sendReasoning: false,
      onError: () => "Twiggy Genie could not complete this response.",
      redactToolErrors: true,
      onEnd: async () => turn.close(),
    });
    return createUIMessageStreamResponse({
      stream,
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    if (error instanceof CartRestrictionConflictError) {
      return textStreamResponse(
        "Your allergen restriction was saved, but one or more items already in the cart may conflict. Remove or replace those items before browsing or previewing the order.",
      );
    }
    console.error(
      "Chat request setup failed:",
      error instanceof Error ? error.name : "UnknownError",
    );
    if (
      error instanceof Error &&
      error.message === "The language model is not configured."
    ) {
      return safeErrorResponse("The language model is not configured.", 503);
    }
    return safeErrorResponse("The chat or commerce service is unavailable.", 503);
  }
}
