type JsonObject = Record<string, unknown>;

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isEmail(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length <= 254 &&
    /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)
  );
}

function isProfile(value: JsonObject): boolean {
  return (
    ["veg", "jain", "eggetarian", "nonveg"].includes(String(value.diet)) &&
    Array.isArray(value.allergens) &&
    value.allergens.every((item) => typeof item === "string" && item.length > 0) &&
    typeof value.city === "string" &&
    value.city.trim().length > 0 &&
    typeof value.budget === "number" &&
    Number.isFinite(value.budget) &&
    value.budget > 0
  );
}

export function validateLogin(value: unknown): string | null {
  if (!isObject(value) || !isEmail(value.email)) {
    return "Enter a valid email address.";
  }
  if (
    typeof value.password !== "string" ||
    value.password.length < 8 ||
    value.password.length > 100
  ) {
    return "Password must be between 8 and 100 characters.";
  }
  return null;
}

export function validateSignup(value: unknown): string | null {
  if (!isObject(value) || !isEmail(value.email)) {
    return "Enter a valid email address.";
  }
  if (
    typeof value.password !== "string" ||
    value.password.length < 8 ||
    value.password.length > 100
  ) {
    return "Password must be between 8 and 100 characters.";
  }
  if (!isProfile(value)) {
    return "Check your diet, allergens, city, and positive budget.";
  }
  if (
    value.address !== undefined &&
    (typeof value.address !== "string" || value.address.length > 200)
  ) {
    return "Address must be 200 characters or fewer.";
  }
  return null;
}

export function validateEvaluationProfile(value: unknown): string | null {
  if (!isObject(value) || !isProfile(value)) {
    return "Check your diet, allergens, city, and positive budget.";
  }
  return null;
}

export function validateChatAllergenSafetyUpdate(value: unknown): string | null {
  if (
    !isObject(value) ||
    !Array.isArray(value.unsupported_allergens) ||
    value.unsupported_allergens.length > 32 ||
    !value.unsupported_allergens.every(
      (item) =>
        typeof item === "string" &&
        item.trim().length > 0 &&
        item.trim().length <= 80 &&
        /^[a-z0-9][a-z0-9 _-]*$/i.test(item.trim()),
    )
  ) {
    return "Unsupported allergen restrictions are invalid.";
  }
  return null;
}
