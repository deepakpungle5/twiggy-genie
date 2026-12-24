"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";

import { ProfileFields, ProfileFieldsValue } from "@/components/profile-fields";

const initialProfile: ProfileFieldsValue = {
  diet: "veg",
  allergens: "",
  city: "Pune",
  budget: "500",
};

export function QuickStartForm() {
  const router = useRouter();
  const [profile, setProfile] = useState(initialProfile);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    setPending(true);
    setError("");

    try {
      const response = await fetch("/api/eval/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          diet: profile.diet,
          allergens: profile.allergens
            .split(",")
            .map((item) => item.trim())
            .filter(Boolean),
          city: profile.city,
          budget: Number(profile.budget),
        }),
      });
      const result = await response.json();
      if (!response.ok) {
        setError(
          typeof result.detail === "string"
            ? result.detail
            : "Check your profile and try again.",
        );
        return;
      }
      router.replace("/");
      router.refresh();
    } catch {
      setError("Could not reach Twiggy Genie. Check your connection and retry.");
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="auth-shell auth-shell-compact">
      <section className="auth-story" aria-label="Twiggy Genie quick start">
        <Link className="brand-lockup" href="/">
          <span className="brand-mark" aria-hidden="true">t</span>
          <span>Twiggy Genie</span>
        </Link>
        <div className="story-copy">
          <span className="eyebrow">A QUICK TASTE</span>
          <h1>Start with a<br />fresh profile.</h1>
          <p>Get a secure demo session without creating an account.</p>
        </div>
        <div className="story-foot"><span className="status-dot" />Demo access expires after 24 hours.</div>
      </section>
      <section className="auth-panel">
        <div className="auth-card">
          <div className="mobile-brand brand-lockup">
            <span className="brand-mark" aria-hidden="true">t</span>
            <span>Twiggy Genie</span>
          </div>
          <span className="eyebrow">QUICK START</span>
          <h2>Your food profile</h2>
          <p className="auth-intro">Choose a dataset city and tell us what to keep in mind.</p>
          <form className="auth-form" onSubmit={submit}>
            <ProfileFields value={profile} onChange={setProfile} />
            {error && <p className="form-error" role="alert">{error}</p>}
            <button className="button button-primary auth-submit" disabled={pending} type="submit">
              {pending ? "Creating profile…" : "Continue to Twiggy Genie"}
              {!pending && <span aria-hidden="true">↗</span>}
            </button>
          </form>
          <p className="auth-switch">
            Have an account? <Link href="/login">Sign in</Link>
          </p>
        </div>
      </section>
    </main>
  );
}
