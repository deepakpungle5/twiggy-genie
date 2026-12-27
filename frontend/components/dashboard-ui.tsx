"use client";

import Link from "next/link";
import { ReactNode } from "react";
import { ThemeToggle } from "@/components/theme-toggle";

export const RESTAURANT_PAGE_SIZE = 5;

export function visibleCatalogResults<T>(items: T[], visibleCount: number) {
  return items.slice(0, visibleCount);
}

export function nextVisibleRestaurantCount(visibleCount: number, total: number) {
  return Math.min(visibleCount + RESTAURANT_PAGE_SIZE, total);
}

export function CatalogPagination({
  visibleCount,
  total,
  loading,
  onShowMore,
  onShowLess,
}: {
  visibleCount: number;
  total: number;
  loading: boolean;
  onShowMore: () => void;
  onShowLess: () => void;
}) {
  if (total === 0) return null;

  return (
    <div className="catalog-pagination" aria-label="Restaurant pagination">
      <span>Showing {Math.min(visibleCount, total)} of {total} matching restaurants</span>
      <div className="catalog-pagination-actions">
        {visibleCount < total && (
          <button
            className="button button-secondary button-small"
            type="button"
            disabled={loading}
            onClick={onShowMore}
          >
            {loading ? "Loading…" : "Show More"}
          </button>
        )}
        {visibleCount > RESTAURANT_PAGE_SIZE && (
          <button
            className="button button-secondary button-small"
            type="button"
            disabled={loading}
            onClick={onShowLess}
          >
            Show Less
          </button>
        )}
      </div>
    </div>
  );
}

export type DashboardProfileDetails = {
  name: string | null;
  city: string | null;
  diet: string | null;
  email: string | null;
  allergens: string[];
  budget: number | null;
};

function displayValue(value: string | null) {
  return value?.trim() || "Not provided";
}

function formatDiet(value: string | null) {
  if (!value) return "Not provided";
  const labels: Record<string, string> = {
    veg: "Veg",
    jain: "Jain",
    eggetarian: "Eggetarian",
    nonveg: "Non-veg",
  };
  return labels[value.toLowerCase()] ?? value;
}

function formatBudget(value: number | null) {
  if (value === null || !Number.isFinite(value)) return "Not provided";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(value);
}

export function ProfileDetails({ profile }: { profile: DashboardProfileDetails }) {
  const fields = [
    ["Profile Name", displayValue(profile.name)],
    ["City", displayValue(profile.city)],
    ["Diet", formatDiet(profile.diet)],
    ["Email", displayValue(profile.email)],
    [
      "Allergens",
      profile.allergens.length
        ? profile.allergens.map((allergen) => allergen.replaceAll("_", " ")).join(", ")
        : "None",
    ],
    ["Budget", formatBudget(profile.budget)],
  ];

  return (
    <section className="panel profile-details" aria-labelledby="profile-details-title">
      <div className="panel-heading">
        <div>
          <h2 id="profile-details-title">Profile details</h2>
          <p>Saved preferences from your account.</p>
        </div>
      </div>
      <dl>
        {fields.map(([label, value]) => (
          <div className="profile-detail-row" key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function BrandNavbar({
  children,
  className = "",
}: {
  children?: ReactNode;
  className?: string;
}) {
  return (
    <header className={`app-navbar ${className}`.trim()}>
      <Link className="dashboard-brand" href="/" aria-label="Twiggy Genie home">
        <span className="brand-mark" aria-hidden="true">t</span>
        <span className="brand-copy">
          <strong>Twiggy Genie</strong>
        </span>
      </Link>
      <div className="header-actions">
        {children}
        <ThemeToggle />
      </div>
    </header>
  );
}
