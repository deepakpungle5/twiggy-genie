import { randomUUID } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import {
  createUIMessageStream,
  createUIMessageStreamResponse,
  isStepCount,
  streamText,
  toUIMessageStream,
} from "ai";

import {
  CartRestrictionConflictError,
  createAgentTools,
  createAuthenticatedMcpClient,
  createLanguageModel,
  detectChatAllergens,
  isExplicitHighValueAcknowledgement,
  isExplicitOrderConfirmation,
  isOrderPreviewRequest,
  parseChatPayload,
  AGENT_SYSTEM_PROMPT,
} from "@/lib/agent";
import {
  csrfError,
  proxyGet,
  proxyJsonPayloadMutation,
  SESSION_COOKIE,
} from "@/lib/server/backend-proxy";
import {
  confirmPendingOrder,
  createOrderPreview,
  readPendingOrderConfirmation,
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

function formatPreview(value: unknown) {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return "Your cart preview is ready. Reply exactly “yes” to confirm the order.";
  }
  const preview = value as Record<string, unknown>;
  const items = Array.isArray(preview.items)
    ? preview.items
        .filter(
          (item): item is Record<string, unknown> =>
            typeof item === "object" && item !== null && !Array.isArray(item),
        )
        .map((item) => {
          const name =
            typeof item.dish_name === "string" ? item.dish_name : "Item";
          const quantity =
            typeof item.quantity === "number" ? item.quantity : 1;
          const lineTotal =
            typeof item.line_total === "string" ||
            typeof item.line_total === "number"
              ? item.line_total
              : "—";
          return `${name} × ${quantity}: ₹${lineTotal}`;
        })
    : [];
  const subtotal =
    typeof preview.subtotal === "string" || typeof preview.subtotal === "number"
      ? preview.subtotal
      : "—";
  const deliveryFee =
    typeof preview.delivery_fee === "string" ||
    typeof preview.delivery_fee === "number"
      ? preview.delivery_fee
      : "—";
  const total =
    typeof preview.total_amount === "string" ||
    typeof preview.total_amount === "number"
      ? preview.total_amount
      : "—";
  const eta =
    typeof preview.delivery_eta_minutes === "number"
      ? `${preview.delivery_eta_minutes} minutes`
      : "an estimate";
  const lines = [
    "Order preview (not placed):",
    ...items,
    `Subtotal: ₹${subtotal}`,
    `Delivery fee: ₹${deliveryFee}`,
    `Total: ₹${total}`,
    `Estimated delivery: ${eta}.`,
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

async function confirmationTextResponse(
  request: NextRequest,
  action: ConfirmationAction,
) {
  const result = await confirmPendingOrder(request, action);
  let payload: unknown;
  try {
    payload = await result.clone().json();
  } catch {
    payload = null;
  }

  let text: string;
  if (result.status === 202) {
    text =
      "This order is above ₹2,000. To place it, reply exactly “I acknowledge the high-value order”.";
  } else if (result.ok && typeof payload === "object" && payload !== null) {
    const order = payload as Record<string, unknown>;
    const orderId = typeof order.id === "string" ? order.id : "confirmed";
    const status = typeof order.status === "string" ? order.status : "PLACED";
    const eta =
      typeof order.delivery_eta_minutes === "number"
        ? ` Estimated delivery: ${order.delivery_eta_minutes} minutes.`
        : "";
    text = `Order ${orderId} is ${status}.${eta}`;
  } else {
    text = responseDetail(payload);
  }

  const response = textStreamResponse(text);
  const pendingCookie = result.headers.get("set-cookie");
  if (pendingCookie) {
    response.headers.set("set-cookie", pendingCookie);
  }
  return response;
}

function safeErrorResponse(detail: string, status = 503) {
  return NextResponse.json({ detail }, { status });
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

  const pending = readPendingOrderConfirmation(request);
  if (pending?.stage === "confirm" && isExplicitOrderConfirmation(chat.latestUserText)) {
    return confirmationTextResponse(request, "confirm");
  }
  if (
    pending?.stage === "high_value_ack" &&
    isExplicitOrderConfirmation(chat.latestUserText)
  ) {
    return textStreamResponse(
      "The order is above ₹2,000. A separate acknowledgement is required. Reply exactly “I acknowledge the high-value order”.",
    );
  }
  if (
    pending?.stage === "high_value_ack" &&
    isExplicitHighValueAcknowledgement(chat.latestUserText)
  ) {
    return confirmationTextResponse(request, "acknowledge_high_value");
  }

  const shouldPreview = isOrderPreviewRequest(chat.latestUserText);
  let client: Awaited<ReturnType<typeof createAuthenticatedMcpClient>> | undefined;
  let preparedAgent: Awaited<ReturnType<typeof createAgentTools>> | undefined;
  try {
    if (shouldPreview || detected.allergens.length > 0) {
      client = await createAuthenticatedMcpClient(accessToken);
      preparedAgent = await createAgentTools(client, detected.allergens);
      if (shouldPreview) {
        await client.close();
        client = undefined;
        const previewResponse = await createOrderPreview(request);
        let previewPayload: unknown;
        try {
          previewPayload = await previewResponse.clone().json();
        } catch {
          previewPayload = null;
        }
        const text = previewResponse.ok
          ? formatPreview(previewPayload)
          : `I couldn't create a secure order preview: ${responseDetail(previewPayload)}`;
        const response = textStreamResponse(text);
        const pendingCookie = previewResponse.headers.get("set-cookie");
        if (pendingCookie) {
          response.headers.set("set-cookie", pendingCookie);
        }
        return response;
      }
    }

    const model = createLanguageModel();
    if (!client) {
      client = await createAuthenticatedMcpClient(accessToken);
    }
    const prepared =
      preparedAgent ?? (await createAgentTools(client, detected.allergens));
    const result = streamText({
      model,
      system: `${AGENT_SYSTEM_PROMPT}\n\nActive allergen exclusions: ${
        prepared.enforcedAllergens.length > 0
          ? prepared.enforcedAllergens.join(", ")
          : "none saved in the cart"
      }.`,
      messages: chat.messages,
      tools: prepared.tools,
      abortSignal: request.signal,
      maxOutputTokens: 700,
      maxRetries: 0,
      stopWhen: isStepCount(5),
      toolCallConcurrency: 1,
      timeout: 60_000,
    });

    const activeClient = client;
    client = undefined;
    const stream = toUIMessageStream({
      stream: result.stream,
      tools: prepared.tools,
      sendReasoning: false,
      onError: () => "Twiggy Genie could not complete this response.",
      redactToolErrors: true,
      onEnd: async () => activeClient.close(),
    });
    return createUIMessageStreamResponse({
      stream,
      headers: { "Cache-Control": "no-store" },
    });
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
