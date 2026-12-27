import type { ModelMessage } from "ai";

export type ChatHistoryBudget = {
  maxMessages: number;
  maxTokens: number;
  maxRequestBytes: number;
};

const MAX_HISTORY_MESSAGES = 20;
const MAX_HISTORY_TOKENS = 8_000;
const MAX_CHAT_REQUEST_BYTES = 48_000;

function readBudgetValue(
  name: string,
  value: string | undefined,
  fallback: number,
  maximum: number,
) {
  if (value === undefined || value.trim() === "") return fallback;
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed < 1 || parsed > maximum) {
    throw new Error(`${name} must be an integer between 1 and ${maximum}.`);
  }
  return parsed;
}

export const DEFAULT_CHAT_HISTORY_BUDGET: ChatHistoryBudget = {
  maxMessages: readBudgetValue(
    "NEXT_PUBLIC_CHAT_HISTORY_MAX_MESSAGES",
    process.env.NEXT_PUBLIC_CHAT_HISTORY_MAX_MESSAGES,
    MAX_HISTORY_MESSAGES,
    MAX_HISTORY_MESSAGES,
  ),
  maxTokens: readBudgetValue(
    "NEXT_PUBLIC_CHAT_HISTORY_MAX_TOKENS",
    process.env.NEXT_PUBLIC_CHAT_HISTORY_MAX_TOKENS,
    MAX_HISTORY_TOKENS,
    MAX_HISTORY_TOKENS,
  ),
  maxRequestBytes: MAX_CHAT_REQUEST_BYTES,
};

export class ChatHistoryBudgetError extends Error {
  constructor() {
    super(
      "A pending tool interaction or the latest message exceeds the chat history budget. Start a new chat or retry after the tool finishes.",
    );
    this.name = "ChatHistoryBudgetError";
  }
}

type UIHistoryMessage = {
  role: string;
  parts: unknown[];
};

type MessageGroup<T> = {
  messages: T[];
  containsIncompleteToolCall: boolean;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function containsIncompleteToolCall(messages: UIHistoryMessage[]) {
  return messages.some((message) =>
    message.parts.some((part) => {
      if (!isRecord(part) || typeof part.type !== "string") return false;
      if (part.type !== "dynamic-tool" && !part.type.startsWith("tool-")) {
        return false;
      }
      return !["output-available", "output-error", "output-denied"].includes(
        String(part.state),
      );
    }),
  );
}

function groupByUserTurn<T extends UIHistoryMessage>(messages: T[]) {
  const groups: MessageGroup<T>[] = [];
  for (const message of messages) {
    if (message.role === "user" || groups.length === 0) {
      groups.push({ messages: [message], containsIncompleteToolCall: false });
    } else {
      groups[groups.length - 1].messages.push(message);
    }
  }
  for (const group of groups) {
    group.containsIncompleteToolCall = containsIncompleteToolCall(
      group.messages,
    );
  }
  return groups;
}

function measureRequest(
  messages: unknown[],
  additionalBody: Record<string, unknown> = {},
) {
  const body = JSON.stringify({ ...additionalBody, messages });
  const bytes = new TextEncoder().encode(body).length;
  return { bytes, estimatedTokens: Math.ceil(bytes / 4) };
}

function fitsBudget(
  messages: unknown[],
  budget: ChatHistoryBudget,
  additionalBody: Record<string, unknown> = {},
): boolean {
  const measured = measureRequest(messages, additionalBody);
  return (
    messages.length <= budget.maxMessages &&
    measured.estimatedTokens <= budget.maxTokens &&
    measured.bytes <= budget.maxRequestBytes
  );
}

export function boundUIChatHistory<T extends UIHistoryMessage>(
  messages: T[],
  budget: ChatHistoryBudget = DEFAULT_CHAT_HISTORY_BUDGET,
  additionalBody: Record<string, unknown> = {},
): T[] {
  if (
    messages.length === 0 ||
    messages[messages.length - 1]?.role !== "user"
  ) {
    throw new Error("Chat history must end with the latest user message.");
  }

  const groups = groupByUserTurn(messages);
  const selectedGroups = new Set<number>([groups.length - 1]);
  for (let index = 0; index < groups.length - 1; index += 1) {
    if (groups[index].containsIncompleteToolCall) {
      selectedGroups.add(index);
    }
  }

  const flattenSelected = () =>
    groups.flatMap((group, index) =>
      selectedGroups.has(index) ? group.messages : [],
    );
  if (!fitsBudget(flattenSelected(), budget, additionalBody)) {
    throw new ChatHistoryBudgetError();
  }

  for (let index = groups.length - 2; index >= 0; index -= 1) {
    if (selectedGroups.has(index)) continue;
    selectedGroups.add(index);
    if (!fitsBudget(flattenSelected(), budget, additionalBody)) {
      selectedGroups.delete(index);
      break;
    }
  }

  return flattenSelected();
}

export function boundModelChatHistory(
  messages: ModelMessage[],
  budget: ChatHistoryBudget = DEFAULT_CHAT_HISTORY_BUDGET,
): ModelMessage[] {
  const lastMessage = messages[messages.length - 1];
  if (!lastMessage || lastMessage.role !== "user") {
    throw new Error("Model chat history must end with the latest user message.");
  }

  const systemMessages = messages.filter((message) => message.role === "system");
  const turns: ModelMessage[][] = [];
  let currentTurn: ModelMessage[] | undefined;
  for (const message of messages) {
    if (message.role === "system") continue;
    if (message.role === "user") {
      if (currentTurn?.some((part) => part.role === "assistant")) {
        turns.push(currentTurn);
      }
      currentTurn = [message];
      continue;
    }
    currentTurn?.push(message);
  }
  if (currentTurn) {
    turns.push(currentTurn);
  }

  const selectedTurns: ModelMessage[][] = [turns[turns.length - 1]];
  const flattenSelected = () => selectedTurns.flat();
  if (!fitsBudget(flattenSelected(), budget)) {
    throw new ChatHistoryBudgetError();
  }

  for (let index = turns.length - 2; index >= 0; index -= 1) {
    const candidate = [turns[index], ...selectedTurns].flat();
    if (!fitsBudget(candidate, budget)) break;
    selectedTurns.unshift(turns[index]);
  }

  return [...systemMessages, ...flattenSelected()];
}
