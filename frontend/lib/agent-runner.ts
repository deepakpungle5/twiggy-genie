import {
  isStepCount,
  streamText,
  type LanguageModel,
  type LanguageModelUsage,
  type ModelMessage,
  type ToolSet,
} from "ai";
import type { MCPClient } from "@ai-sdk/mcp";

import {
  AGENT_SYSTEM_PROMPT,
  createAgentTools,
  createAuthenticatedMcpClient,
  isExplicitHighValueAcknowledgement,
  isExplicitOrderConfirmation,
  isOrderPreviewRequest,
} from "@/lib/agent";

export type PendingPreview = {
  confirmationId: string;
  expiresAt: number;
  totalAmount: string;
  highValue: boolean;
  stage: "confirm" | "high_value_ack";
};

export interface ConfirmationStore {
  get(): Promise<PendingPreview | null>;
  set(preview: PendingPreview): Promise<void>;
  clear(): Promise<void>;
}

export type AgentRunnerEvent =
  | { type: "text"; text: string }
  | { type: "tool-start"; toolName: string; toolCallId: string }
  | {
      type: "tool-result";
      toolName: string;
      toolCallId: string;
      failed: boolean;
    }
  | {
      type: "preview";
      totalAmount: string;
      highValue: boolean;
      expiresAt: number;
    }
  | { type: "order-placed"; orderId: string; status: string };

export type AgentEventHandler = (event: AgentRunnerEvent) => void;

export type AgentOrderActionResult = {
  message: string;
  response?: Response;
  preview?: PendingPreview;
  pendingPreview?: PendingPreview | null;
  orderPlaced?: { orderId: string; status: string };
};

export interface AgentOrderActions {
  preview(): Promise<AgentOrderActionResult>;
  confirm(
    action: "confirm" | "acknowledge_high_value",
  ): Promise<AgentOrderActionResult>;
}

type AgentTools = Awaited<ReturnType<typeof createAgentTools>>;
type AgentStream = ReturnType<typeof streamText<ToolSet>>["stream"];
type McpClientFactory = (accessToken: string) => Promise<MCPClient>;

type RunAgentTurnOptions = {
  accessToken: string;
  messages: ModelMessage[];
  confirmationStore: ConfirmationStore;
  model: LanguageModel | (() => LanguageModel);
  onEvent?: AgentEventHandler;
  orderActions?: AgentOrderActions;
  chatAllergens?: string[];
  abortSignal?: AbortSignal;
  client?: MCPClient;
  preparedAgent?: AgentTools;
  createClient?: McpClientFactory;
};

type ConfirmationDecision =
  | { kind: "confirm" }
  | { kind: "acknowledge_high_value" }
  | { kind: "high_value_ack_required" };

type AgentTurnResult =
  | {
      kind: "handled";
      message: string;
      response?: Response;
      toolCallCount: 0;
    }
  | { kind: "confirmation-required"; decision: ConfirmationDecision }
  | {
      kind: "stream";
      stream: AgentStream;
      tools: ToolSet;
      enforcedAllergens: string[];
      close: () => Promise<void>;
      readonly toolCallCount: number;
      usage: PromiseLike<LanguageModelUsage>;
    };

export class InMemoryConfirmationStore implements ConfirmationStore {
  private preview: PendingPreview | null = null;

  async get() {
    if (this.preview && this.preview.expiresAt <= Date.now()) {
      this.preview = null;
    }
    return this.preview ? { ...this.preview } : null;
  }

  async set(preview: PendingPreview) {
    this.preview = { ...preview };
  }

  async clear() {
    this.preview = null;
  }
}

function lastUserText(messages: ModelMessage[]) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role === "user" && typeof message.content === "string") {
      return message.content;
    }
  }
  return "";
}

function pendingConfirmationDecision(
  preview: PendingPreview | null,
  text: string,
): ConfirmationDecision | null {
  if (!preview) return null;
  if (preview.stage === "confirm" && isExplicitOrderConfirmation(text)) {
    return { kind: "confirm" };
  }
  if (
    preview.stage === "high_value_ack" &&
    isExplicitHighValueAcknowledgement(text)
  ) {
    return { kind: "acknowledge_high_value" };
  }
  if (
    preview.stage === "high_value_ack" &&
    isExplicitOrderConfirmation(text)
  ) {
    return { kind: "high_value_ack_required" };
  }
  return null;
}

async function updatePendingPreview(
  store: ConfirmationStore,
  pendingPreview: PendingPreview | null | undefined,
) {
  if (pendingPreview === undefined) return;
  if (pendingPreview === null) {
    await store.clear();
  } else {
    await store.set(pendingPreview);
  }
}

export async function runAgentTurn({
  accessToken,
  messages,
  confirmationStore,
  model,
  onEvent,
  orderActions,
  chatAllergens = [],
  abortSignal,
  client: suppliedClient,
  preparedAgent: suppliedAgent,
  createClient = createAuthenticatedMcpClient,
}: RunAgentTurnOptions): Promise<AgentTurnResult> {
  const pending = await confirmationStore.get();
  const latestUserText = lastUserText(messages);
  const decision = pendingConfirmationDecision(
    pending,
    latestUserText,
  );
  if (decision) {
    if (decision.kind === "high_value_ack_required") {
      onEvent?.({
        type: "text",
        text:
          "The order is above ₹2,000. A separate acknowledgement is required. Reply exactly “I acknowledge the high-value order”.",
      });
      return { kind: "confirmation-required", decision };
    }
    if (orderActions) {
      const result = await orderActions.confirm(decision.kind);
      await updatePendingPreview(confirmationStore, result.pendingPreview);
      onEvent?.({ type: "text", text: result.message });
      if (result.orderPlaced) {
        onEvent?.({ type: "order-placed", ...result.orderPlaced });
      }
      return {
        kind: "handled",
        message: result.message,
        response: result.response,
        toolCallCount: 0,
      };
    }
    return { kind: "confirmation-required", decision };
  }
  if (orderActions && isOrderPreviewRequest(latestUserText)) {
    const result = await orderActions.preview();
    await updatePendingPreview(confirmationStore, result.pendingPreview);
    onEvent?.({ type: "text", text: result.message });
    if (result.preview) {
      onEvent?.({
        type: "preview",
        totalAmount: result.preview.totalAmount,
        highValue: result.preview.highValue,
        expiresAt: result.preview.expiresAt,
      });
    }
    return {
      kind: "handled",
      message: result.message,
      response: result.response,
      toolCallCount: 0,
    };
  }

  const activeModel = typeof model === "function" ? model() : model;
  let client = suppliedClient;
  try {
    client ??= await createClient(accessToken);
    const prepared =
      suppliedAgent ?? (await createAgentTools(client, chatAllergens));
    let toolCallCount = 0;
    const result = streamText({
      model: activeModel,
      system: `${AGENT_SYSTEM_PROMPT}\n\nActive allergen exclusions: ${
        prepared.enforcedAllergens.length > 0
          ? prepared.enforcedAllergens.join(", ")
          : "none saved in the cart"
      }.`,
      messages,
      tools: prepared.tools,
      abortSignal,
      maxOutputTokens: 700,
      maxRetries: 0,
      stopWhen: isStepCount(5),
      toolCallConcurrency: 1,
      timeout: 60_000,
      onChunk({ chunk }) {
        if (chunk.type === "text-delta") {
          onEvent?.({ type: "text", text: chunk.text });
        } else if (chunk.type === "tool-input-start") {
          onEvent?.({
            type: "tool-start",
            toolName: chunk.toolName,
            toolCallId: chunk.id,
          });
        } else if (chunk.type === "tool-call") {
          toolCallCount += 1;
        } else if (chunk.type === "tool-result") {
          onEvent?.({
            type: "tool-result",
            toolName: chunk.toolName,
            toolCallId: chunk.toolCallId,
            failed: false,
          });
        } else if (chunk.type === "tool-error") {
          onEvent?.({
            type: "tool-result",
            toolName: chunk.toolName,
            toolCallId: chunk.toolCallId,
            failed: true,
          });
        }
      },
    });
    let closed = false;
    const activeClient = client;
    return {
      kind: "stream",
      stream: result.stream,
      tools: prepared.tools,
      enforcedAllergens: prepared.enforcedAllergens,
      close: async () => {
        if (closed) return;
        closed = true;
        await activeClient.close();
      },
      get toolCallCount() {
        return toolCallCount;
      },
      usage: result.totalUsage,
    };
  } catch (error) {
    if (client) {
      await client.close();
    }
    throw error;
  }
}
