import { FilterSelect, ListTools, NoMatches, matches, useListQuery } from "../../components/ListTools";
import { FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "../../components/Dialog";
import { Field } from "../../components/LeadFields";
import { ApiError, api } from "../../lib/api";
import { AdminUser, Role, useRoles, userStatus } from "../../lib/settings";
import { ago } from "../../lib/format";
import { LoadError, Loading } from "../Dashboard";
import { SettingsHeader } from "./SettingsTabs";

export default function Users() {
  const q = useQuery({ queryKey: ["settings", "users"], queryFn: () => api<AdminUser[]>("/api/settings/users") });
  const roles = useRoles();
  const [inviting, setInviting] = useState(false);
  const [showInactive, setShowInactive] = useState(false);
  const [search, setSearch] = useListQuery();
  const [role, setRole] = useState("");

  if (q.isLoading) return <Loading />;
  if (q.error || !q.data) return <LoadError message={(q.error as Error)?.message ?? ""} />;
  const active = q.data.filter((u) => u.active);
  const rows = (showInactive ? q.data : active).filter((u) => (!role || u.role === role) && matches(search, u.full_name, u.email, u.role_label));
  const roleOptions = [...new Map(q.data.map((u) => [u.role as string, u.role_label])).entries()];
  const inactive = q.data.length - active.length;
  const moduleLabel = Object.fromEntries((roles.data?.modules ?? []).map((m) => [m.key, m.label]));
  const levelLabel = Object.fromEntries((roles.data?.levels ?? []).map((l) => [l.key, l.label]));

  return (
    <div className="page">
      <SettingsHeader title="Settings" summary={`${active.length} active users. Each person has one role; you can change single modules for a person when needed.`}
                      action={<button className="btn btn-primary" onClick={() => setInviting(true)}>Add user</button>} />
      <ListTools q={search} setQ={setSearch} placeholder="Search name, email or role" shown={rows.length} total={showInactive ? q.data.length : active.length}
                 noun="users" filtered={!!role} onClear={() => setRole("")}>
        <FilterSelect label="Roles" value={role} onChange={setRole} options={roleOptions} />
      </ListTools>
      <section className="panel">
        <div className="table-wrap">
          {rows.length === 0 ? <NoMatches onClear={() => { setSearch(""); setRole(""); }} /> :
          <table className="data">
            <thead><tr><th>Name</th><th>Role</th><th>Access</th><th>Last sign-in</th><th>Status</th></tr></thead>
            <tbody>
              {rows.map((u) => {
                const st = userStatus(u);
                const changes = Object.entries(u.overrides);
                return (
                  <tr key={u.id} className={u.active ? undefined : "row-muted"}>
                    <td><Link to={`/app/settings/users/${u.id}`} className="row-link">{u.full_name}</Link><span className="sub">{u.email}</span></td>
                    <td>{u.role_label}</td>
                    <td>
                      {u.role === "admin" ? "Everything, plus Settings" : changes.length === 0 ? <span className="muted">Standard for {u.role_label}</span> : (
                        <>Standard, with {changes.length === 1 ? "one change" : `${changes.length} changes`}
                          <span className="sub">{changes.map(([m, l]) => `${moduleLabel[m] ?? m}: ${levelLabel[l as string] ?? l}`).join("; ")}</span></>
                      )}
                    </td>
                    <td className="nowrap">{u.last_sign_in_at ? ago(u.last_sign_in_at) : <span className="muted">Never</span>}</td>
                    <td><span className={`pill ${st.pill}`}>{st.label}</span></td>
                  </tr>
                );
              })}
            </tbody>
          </table>}
        </div>
        {inactive > 0 && (
          <div className="panel-foot">
            <button className="link-btn" onClick={() => setShowInactive((v) => !v)}>
              {showInactive ? "Hide deactivated users" : `Show ${inactive} deactivated ${inactive === 1 ? "user" : "users"}`}
            </button>
          </div>
        )}
      </section>
      {inviting && <InviteDialog onClose={() => setInviting(false)} />}
    </div>
  );
}

function InviteDialog({ onClose }: { onClose: () => void }) {
  const roles = useRoles();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role | "">("");
  const [tried, setTried] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<{ user: AdminUser; temporary_password: string } | null>(null);

  const errs = {
    name: name.trim().length < 2 ? "Enter the person's full name." : undefined,
    email: !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim()) ? "Enter a valid email address." : undefined,
    role: !role ? "Choose a role." : undefined,
  };

  const save = useMutation({
    mutationFn: () => api<{ user: AdminUser; temporary_password: string }>("/api/settings/users", {
      method: "POST", body: JSON.stringify({ full_name: name, email, role }),
    }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["settings"] });
      setCreated(r);
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "The user could not be added. Try again."),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    setTried(true);
    setError(null);
    if (errs.name || errs.email || errs.role) return;
    save.mutate();
  }

  if (created) {
    return (
      <Dialog title={`${created.user.full_name} can now sign in`} onClose={onClose}>
        <TemporaryPassword email={created.user.email} password={created.temporary_password} />
        <div className="form-actions">
          <button className="btn btn-primary" onClick={onClose}>Done</button>
          <button className="btn btn-ghost" onClick={() => navigate(`/app/settings/users/${created.user.id}`)}>Adjust access</button>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog title="Add a user" onClose={onClose}>
      <form onSubmit={submit} noValidate>
        <div className="form-grid">
          <Field label="Full name" required error={tried ? errs.name : undefined} k="inv-name">
            <input value={name} onChange={(e) => setName(e.target.value)} autoFocus autoComplete="off" />
          </Field>
          <Field label="Work email" required error={tried ? errs.email : undefined} k="inv-email">
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="off" />
          </Field>
        </div>
        <Field label="Role" group required error={tried ? errs.role : undefined} k="inv-role"
               hint="Decides what the person sees and can change. You can adjust single modules afterwards, or create your own roles under Roles.">
          <div className="role-cards" role="radiogroup" aria-label="Role">
            {roles.data?.roles.filter((r) => r.active).map((r) => (
              <label key={r.key} className={`role-card${role === r.key ? " on" : ""}`}>
                <input type="radio" name="invite-role" value={r.key} checked={role === r.key} onChange={() => setRole(r.key)} />
                <strong>{r.label}{!r.builtin && <em className="role-tag">Custom</em>}</strong>
                <span>{r.description}</span>
              </label>
            ))}
          </div>
        </Field>
        {error && <div className="form-error" role="alert">{error}</div>}
        <div className="form-actions">
          <button className="btn btn-primary" type="submit" disabled={save.isPending}>{save.isPending ? "Adding…" : "Add user"}</button>
          <button className="btn btn-ghost" type="button" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}

/** Shown once, right after an invite or a reset. The server keeps only a hash. */
export function TemporaryPassword({ email, password }: { email: string; password: string }) {
  const [copied, setCopied] = useState(false);
  function copy() {
    navigator.clipboard?.writeText(password).then(() => setCopied(true), () => setCopied(false));
  }
  return (
    <div className="temp-password">
      <p>Give these sign-in details to the person privately, for example by phone. They will be asked to choose their own password when they first sign in.</p>
      <dl>
        <div><dt>Email</dt><dd>{email}</dd></div>
        <div><dt>Temporary password</dt><dd><code>{password}</code>
          <button type="button" className="btn btn-small btn-ghost" onClick={copy}>{copied ? "Copied" : "Copy"}</button></dd></div>
      </dl>
      <p className="fine">This password is shown only now. If it is lost, use Reset password on the user's page.</p>
    </div>
  );
}
