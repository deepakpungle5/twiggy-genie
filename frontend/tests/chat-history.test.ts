import { describe, expect, it } from "vitest";

import {
  boundModelChatHistory,
  boundUIChatHistory,
  ChatHistoryBudgetError,
  type ChatHistoryBudget,
} from "@/lib/chat-history";

const budget: ChatHistoryBudget = {
  maxMessages: 20,
  maxTokens: 8_000,
  maxRequestBytes: 48_000,
};

function message(role: string, parts: unknown[], id: string) {
  return { id, role, parts };
}

describe("bounded UI chat history", () => {
  it("keeps normal short conversations unchanged", () => {
    const messages = [
      message("user", [{ type: "text", text: "Find dinner." }], "u1"),
      message("assistant", [{ type: "text", text: "Any cuisine?" }], "a1"),
      message("user", [{ type: "text", text: "Vegetarian." }], "u2"),
    ];

    expect(boundUIChatHistory(messages)).toEqual(messages);
  });

  it("bounds long conversations while preserving the newest user message", () => {
    const messages = Array.from({ length: 19 }, (_, index) => [
      message("user", [{ type: "text", text: `Question ${index}` }], `u${index}`),
      message("assistant", [{ type: "text", text: `Answer ${index}` }], `a${index}`),
    ]).flat();
    const latest = message(
      "user",
      [{ type: "text", text: "Find vegetarian restaurants in Bengaluru." }],
      "latest",
    );
    messages.push(latest);

    const bounded = boundUIChatHistory(messages, {
      ...budget,
      maxMessages: 5,
    });

    expect(bounded.length).toBeLessThanOrEqual(5);
    expect(bounded[bounded.length - 1]).toEqual(latest);
    expect(bounded.some(({ id }) => id === "u0")).toBe(false);
  });

  it("drops an oversized completed tool-result turn as a whole", () => {
    const oldTurn = [
      message("user", [{ type: "text", text: "Search for restaurants." }], "u1"),
      message(
        "assistant",
        [
          {
            type: "tool-search_restaurants",
            state: "output-available",
            input: {},
            output: { results: "restaurant result ".repeat(1_000) },
          },
        ],
        "a1",
      ),
    ];
    const latest = message("user", [{ type: "text", text: "Thanks." }], "u2");

    expect(
      boundUIChatHistory([...oldTurn, latest], {
        ...budget,
        maxRequestBytes: 1_000,
      }),
    ).toEqual([latest]);
  });

  it("preserves incomplete tool interactions and fails rather than pruning them", () => {
    const pendingTurn = [
      message("user", [{ type: "text", text: "Search for restaurants." }], "u1"),
      message(
        "assistant",
        [
          {
            type: "tool-search_restaurants",
            state: "input-available",
            input: {},
          },
        ],
        "a1",
      ),
    ];
    const latest = message("user", [{ type: "text", text: "Continue." }], "u2");

    expect(boundUIChatHistory([...pendingTurn, latest])).toEqual([
      ...pendingTurn,
      latest,
    ]);
    expect(() =>
      boundUIChatHistory([...pendingTurn, latest], {
        ...budget,
        maxMessages: 2,
      }),
    ).toThrow(ChatHistoryBudgetError);
  });

  it("does not truncate the latest user message when it exceeds the budget", () => {
    const latest = message(
      "user",
      [{ type: "text", text: "important ".repeat(500) }],
      "latest",
    );

    expect(() =>
      boundUIChatHistory([latest], {
        ...budget,
        maxRequestBytes: 100,
      }),
    ).toThrow(ChatHistoryBudgetError);
  });
});

describe("bounded model chat history", () => {
  const modelMessage = (role: "user" | "assistant" | "system", content: string) =>
    ({ role, content }) as const;

  it("drops the complete oldest turn and keeps complete recent turns", () => {
    const oldTurn = [
      modelMessage("user", "Old question."),
      modelMessage("assistant", "Old answer."),
    ];
    const recentTurn = [
      modelMessage("user", "Recent question."),
      modelMessage("assistant", "Recent answer."),
    ];
    const latest = modelMessage("user", "Latest question.");

    expect(
      boundModelChatHistory([...oldTurn, ...recentTurn, latest], {
        ...budget,
        maxMessages: 3,
      }),
    ).toEqual([...recentTurn, latest]);
  });

  it("never retains an assistant response without its user message", () => {
    const messages = [
      modelMessage("assistant", "Orphan before any user."),
      modelMessage("user", "Interrupted question without a response."),
      modelMessage("user", "Older question."),
      modelMessage("assistant", "Older answer."),
      modelMessage("user", "Latest question."),
    ];

    expect(
      boundModelChatHistory(messages, { ...budget, maxMessages: 1 }),
    ).toEqual([modelMessage("user", "Latest question.")]);
  });

  it("drops an incomplete historical user turn", () => {
    const messages = [
      modelMessage("user", "Question that never received a response."),
      modelMessage("user", "Latest question."),
    ];

    expect(boundModelChatHistory(messages)).toEqual([
      modelMessage("user", "Latest question."),
    ]);
  });

  it("keeps consecutive assistant messages with their originating user turn", () => {
    const turn = [
      modelMessage("user", "Question."),
      modelMessage("assistant", "First response part."),
      modelMessage("assistant", "Second response part."),
    ];
    const latest = modelMessage("user", "Next question.");

    expect(
      boundModelChatHistory([...turn, latest], {
        ...budget,
        maxMessages: 4,
      }),
    ).toEqual([...turn, latest]);
    expect(
      boundModelChatHistory([...turn, latest], {
        ...budget,
        maxMessages: 3,
      }),
    ).toEqual([latest]);
  });

  it("preserves system instructions separately from the conversation budget", () => {
    const system = modelMessage("system", "Keep recommendations safe.");
    const latest = modelMessage("user", "Find dinner.");

    expect(
      boundModelChatHistory([system, latest], {
        ...budget,
        maxMessages: 1,
      }),
    ).toEqual([system, latest]);
  });

  it("rejects an oversized latest user message without truncating it", () => {
    const latest = modelMessage("user", "Important request. ".repeat(100));

    expect(() =>
      boundModelChatHistory([latest], {
        ...budget,
        maxRequestBytes: 100,
      }),
    ).toThrow(ChatHistoryBudgetError);
  });
});
