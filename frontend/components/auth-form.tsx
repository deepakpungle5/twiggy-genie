"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useState } from "react";

import { ProfileFields, ProfileFieldsValue } from "@/components/profile-fields";

type Props = {
  mode: "login" | "signup";
};

const initialProfile: ProfileFieldsValue = {
  diet: "veg",
  allergens: "",
  city: "Pune",
  budget: "500",
};

function getErrorMessage(body: unknown) {
  if (
    typeof body === "object" &&
    body !== null &&
    "detail" in body &&
    typeof body.detail === "string"
  ) {
    return body.detail;
  }
  return "We couldn’t complete that request. Please try again.";
}

export function AuthForm({ mode }: Props) {
  const router = useRouter();
  const [profile, setProfile] = useState(initialProfile);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [address, setAddress] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const isSignup = mode === "signup";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    setPending(true);
    setError("");

    const body = {
      email: email.trim(),
      password,
      ...(isSignup
        ? {
            diet: profile.diet,
            allergens: profile.allergens
              .split(",")
              .map((item) => item.trim())
              .filter(Boolean),
            city: profile.city,
            budget: Number(profile.budget),
            address: address.trim() || undefined,
          }
        : {}),
    };

    try {
      const response = await fetch(`/api/auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const payload: unknown = await response.json();
      if (!response.ok) {
        setError(getErrorMessage(payload));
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
    <main className="auth-shell">
      <section className="auth-story" aria-label="About Twiggy Genie">
        <Link className="brand-lockup" href="/">
          <span className="brand-mark" aria-hidden="true">t</span>
          <span>Twiggy Genie</span>
        </Link>
        <div className="story-copy">
          <span className="eyebrow">YOUR TABLE, YOUR RULES</span>
          <h1>Good food.<br />Thoughtfully found.</h1>
          <p>Tell us what you love, what you avoid, and where you are. We’ll take it from there.</p>
        </div>
        <div className="story-foot">
          <span className="status-dot" />
          Real menus. Clear choices. Always your call.
        </div>
      </section>

      <section className="auth-panel">
        <div className="auth-card">
          <div className="mobile-brand brand-lockup">
            <span className="brand-mark" aria-hidden="true">t</span>
            <span>Twiggy Genie</span>
          </div>
          <span className="eyebrow">{isSignup ? "LET’S GET STARTED" : "WELCOME BACK"}</span>
          <h2>{isSignup ? "Create your account" : "Sign in to your table"}</h2>
          <p className="auth-intro">
            {isSignup
              ? "Set your food preferences once. Your assistant will keep them in mind."
              : "Your preferences and cart are right where you left them."}
          </p>

          <form className="auth-form" onSubmit={submit}>
            <label className="form-field">
              <span>Email address</span>
              <input
                autoComplete="email"
                maxLength={254}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="you@example.com"
                required
                type="email"
                value={email}
              />
            </label>
            <label className="form-field">
              <span>Password</span>
              <input
                autoComplete={isSignup ? "new-password" : "current-password"}
                maxLength={100}
                minLength={8}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="At least 8 characters"
                required
                type="password"
                value={password}
              />
            </label>

            {isSignup && (
              <>
                <ProfileFields value={profile} onChange={setProfile} />
                <label className="form-field">
                  <span>Delivery address <small>Optional</small></span>
                  <input
                    autoComplete="street-address"
                    maxLength={200}
                    onChange={(event) => setAddress(event.target.value)}
                    placeholder="Add a delivery address"
                    value={address}
                  />
                </label>
              </>
            )}

            {error && <p className="form-error" role="alert">{error}</p>}
            <button className="button button-primary auth-submit" disabled={pending} type="submit">
              {pending ? "Please wait…" : isSignup ? "Create account" : "Sign in"}
              {!pending && <span aria-hidden="true">↗</span>}
            </button>
          </form>

          <p className="auth-switch">
            {isSignup ? "Already have an account?" : "New to Twiggy Genie?"}{" "}
            <Link href={isSignup ? "/login" : "/signup"}>
              {isSignup ? "Sign in" : "Create account"}
            </Link>
          </p>
          <Link className="quick-start-link" href="/quick-start">
            Try a quick-start profile for a demo <span aria-hidden="true">→</span>
          </Link>
        </div>
      </section>
    </main>
  );
}
