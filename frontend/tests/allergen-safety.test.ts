import { describe, expect, it } from "vitest";

import { UNSUPPORTED_ALLERGEN_CLEAR_WARNING } from "@/lib/allergen-safety";

describe("unsupported-allergen clear warning", () => {
  it("states that data cannot verify the allergen and limits when to continue", () => {
    expect(UNSUPPORTED_ALLERGEN_CLEAR_WARNING).toBe(
      "Our data cannot verify this allergen. If you continue, ordering will proceed without that allergen check. Continue only if this is not a medical allergy.",
    );
  });
});
