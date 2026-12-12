import { FormEvent, useEffect, useState } from "react";
import { ApiError, api } from "../api";
import type { User, Workspace } from "../types";

interface AuthScreenProps {
  theme: "light" | "dark";
  onToggleTheme: () => void;
  onAuthenticated: (token: string, user: User, defaultWorkspace?: Workspace) => void;
}

export function AuthScreen({ theme, onToggleTheme, onAuthenticated }: AuthScreenProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<{ message: string; requestId?: string } | null>(null);
  const [apiHealthy, setApiHealthy] = useState<boolean | null>(null);

  useEffect(() => {
    api
      .health()
      .then(() => setApiHealthy(true))
      .catch(() => setApiHealthy(false));
  }, []);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "register") {
        const { data } = await api.register(username.trim(), email.trim(), password);
        onAuthenticated(data.access_token, data.user, data.default_workspace);
      } else {
        const { data } = await api.login(username.trim(), password);
        onAuthenticated(data.access_token, data.user);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError({
          message: err.retryAfter
            ? `${err.message} (Retry in ${err.retryAfter}s)`
            : err.message,
          requestId: err.requestId,
        });
      } else {
        setError({ message: "Unable to reach the API server." });
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="auth-page">
      <header className="auth-header">
        <div style={{ display: "flex", alignItems: "center", gap: 10, fontWeight: 700 }}>
          <span>Workspace Core</span>
          <span
            className={`badge ${
              apiHealthy === true ? "badge-success" : apiHealthy === false ? "badge-danger" : ""
            }`}
          >
            {apiHealthy === true ? "API: OK" : apiHealthy === false ? "API: Offline" : "Checking..."}
          </span>
        </div>
        <button type="button" className="btn-secondary" onClick={onToggleTheme}>
          {theme === "light" ? "Dark Mode" : "Light Mode"}
        </button>
      </header>

      <main className="auth-card-wrap">
        <section className="auth-card" aria-label="Authentication">
          <div className="tablist" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "login"}
              onClick={() => {
                setMode("login");
                setError(null);
              }}
            >
              Sign In
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "register"}
              onClick={() => {
                setMode("register");
                setError(null);
              }}
            >
              Create Account
            </button>
          </div>

          {error && (
            <div className="alert alert-error" role="alert">
              <span>{error.message}</span>
              {error.requestId && <code style={{ fontSize: 11 }}>{error.requestId.slice(0, 8)}</code>}
            </div>
          )}

          <form onSubmit={handleSubmit}>
            <div className="form-field">
              <label htmlFor="auth-username">
                {mode === "login" ? "Username or Email" : "Username"}
              </label>
              <input
                id="auth-username"
                className="input"
                type="text"
                required
                minLength={3}
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder={mode === "login" ? "ava or ava@company.com" : "ava"}
              />
            </div>

            {mode === "register" && (
              <div className="form-field">
                <label htmlFor="auth-email">Email</label>
                <input
                  id="auth-email"
                  className="input"
                  type="email"
                  required
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="ava@company.com"
                />
              </div>
            )}

            <div className="form-field">
              <label htmlFor="auth-password">Password</label>
              <input
                id="auth-password"
                className="input"
                type="password"
                required
                minLength={6}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="At least 6 characters"
              />
            </div>

            <button
              type="submit"
              className="btn-primary"
              style={{ width: "100%", padding: "9px 12px" }}
              disabled={loading}
            >
              {loading
                ? "Please wait..."
                : mode === "login"
                  ? "Sign In"
                  : "Create Account & Personal Workspace"}
            </button>
          </form>
        </section>
      </main>
    </div>
  );
}
