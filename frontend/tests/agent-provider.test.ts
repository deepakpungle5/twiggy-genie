import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const providerMocks = vi.hoisted(() => {
  const openaiModel = { provider: "openai" };
  const googleModel = { provider: "google" };
  const openaiProvider = vi.fn(() => openaiModel);
  const googleProvider = vi.fn(() => googleModel);

  return {
    openaiModel,
    googleModel,
    openaiProvider,
    googleProvider,
    createOpenAI: vi.fn(() => openaiProvider),
    createGoogleGenerativeAI: vi.fn(() => googleProvider),
  };
});

vi.mock("@ai-sdk/openai", () => ({
  createOpenAI: providerMocks.createOpenAI,
}));

vi.mock("@ai-sdk/google", () => ({
  createGoogleGenerativeAI: providerMocks.createGoogleGenerativeAI,
}));

import {
  createFallbackLanguageModel,
  createLanguageModel,
  LanguageModelConfigurationError,
} from "@/lib/agent";

describe("chat provider selection", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv("LLM_PROVIDER", "");
    vi.stubEnv("LLM_API_KEY", "unit-test-api-key");
    vi.stubEnv("LLM_MODEL", "unit-test-model");
    vi.stubEnv("LLM_FALLBACK_MODEL", "");
    vi.stubEnv("LLM_BASE_URL", "");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("defaults to Gemini 3.8 Flash when provider and model are unset", () => {
    delete process.env.LLM_PROVIDER;
    delete process.env.LLM_MODEL;

    expect(createLanguageModel()).toBe(providerMocks.googleModel);
    expect(providerMocks.createGoogleGenerativeAI).toHaveBeenCalledWith({
      apiKey: "unit-test-api-key",
    });
    expect(providerMocks.googleProvider).toHaveBeenCalledWith(
      "gemini-3.8-flash",
    );
    expect(providerMocks.createOpenAI).not.toHaveBeenCalled();
  });

  it("selects OpenAI explicitly and preserves its custom base URL", () => {
    vi.stubEnv("LLM_PROVIDER", "openai");
    vi.stubEnv("LLM_MODEL", " openai-test-model ");
    vi.stubEnv("LLM_BASE_URL", "https://openai-compatible.example/v1///");

    expect(createLanguageModel()).toBe(providerMocks.openaiModel);
    expect(providerMocks.createOpenAI).toHaveBeenCalledWith({
      apiKey: "unit-test-api-key",
      baseURL: "https://openai-compatible.example/v1",
    });
    expect(providerMocks.openaiProvider).toHaveBeenCalledWith(
      " openai-test-model ",
    );
  });

  it("selects Google with the existing key and Gemini model ID", () => {
    vi.stubEnv("LLM_PROVIDER", "google");
    vi.stubEnv("LLM_MODEL", " gemini-test-model ");

    expect(createLanguageModel()).toBe(providerMocks.googleModel);
    expect(providerMocks.createGoogleGenerativeAI).toHaveBeenCalledWith({
      apiKey: "unit-test-api-key",
    });
    expect(providerMocks.googleProvider).toHaveBeenCalledWith(
      " gemini-test-model ",
    );
    expect(providerMocks.createOpenAI).not.toHaveBeenCalled();
  });

  it("creates only an explicitly configured Google fallback model", () => {
    vi.stubEnv("LLM_PROVIDER", "google");
    vi.stubEnv("LLM_MODEL", "gemini-3.8-flash");
    vi.stubEnv("LLM_FALLBACK_MODEL", " gemini-3.6-flash ");

    expect(createFallbackLanguageModel()).toBe(providerMocks.googleModel);
    expect(providerMocks.googleProvider).toHaveBeenCalledWith(
      "gemini-3.6-flash",
    );
    expect(providerMocks.createOpenAI).not.toHaveBeenCalled();
  });

  it("does not choose a fallback model implicitly", () => {
    vi.stubEnv("LLM_PROVIDER", "google");

    expect(createFallbackLanguageModel()).toBeUndefined();
    expect(providerMocks.createGoogleGenerativeAI).not.toHaveBeenCalled();
  });

  it("does not enable Gemini fallback while OpenAI is selected", () => {
    vi.stubEnv("LLM_PROVIDER", "openai");
    vi.stubEnv("LLM_FALLBACK_MODEL", "gemini-3.6-flash");

    expect(createFallbackLanguageModel()).toBeUndefined();
    expect(providerMocks.createGoogleGenerativeAI).not.toHaveBeenCalled();
  });

  it("rejects a fallback model identical to the primary model", () => {
    vi.stubEnv("LLM_PROVIDER", "google");
    vi.stubEnv("LLM_MODEL", "gemini-3.6-flash");
    vi.stubEnv("LLM_FALLBACK_MODEL", "gemini-3.6-flash");

    expect(() => createFallbackLanguageModel()).toThrow(
      LanguageModelConfigurationError,
    );
    expect(providerMocks.createGoogleGenerativeAI).not.toHaveBeenCalled();
  });

  it.each([
    ["LLM_API_KEY", ""],
    ["LLM_MODEL", ""],
  ])("rejects a missing %s for OpenAI", (name, value) => {
    vi.stubEnv("LLM_PROVIDER", "openai");
    vi.stubEnv(name, value);

    expect(() => createLanguageModel()).toThrow(
      LanguageModelConfigurationError,
    );
    expect(() => createLanguageModel()).toThrow(
      "The language model is not configured.",
    );
    expect(providerMocks.createOpenAI).not.toHaveBeenCalled();
    expect(providerMocks.createGoogleGenerativeAI).not.toHaveBeenCalled();
  });

  it("rejects unsupported provider values without exposing the value", () => {
    vi.stubEnv("LLM_PROVIDER", "unsupported-provider");

    expect(() => createLanguageModel()).toThrow(
      'LLM_PROVIDER must be "openai" or "google".',
    );
    expect(providerMocks.createOpenAI).not.toHaveBeenCalled();
    expect(providerMocks.createGoogleGenerativeAI).not.toHaveBeenCalled();
  });

  it("rejects an OpenAI base URL when Google is selected", () => {
    vi.stubEnv("LLM_PROVIDER", "google");
    vi.stubEnv("LLM_BASE_URL", "https://openai-compatible.example/v1");

    expect(() => createLanguageModel()).toThrow(
      'LLM_BASE_URL cannot be used with LLM_PROVIDER="google".',
    );
    expect(providerMocks.createGoogleGenerativeAI).not.toHaveBeenCalled();
  });
});
