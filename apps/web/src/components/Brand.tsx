import { Link } from "react-router-dom";

/** The EnerVelo mark on its own (for small spaces). */
export function Mark({ size = 28 }: { size?: number }) {
  return <img src="/brand/enervelo-mark.png" width={size} height={size} alt="" />;
}

/** The full EnerVelo logo. Use `onDark` on navy or photo backgrounds. */
export function Wordmark({ to = "/", onDark = false, height = 32 }: { to?: string; onDark?: boolean; height?: number }) {
  return (
    <Link to={to} className="wordmark" aria-label="EnerVelo home">
      {onDark ? (
        <img src="/brand/enervelo-logo-white.svg" alt="EnerVelo" height={height} width={Math.round(height * 4.125)} />
      ) : (
        <>
          {/* The navy logo on light screens, the white one in dark mode. */}
          <img className="logo-for-light" src="/brand/enervelo-logo.svg" alt="EnerVelo" height={height} width={Math.round(height * 4.125)} />
          <img className="logo-for-dark" src="/brand/enervelo-logo-white.svg" alt="" height={height} width={Math.round(height * 4.125)} />
        </>
      )}
    </Link>
  );
}

export function SeverityIcon({ severity }: { severity: "critical" | "warning" | "info" }) {
  if (severity === "critical")
    return (
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
        <circle cx="6" cy="6" r="5.5" fill="currentColor" />
        <path d="M6 3v3.4M6 8.4v.1" stroke="#fff" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
    );
  if (severity === "warning")
    return (
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
        <path d="M6 1 11.2 10.5H.8z" fill="currentColor" />
        <path d="M6 4.6v2.6M6 8.8v.1" stroke="#fff" strokeWidth="1.4" strokeLinecap="round" />
      </svg>
    );
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
      <circle cx="6" cy="6" r="5.5" fill="currentColor" />
      <path d="M6 5.4V9M6 3.2v.1" stroke="#fff" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

export function CheckIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
      <circle cx="7" cy="7" r="6.5" fill="currentColor" />
      <path d="m4 7.2 2 2 4-4.2" fill="none" stroke="#fff" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
