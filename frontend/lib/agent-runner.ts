import {
  APICallError,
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
  type AgentDiagnosticReporter,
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

const GOOGLE_ERROR_STATUSES = new Set([
  "CANCELLED",
  "INVALID_ARGUMENT",
  "DEADLINE_EXCEEDED",
  "NOT_FOUND",
  "ALREADY_EXISTS",
  "PERMISSION_DENIED",
  "UNAUTHENTICATED",
  "RESOURCE_EXHAUSTED",
  "FAILED_PRECONDITION",
  "ABORTED",
  "OUT_OF_RANGE",
  "UNIMPLEMENTED",
  "INTERNAL",
  "UNAVAILABLE",
  "DATA_LOSS",
  "UNKNOWN",
]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function safeIdentifier(value: unknown) {
  return typeof value === "string" &&
    /^[A-Za-z0-9._:/-]{1,128}$/.test(value)
    ? value
    : undefined;
}

function sanitizeProviderErrorMessage(value: unknown) {
  if (typeof value !== "string") return undefined;
  const message = value
    .replace(/AIza[A-Za-z0-9_-]{20,}/g, "[redacted]")
    .replace(/\bBearer\s+\S+/gi, "Bearer [redacted]")
    .replace(
      /\b(api[-_ ]?key|token|password|secret)\b\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi,
      "$1=[redacted]",
    )
    .replace(/https?:\/\/[^\s"'<>]+/gi, "[URL]")
    .replace(/\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi, "[redacted]")
    .replace(/"[^"]*"|'[^']*'/g, "[redacted]")
    .replace(/[\r\n\t]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return message.length > 240 ? `${message.slice(0, 237)}...` : message;
}

function getModelErrorDiagnostics(error: unknown, model: LanguageModel) {
  const provider =
    typeof model === "string" ? undefined : safeIdentifier(model.provider);
  const modelId =
    typeof model === "string" ? undefined : safeIdentifier(model.modelId);
  const diagnostics = {
    ...(provider ? { provider } : {}),
    ...(modelId ? { modelId } : {}),
  };
  if (!APICallError.isInstance(error)) return diagnostics;

  const isGoogleProvider =
    provider === "google" || provider?.startsWith("google.") === true;
  const data =
    isGoogleProvider && isRecord(error.data) ? error.data : undefined;
  const googleError =
    data && isRecord(data.error) ? data.error : undefined;
  const googleErrorCode =
    googleError && typeof googleError.code === "number"
      ? googleError.code
      : undefined;
  const googleErrorStatus =
    googleError &&
    typeof googleError.status === "string" &&
    GOOGLE_ERROR_STATUSES.has(googleError.status)
      ? googleError.status
      : undefined;
  const safeErrorMessage = sanitizeProviderErrorMessage(
    googleError?.message,
  );
  const message = typeof googleError?.message === "string"
    ? googleError.message
    : "";
  let errorCategory = "provider_api_error";
  if (googleErrorStatus === "UNAUTHENTICATED" || error.statusCode === 401) {
    errorCategory = "authentication";
  } else if (
    googleErrorStatus === "PERMISSION_DENIED" ||
    error.statusCode === 403
  ) {
    errorCategory = "permission";
  } else if (
    googleErrorStatus === "RESOURCE_EXHAUSTED" ||
    error.statusCode === 429
  ) {
    errorCategory = "quota";
  } else if (
    googleErrorStatus === "UNIMPLEMENTED" ||
    /model.{0,80}(?:unsupported|not supported)/i.test(message)
  ) {
    errorCategory = "unsupported_model";
  } else if (
    googleErrorStatus === "NOT_FOUND" &&
    /model/i.test(message)
  ) {
    errorCategory = "model_not_found";
  } else if (googleErrorStatus === "INVALID_ARGUMENT") {
    errorCategory = "invalid_request";
  } else if (googleErrorStatus === "NOT_FOUND" || error.statusCode === 404) {
    errorCategory = "not_found";
  }

  return {
    ...diagnostics,
    ...(error.statusCode !== undefined
      ? { httpStatus: error.statusCode }
      : {}),
    ...(googleErrorCode !== undefined ? { googleErrorCode } : {}),
    ...(googleErrorStatus ? { googleErrorStatus } : {}),
    ...(errorCategory ? { errorCategory } : {}),
    ...(safeErrorMessage ? { safeErrorMessage } : {}),
  };
}

type AgentTools = Awaited<ReturnType<typeof createAgentTools>>;
type AgentStream = ReturnType<typeof streamText<ToolSet>>["stream"];
type McpClientFactory = (accessToken: string) => Promise<MCPClient>;

type RunAgentTurnOptions = {
  accessToken: string;
  messages: ModelMessage[];
  confirmationStore: ConfirmationStore;
  model: LanguageModel | (() => LanguageModel);
  fallbackModel?: () => LanguageModel | undefined;
  onEvent?: AgentEventHandler;
  orderActions?: AgentOrderActions;
  chatAllergens?: string[];
  abortSignal?: AbortSignal;
  client?: MCPClient;
  preparedAgent?: AgentTools;
  createClient?: McpClientFactory;
  reportDiagnostic?: AgentDiagnosticReporter;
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
      fallbackBeforeOutput?: (
        error?: unknown,
      ) => Promise<AgentStream | undefined>;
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

const TRANSIENT_PROVIDER_STATUSES = new Set([
  408,
  429,
  500,
  502,
  503,
  504,
]);
const FIRST_USER_OUTPUT_TIMEOUT_MS = 15_000;

function isGoogleModel(model: LanguageModel) {
  return (
    typeof model !== "string" &&
    (model.provider === "google" || model.provider.startsWith("google."))
  );
}

function isTransientGoogleError(error: unknown, model: LanguageModel) {
  return (
    isGoogleModel(model) &&
    ((APICallError.isInstance(error) &&
      error.statusCode !== undefined &&
      TRANSIENT_PROVIDER_STATUSES.has(error.statusCode)) ||
      (error instanceof Error && error.name === "TimeoutError"))
  );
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

async function measureTurnPhase<T>(
  report: AgentDiagnosticReporter | undefined,
  phase: string,
  operation: () => Promise<T>,
): Promise<T> {
  const startedAt = performance.now();
  try {
    const result = await operation();
    report?.({
      phase,
      durationMs: Math.round(performance.now() - startedAt),
      status: "success",
    });
    return result;
  } catch (error) {
    report?.({
      phase,
      durationMs: Math.round(performance.now() - startedAt),
      status: "failure",
      errorType: error instanceof Error ? error.name : "UnknownError",
    });
    throw error;
  }
}

export async function runAgentTurn({
  accessToken,
  messages,
  confirmationStore,
  model,
  fallbackModel,
  onEvent,
  orderActions,
  chatAllergens = [],
  abortSignal,
  client: suppliedClient,
  preparedAgent: suppliedAgent,
  createClient = createAuthenticatedMcpClient,
  reportDiagnostic,
}: RunAgentTurnOptions): Promise<AgentTurnResult> {
  const pending = await measureTurnPhase(
    reportDiagnostic,
    "confirmation_lookup",
    () => confirmationStore.get(),
  );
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

  const modelStartedAt = performance.now();
  let activeModel: LanguageModel;
  try {
    activeModel = typeof model === "function" ? model() : model;
    reportDiagnostic?.({
      phase: "model_initialization",
      durationMs: Math.round(performance.now() - modelStartedAt),
      status: "success",
    });
  } catch (error) {
    reportDiagnostic?.({
      phase: "model_initialization",
      durationMs: Math.round(performance.now() - modelStartedAt),
      status: "failure",
      errorType: error instanceof Error ? error.name : "UnknownError",
    });
    throw error;
  }
  let client = suppliedClient;
  try {
    if (!client) {
      client = await measureTurnPhase(
        reportDiagnostic,
        "mcp_connect",
        () => createClient(accessToken),
      );
    }
    if (!client) {
      throw new Error("MCP client initialization returned no client.");
    }
    const connectedClient = client;
    let assistantTurnStarted = false;
    let sideEffectStarted = false;
    const prepared =
      suppliedAgent ??
      (await measureTurnPhase(
        reportDiagnostic,
        "mcp_agent_tool_setup",
        () =>
          createAgentTools(
            connectedClient,
            chatAllergens,
            reportDiagnostic,
            {
              onToolExecutionStart: () => {
                assistantTurnStarted = true;
              },
              onSideEffectStart: () => {
                sideEffectStarted = true;
              },
            },
          ),
      ));
    let toolCallCount = 0;
    const system = `${AGENT_SYSTEM_PROMPT}\n\nActive allergen exclusions: ${
      prepared.enforcedAllergens.length > 0
        ? prepared.enforcedAllergens.join(", ")
        : "none saved in the cart"
    }.`;
    const createModelAttempt = (attemptModel: LanguageModel, phase: string) => {
      const generationStartedAt = performance.now();
      let firstChunkReported = false;
      let attemptOutputStarted = false;
      let generationError: unknown;
      const attemptAbortController = new AbortController();
      const attemptAbortSignal = abortSignal
        ? AbortSignal.any([abortSignal, attemptAbortController.signal])
        : attemptAbortController.signal;
      let firstOutputTimeoutId: ReturnType<typeof setTimeout> | undefined;
      const clearFirstOutputTimeout = () => {
        if (firstOutputTimeoutId === undefined) return;
        clearTimeout(firstOutputTimeoutId);
        firstOutputTimeoutId = undefined;
      };
      firstOutputTimeoutId = setTimeout(() => {
        if (attemptOutputStarted || attemptAbortController.signal.aborted) return;
        const timeoutError = new Error(
          "Timed out waiting for the first user-visible model output.",
        );
        timeoutError.name = "TimeoutError";
        attemptAbortController.abort(timeoutError);
      }, FIRST_USER_OUTPUT_TIMEOUT_MS);
      const result = streamText({
        model: attemptModel,
        system,
        messages,
        tools: prepared.tools,
        abortSignal: attemptAbortSignal,
        maxOutputTokens: 700,
        maxRetries: 0,
        stopWhen: isStepCount(5),
        toolCallConcurrency: 1,
        timeout: { totalMs: 60_000, firstChunkMs: 15_000, toolMs: 30_000 },
        onChunk({ chunk }) {
          const hasUserVisibleText =
            chunk.type === "text-delta" && chunk.text.length > 0;
          const modelToolStarted = [
            "tool-input-start",
            "tool-input-delta",
            "tool-call",
            "tool-result",
            "tool-error",
          ].includes(chunk.type);
          if (hasUserVisibleText || modelToolStarted) {
            attemptOutputStarted = true;
            assistantTurnStarted = true;
            clearFirstOutputTimeout();
          }
          if (
            !firstChunkReported &&
            (hasUserVisibleText ||
              chunk.type === "tool-input-start" ||
              chunk.type === "tool-call")
          ) {
            firstChunkReported = true;
            reportDiagnostic?.({
              phase: "model_first_output_chunk",
              durationMs: Math.round(performance.now() - generationStartedAt),
              status: "success",
            });
          }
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
          } else if (chunk.type === "finish") {
            clearFirstOutputTimeout();
            reportDiagnostic?.({
              phase,
              durationMs: Math.round(performance.now() - generationStartedAt),
              status: chunk.finishReason === "error" ? "failure" : "success",
            });
          }
        },
        onError({ error }) {
          clearFirstOutputTimeout();
          generationError = error;
          reportDiagnostic?.({
            phase,
            durationMs: Math.round(performance.now() - generationStartedAt),
            status: "failure",
            errorType: error instanceof Error ? error.name : "UnknownError",
            ...getModelErrorDiagnostics(error, attemptModel),
          });
        },
        onAbort({ reason }) {
          clearFirstOutputTimeout();
          if (!(reason instanceof Error) || reason.name !== "TimeoutError") {
            return;
          }
          reportDiagnostic?.({
            phase,
            durationMs: Math.round(performance.now() - generationStartedAt),
            status: "failure",
            errorType: reason.name,
            ...getModelErrorDiagnostics(reason, attemptModel),
          });
        },
      });
      return {
        stream: result.stream,
        usage: result.totalUsage,
        abort: (reason?: unknown) => {
          clearFirstOutputTimeout();
          attemptAbortController.abort(reason);
        },
        get error() {
          return generationError;
        },
      };
    };
    let activeAttempt = createModelAttempt(activeModel, "model_generation");
    let fallbackAttempted = false;
    const fallbackBeforeOutput = async (error?: unknown) => {
      if (
        !fallbackModel ||
        fallbackAttempted ||
        assistantTurnStarted ||
        sideEffectStarted ||
        !isTransientGoogleError(activeAttempt.error ?? error, activeModel) ||
        abortSignal?.aborted
      ) {
        return undefined;
      }

      fallbackAttempted = true;
      const candidate = fallbackModel();
      if (!candidate) return undefined;
      if (
        !isGoogleModel(candidate) ||
        (typeof candidate !== "string" &&
          typeof activeModel !== "string" &&
          candidate.modelId === activeModel.modelId)
      ) {
        throw new Error("The configured fallback model is invalid.");
      }

      reportDiagnostic?.({
        phase: "model_fallback_selected",
        durationMs: 0,
        status: "success",
        ...(typeof candidate === "string"
          ? {}
          : {
              provider: safeIdentifier(candidate.provider),
              modelId: safeIdentifier(candidate.modelId),
            }),
      });
      activeAttempt = createModelAttempt(
        candidate,
        "model_fallback_generation",
      );
      return activeAttempt.stream;
    };
    let closed = false;
    const activeClient = client;
    return {
      kind: "stream",
      stream: activeAttempt.stream,
      tools: prepared.tools,
      enforcedAllergens: prepared.enforcedAllergens,
      fallbackBeforeOutput,
      close: async () => {
        if (closed) return;
        closed = true;
        await activeClient.close();
      },
      get toolCallCount() {
        return toolCallCount;
      },
      get usage() {
        return activeAttempt.usage;
      },
    };
  } catch (error) {
    if (client) {
      await client.close();
    }
    throw error;
  }
}
