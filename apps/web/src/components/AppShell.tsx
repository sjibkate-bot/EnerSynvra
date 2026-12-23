import { ReactNode } from "react";
import { NavLink, Navigate, Outlet, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { Wordmark } from "./Brand";
import { ThemeToggle } from "./ThemeToggle";
import { FeedbackButton } from "./Feedback";
import { GlobalSearch } from "./GlobalSearch";
import { ModuleKey, User, session } from "../lib/api";
import { allows, useMe } from "../lib/access";
import ChangePassword from "../pages/ChangePassword";
import { useInbox } from "../lib/approvals";

type NavItem = { key: ModuleKey; no: string; label: string; to: string; tag?: string };

const MODULES: NavItem[] = [
  { key: "acquisition", no: "01", label: "Customer acquisition", to: "/app/crm" },
  { key: "engineering", no: "02", label: "Survey & engineering", to: "/app/engineering" },
  { key: "commercial", no: "03", label: "Commercial", to: "/app/commercial" },
  { key: "supply", no: "04", label: "Procurement & supply", to: "/app/procurement" },
  { key: "projects", no: "05", label: "Project execution", to: "/app/projects" },
  { key: "energy", no: "06", label: "Energy intelligence", to: "/app/energy", tag: "Preview" },
  { key: "assets", no: "07", label: "Asset lifecycle", to: "/app/module/assets", tag: "R2" },
  { key: "finance", no: "08", label: "Business intelligence", to: "/app/insights" },
];

export default function AppShell() {
  const me = useMe();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const user = me.data;
  const inbox = useInbox(!!user && !user.must_change_password);
  if (!session.token() || !user) return <Navigate to="/login" replace />;
  if (!user.access) return <div className="page" aria-busy="true"><div className="skeleton" style={{ height: 28, width: 260 }} /></div>;

  function signOut() {
    session.clear();
    qc.clear();
    navigate("/login", { replace: true });
  }

  // A temporary password from an administrator must be replaced before anything else.
  if (user.must_change_password) return <ChangePassword forced onSignOut={signOut} />;

  const initials = user.name.split(" ").map((p) => p[0]).slice(0, 2).join("");
  // Business intelligence shows whatever the role can see, so it is listed for anyone with sales, projects or finance.
  const visible = MODULES.filter((m) => m.no === "08"
    ? (["acquisition", "projects", "finance"] as ModuleKey[]).some((k) => allows(user, k, "view"))
    : allows(user, m.key, "view"));

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="sidebar-head"><Wordmark to="/app" /><ThemeToggle compact /></div>
        <div className="company">
          <strong>{user.tenant}</strong>
          <span>{user.company_line}</span>
        </div>
        <div className="sidebar-search"><GlobalSearch /></div>
        <nav className="nav" aria-label="Modules">
          <NavLink to="/app" end><span className="no" aria-hidden="true">⌂</span><span>Home</span></NavLink>
          {inbox.data && (inbox.data.duties.length > 0 || inbox.data.count > 0) && (
            <NavLink to="/app/approvals">
              <span className="no" aria-hidden="true">✓</span><span>Approvals</span>
              {inbox.data.count > 0 && <span className="count-badge" aria-label={`${inbox.data.count} waiting`}>{inbox.data.count}</span>}
            </NavLink>
          )}
          <div className="nav-group">Lifecycle</div>
          {visible.map((m) => (
            <NavLink key={m.to} to={m.to}>
              <span className="no">{m.no}</span>
              <span>{m.label}</span>
              {m.tag ? <span className="tag">{m.tag}</span> : m.no !== "08" && user.access[m.key] === "view" && <span className="tag">View only</span>}
            </NavLink>
          ))}
          {allows(user, "finance", "view") && (
            <>
              <div className="nav-group">Back office</div>
              <NavLink to="/app/finance">
                <span className="no" aria-hidden="true">₹</span><span>Finance</span>
                {user.access.finance === "view" && <span className="tag">View only</span>}
              </NavLink>
            </>
          )}
          {user.is_admin && (
            <>
              <div className="nav-group">Administration</div>
              <NavLink to="/app/settings"><span className="no" aria-hidden="true">⚙</span><span>Settings</span></NavLink>
            </>
          )}
        </nav>
        <div className="sidebar-feedback"><FeedbackButton /></div>
        <div className="sidebar-foot">
          <span className="avatar" aria-hidden="true">{initials}</span>
          <div className="who">
            <strong>{user.name}</strong>
            <span>{user.role_label} · <NavLink to="/app/account" className="foot-link">Password</NavLink></span>
          </div>
          <button className="link-btn" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <div className="main">
        <Outlet />
      </div>
    </div>
  );
}

/** Shows the page only if the user may see the module; the server refuses the data either way. */
export function RequireModule({ module, children }: { module: ModuleKey; children: ReactNode }) {
  const me = useMe().data;
  if (!allows(me, module, "view")) {
    const label = me?.modules.find((m) => m.key === module)?.label ?? "this module";
    return <NoAccess what={label} />;
  }
  return <>{children}</>;
}

export function RequireAdmin({ children }: { children: ReactNode }) {
  const me = useMe().data;
  return me?.is_admin ? <>{children}</> : <NoAccess what="Settings" admin />;
}

function NoAccess({ what, admin }: { what: string; admin?: boolean }) {
  const me: User | undefined = useMe().data;
  return (
    <div className="page">
      <div className="panel empty no-access" role="alert">
        <h1>You don't have access to {what}</h1>
        <p>{admin ? "Only an administrator can open Settings." : `Your role (${me?.role_label ?? "unknown"}) does not include ${what}.`} If you need it for your work, ask your administrator.</p>
        <p><NavLink to="/app" className="btn btn-ghost">Go to Home</NavLink></p>
      </div>
    </div>
  );
}
