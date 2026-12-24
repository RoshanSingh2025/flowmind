"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2, Workflow } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { authApi } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);

    try {
      if (mode === "login") {
        await authApi.login(email || username, password);
      } else {
        await authApi.register(email, username, password);
      }
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <main className="relative min-h-screen overflow-hidden flex flex-col">
      <div className="grid-overlay bg-mesh-glow absolute inset-0 -z-10 [mask-image:radial-gradient(ellipse_60%_50%_at_50%_0%,black,transparent)]" />

      <header className="container flex items-center justify-between py-6">
        <Link href="/" className="flex items-center gap-2 font-display text-lg font-semibold">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-indigo to-teal text-background">
            <Workflow className="h-4.5 w-4.5" strokeWidth={2.5} />
          </span>
          FlowMind
        </Link>
        <Link href="/dashboard" className="text-sm text-muted hover:text-foreground">
          Dashboard
        </Link>
      </header>

      <div className="container flex-1 flex items-center justify-center pb-16">
        <div className="glass-panel w-full max-w-md rounded-2xl p-8">
          <div className="flex gap-2 mb-6 border-b border-border/15 pb-3">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
              className={`text-sm font-medium pb-1 transition-colors ${
                mode === "login"
                  ? "text-foreground border-b-2 border-indigo"
                  : "text-muted hover:text-foreground"
              }`}
            >
              Sign in
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("register");
                setError(null);
              }}
              className={`text-sm font-medium pb-1 transition-colors ml-4 ${
                mode === "register"
                  ? "text-foreground border-b-2 border-indigo"
                  : "text-muted hover:text-foreground"
              }`}
            >
              Create account
            </button>
          </div>

          <h1 className="text-2xl font-display font-semibold text-foreground mb-2">
            {mode === "login" ? "Sign in to FlowMind" : "Create your FlowMind account"}
          </h1>
          <p className="text-sm text-muted mb-6">
            {mode === "login"
              ? "Access your uploaded recordings, workflows, and documentation."
              : "Register to upload recordings and generate step-by-step documentation."}
          </p>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="auth-identifier" className="block text-xs font-medium text-muted mb-1.5">
                {mode === "login" ? "Email or username" : "Email"}
              </label>
              <Input
                id="auth-identifier"
                type={mode === "login" ? "text" : "email"}
                autoComplete={mode === "login" ? "username" : "email"}
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder={mode === "login" ? "you@example.com or username" : "you@example.com"}
              />
            </div>

            {mode === "register" && (
              <div>
                <label htmlFor="auth-username" className="block text-xs font-medium text-muted mb-1.5">
                  Username
                </label>
                <Input
                  id="auth-username"
                  type="text"
                  autoComplete="username"
                  required
                  minLength={3}
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="username"
                />
              </div>
            )}

            <div>
              <label htmlFor="auth-password" className="block text-xs font-medium text-muted mb-1.5">
                Password
              </label>
              <Input
                id="auth-password"
                type="password"
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 8 characters"
              />
            </div>

            {error && (
              <p
                role="alert"
                className="text-xs text-red-400 rounded-lg border border-red-500/20 bg-red-500/10 p-3"
              >
                {error}
              </p>
            )}

            <Button type="submit" className="w-full" disabled={isSubmitting}>
              {isSubmitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                  {mode === "login" ? "Signing in..." : "Creating account..."}
                </>
              ) : mode === "login" ? (
                "Sign in"
              ) : (
                "Create account"
              )}
            </Button>
          </form>
        </div>
      </div>
    </main>
  );
}
