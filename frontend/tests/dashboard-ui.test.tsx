import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { AuthForm } from "@/components/auth-form";
import {
  CatalogPagination,
  nextVisibleRestaurantCount,
  ProfileDetails,
  RESTAURANT_PAGE_SIZE,
  visibleCatalogResults,
} from "@/components/dashboard-ui";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), refresh: vi.fn() }),
}));

describe("dashboard UI", () => {
  it("shows only the first five fetched restaurants by default", () => {
    const restaurants = Array.from({ length: 12 }, (_, index) => `Restaurant ${index + 1}`);
    expect(RESTAURANT_PAGE_SIZE).toBe(5);
    expect(nextVisibleRestaurantCount(5, 12)).toBe(10);
    expect(nextVisibleRestaurantCount(10, 12)).toBe(12);
    expect(visibleCatalogResults(restaurants, RESTAURANT_PAGE_SIZE)).toEqual(
      restaurants.slice(0, 5),
    );
    expect(renderToStaticMarkup(
      <CatalogPagination
        visibleCount={5}
        total={12}
        loading={false}
        onShowMore={vi.fn()}
        onShowLess={vi.fn()}
      />,
    )).toContain("Show More");
  });

  it("offers Show Less after expanding and hides Show More at the end", () => {
    const expanded = renderToStaticMarkup(
      <CatalogPagination
        visibleCount={10}
        total={12}
        loading={false}
        onShowMore={vi.fn()}
        onShowLess={vi.fn()}
      />,
    );
    expect(expanded).toContain("Show More");
    expect(expanded).toContain("Show Less");

    const allVisible = renderToStaticMarkup(
      <CatalogPagination
        visibleCount={12}
        total={12}
        loading={false}
        onShowMore={vi.fn()}
        onShowLess={vi.fn()}
      />,
    );
    expect(allVisible).not.toContain("Show More");
    expect(allVisible).toContain("Show Less");
  });

  it("renders the shared brand navbar on login and registration forms", () => {
    const login = renderToStaticMarkup(<AuthForm mode="login" />);
    const registration = renderToStaticMarkup(<AuthForm mode="signup" />);
    for (const markup of [login, registration]) {
      expect(markup).toContain("Twiggy Genie");
      expect(markup).toContain("Switch to dark theme");
      expect(markup).not.toContain("Round 2: India AI Open");
      expect(markup).toContain("YOUR TABLE, YOUR RULES");
      expect(markup).toContain("Good food.");
      expect(markup).toContain("Thoughtfully found.");
      expect(markup).toContain("Real menus. Clear choices. Always your call.");
    }
  });

  it("renders saved profile details and graceful empty-value labels", () => {
    const populated = renderToStaticMarkup(
      <ProfileDetails
        profile={{
          name: "Asha",
          city: "Pune",
          diet: "veg",
          email: "asha@example.test",
          allergens: ["tree_nut"],
          budget: 750,
        }}
      />,
    );
    expect(populated).toContain("Profile Name");
    expect(populated).toContain("Asha");
    expect(populated).toContain("Pune");
    expect(populated).toContain("Veg");
    expect(populated).toContain("asha@example.test");
    expect(populated).toContain("tree nut");
    expect(populated).toContain("₹");

    const empty = renderToStaticMarkup(
      <ProfileDetails
        profile={{
          name: null,
          city: null,
          diet: null,
          email: null,
          allergens: [],
          budget: null,
        }}
      />,
    );
    expect(empty).toContain("None");
    expect(empty).toContain("Not provided");
  });

  it("uses authenticated profile data behind the dashboard Profile tab", () => {
    const dashboard = readFileSync(
      new URL("../components/commerce-dashboard.tsx", import.meta.url),
      "utf8",
    );
    expect(dashboard).toContain('role="tab"');
    expect(dashboard).toMatch(/Profile\s*<\/button>/);
    expect(dashboard).toContain('fetch("/api/auth/me"');
    expect(dashboard).toContain("name: profileName?.trim() ?? null");
  });

  it("removes the tool-trace UI while retaining chat and order confirmation", () => {
    const dashboard = readFileSync(
      new URL("../components/commerce-dashboard.tsx", import.meta.url),
      "utf8",
    );
    const styles = readFileSync(
      new URL("../app/globals.css", import.meta.url),
      "utf8",
    );
    expect(dashboard).not.toMatch(/MCPToolTrace|MCP tool trace|No tool activity yet/);
    expect(styles).not.toMatch(/mcp-tool-trace|tool-trace-/);
    expect(dashboard).toContain("Genie Web Agent");
    expect(dashboard).toContain("/api/orders/confirm");
    expect(dashboard).toContain("Confirm order");
  });
});
