import { ThemeToggle } from "../components/ThemeToggle";
import { FormEvent, useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Wordmark } from "../components/Brand";
import { ApiError, login } from "../lib/api";

export default function Login() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  // The demo password shows on laptop copies only; a public copy says demo_logins: false.
  const [demoHint, setDemoHint] = useState(false);
  useEffect(() => {
    fetch("/api/health").then((r) => r.json()).then((h) => setDemoHint(h.demo_logins === true)).catch(() => setDemoHint(false));
  }, []);
  const [error, setError] = useState<string | null>(
    params.get("expired") ? "Your session has expired. Sign in again." : null,
  );

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate("/app", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "EnerVelo could not be reached. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <aside className="login-brand">
        <Wordmark onDark height={36} />
        <div>
          <blockquote>Every project, from enquiry to its twenty-fifth year, on one record.</blockquote>
          <div className="mini-trace" aria-hidden="true">
            {Array.from({ length: 8 }).flatMap((_, i) => (i ? [<i key={`l${i}`} />, <b key={i} />] : [<b key={i} />]))}
          </div>
        </div>
        <small>An Iniksa Technologies product</small>
      </aside>

      <main className="login-form-wrap">
        <div className="login-tools"><ThemeToggle /></div>
        <form className="login-form" onSubmit={submit} noValidate>
          <h1>Sign in to EnerVelo</h1>
          <p>Use the email your company administrator invited.</p>

          <div className="field">
            <label htmlFor="email">Work email</label>
            <input id="email" type="email" autoComplete="username" value={email}
                   onChange={(e) => setEmail(e.target.value)} required autoFocus />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete="current-password" value={password}
                   onChange={(e) => setPassword(e.target.value)} required />
          </div>

          {error && <div className="form-error" role="alert">{error}</div>}

          <button className="btn btn-primary" type="submit" disabled={busy || !email || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </button>

          {demoHint && (
            <div className="demo-hint">
              Demo company: <code>demo@iniksa.com</code> with password <code>EnerVelo@2027</code>
            </div>
          )}
        </form>
      </main>
    </div>
  );
}
