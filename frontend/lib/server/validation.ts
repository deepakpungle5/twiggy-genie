type JsonObject = Record<string, unknown>;

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasOnlyKeys(value: JsonObject, allowed: readonly string[]) {
  return Object.keys(value).every((key) => allowed.includes(key));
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

export function validateCartItem(value: unknown): string | null {
  if (
    !isObject(value) ||
    !hasOnlyKeys(value, [
      "restaurant_id",
      "dish_id",
      "quantity",
      "mode",
      "exclude_allergens",
      "max_total",
    ])
  ) {
    return "Cart item must be an object.";
  }
  const quantity = value.quantity === undefined ? 1 : value.quantity;
  const mode = value.mode === undefined ? "add" : value.mode;
  const restrictionsOnly =
    value.restaurant_id === undefined &&
    value.dish_id === undefined &&
    mode === "set" &&
    quantity === 0 &&
    Array.isArray(value.exclude_allergens) &&
    value.exclude_allergens.length > 0;

  if (!restrictionsOnly && (
    typeof value.dish_id !== "string" ||
    value.dish_id.length < 1 ||
    value.dish_id.length > 36
  )) {
    return "A dish ID is required.";
  }
  if (
    value.restaurant_id !== undefined &&
    (typeof value.restaurant_id !== "string" ||
      value.restaurant_id.length < 1 ||
      value.restaurant_id.length > 36)
  ) {
    return "Restaurant ID must be a string.";
  }
  if (
    value.dish_id !== undefined &&
    (typeof value.dish_id !== "string" ||
      value.dish_id.length < 1 ||
      value.dish_id.length > 36)
  ) {
    return "Dish ID must be a string.";
  }
  if (mode !== "add" && mode !== "set") {
    return "Mode must be add or set.";
  }
  if (
    typeof quantity !== "number" ||
    !Number.isInteger(quantity) ||
    quantity < 0 ||
    quantity > 99 ||
    (mode === "add" && quantity === 0)
  ) {
    return "Quantity must be an integer from 1 to 99 for add, or 0 to 99 for set.";
  }
  if (
    value.exclude_allergens !== undefined &&
    (!Array.isArray(value.exclude_allergens) ||
      value.exclude_allergens.length > 100 ||
      !value.exclude_allergens.every(
        (item) =>
          typeof item === "string" &&
          item.trim().length > 0 &&
          item.trim().length <= 80,
      ))
  ) {
    return "Allergen exclusions must be non-empty strings.";
  }
  if (
    value.max_total !== undefined &&
    (typeof value.max_total !== "number" ||
      !Number.isFinite(value.max_total) ||
      value.max_total < 0)
  ) {
    return "Maximum total must be a non-negative number.";
  }
  return null;
}

export function validateQuantityUpdate(value: unknown): string | null {
  if (
    !isObject(value) ||
    !hasOnlyKeys(value, ["quantity"]) ||
    typeof value.quantity !== "number" ||
    !Number.isInteger(value.quantity) ||
    value.quantity < 1 ||
    value.quantity > 99
  ) {
    return "Quantity must be an integer from 1 to 99.";
  }
  return null;
}

export function validateChatAllergenSafetyUpdate(value: unknown): string | null {
  if (
    !isObject(value) ||
    !hasOnlyKeys(value, ["unsupported_allergens"]) ||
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

export function isUuid(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
    value,
  );
}
