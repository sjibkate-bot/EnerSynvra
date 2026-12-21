"""Work breakdown templates, project plans and progress.

* The working calendar (weekly offs, 2nd and 4th Saturdays, company holidays by state) lives in Settings.
* A template lists phases and tasks: duration in working days, links to other tasks (FS, SS, FF, SF with lag), the
  role that owns the task, and whether finishing it earns a billing milestone. Saving a template adds a version.
* When a project opens, a template is chosen and a draft plan is made from it, dated forward from the start date on
  the site's working days. Billing tasks are tied to the project's billing milestones in order.
* While the plan is a draft its start date, template, durations and links can change. The Purchase head approves
  it (the CEO when nobody holds that duty), and not the person who drew it up. After that only progress changes.
* A finished billing task makes its milestone "Ready to invoice" in Billing.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..platform import approval_store, tenant_config
from ..platform import approvals as ap
from .schedule import LINK_TYPES, WEEKDAYS, Calendar, Holiday, ScheduleError, Task, dates, links_from, schedule

CAL_KEY = "projects.calendar"
OWNER_ROLES = ["Projects", "Site engineer", "Purchase", "Design", "Liaison", "Finance", "Customer"]
STATUSES = {"not_started": "Not started", "in_progress": "In progress", "blocked": "Blocked", "done": "Done"}
# Why work slips: recorded on a late or blocked task, and on every change to an approved plan.
DELAY_REASONS = {"customer": "Customer or site access", "approvals": "DISCOM or government approval", "material": "Material delivery",
                 "manpower": "Manpower or subcontractor", "weather": "Weather", "design": "Design change",
                 "payment": "Payment held", "other": "Other"}


class PlanError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message, self.status = message, status


# ---- working calendar ---------------------------------------------------------------------------

DEFAULT_CALENDAR: dict[str, Any] = {"weekly_offs": [6], "second_fourth_saturday": False, "holidays": []}


def calendar_raw(s: Session) -> dict[str, Any]:
    return {**DEFAULT_CALENDAR, **tenant_config.get(s, CAL_KEY, {})}


def calendar(s: Session) -> Calendar:
    raw = calendar_raw(s)
    return Calendar(weekly_offs=frozenset(int(x) for x in raw["weekly_offs"]),
                    second_fourth_saturday=bool(raw["second_fourth_saturday"]),
                    holidays=tuple(Holiday(dt.date.fromisoformat(h["date"]), h["name"], h.get("state") or None)
                                   for h in raw["holidays"]))


def save_calendar(s: Session, body: dict[str, Any], by: str, by_name: str) -> dict[str, Any]:
    from ..platform import india

    offs = sorted({int(x) for x in body.get("weekly_offs", [])})
    if any(not 0 <= x <= 6 for x in offs):
        raise PlanError("Choose weekly offs from Monday to Sunday.")
    if len(offs) >= 7:
        raise PlanError("Keep at least one working day in the week.")
    holidays, seen = [], set()
    for h in body.get("holidays", []):
        try:
            on = dt.date.fromisoformat(str(h.get("date")))
        except ValueError:
            raise PlanError("Give each holiday a date.") from None
        name = " ".join(str(h.get("name", "")).split())[:60]
        if len(name) < 3:
            raise PlanError(f"Name the holiday on {on:%d %b %Y}.")
        state = (h.get("state") or "").strip() or None
        if state and state not in india.CODE_OF:
            raise PlanError(f"{state} is not an Indian state or union territory.")
        if (on, state) in seen:
            raise PlanError(f"{on:%d %b %Y} is listed twice{' for ' + state if state else ''}.")
        seen.add((on, state))
        holidays.append({"date": on.isoformat(), "name": name, "state": state})
    holidays.sort(key=lambda x: (x["date"], x["state"] or ""))
    new = {"weekly_offs": offs, "second_fourth_saturday": bool(body.get("second_fourth_saturday")), "holidays": holidays}
    old = calendar_raw(s)
    if new == old:
        return new
    tenant_config.put(s, CAL_KEY, new, by)
    changes = []
    if new["weekly_offs"] != old["weekly_offs"] or new["second_fourth_saturday"] != old["second_fourth_saturday"]:
        changes.append("weekly offs: " + (", ".join(WEEKDAYS[x] for x in offs) or "none")
                       + ("; 2nd and 4th Saturdays" if new["second_fourth_saturday"] else ""))
    added = [h for h in holidays if h not in old["holidays"]]
    removed = [h for h in old["holidays"] if h not in holidays]
    if added:
        changes.append("added " + "; ".join(f"{h['name']} {h['date']}{' (' + h['state'] + ')' if h['state'] else ''}" for h in added))
    if removed:
        changes.append("removed " + "; ".join(f"{h['name']} {h['date']}" for h in removed))
    tenant_config.audit(s, by, by_name, "projects", "Working calendar changed", "; ".join(changes))
    return new


# ---- templates ----------------------------------------------------------------------------------

def clean_template_tasks(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not raw:
        raise PlanError("A template needs at least one task.")
    if len(raw) > 120:
        raise PlanError("A template can have at most 120 tasks.")
    out: list[dict[str, Any]] = []
    keys: set[str] = set()
    names: set[str] = set()
    for i, t in enumerate(raw, start=1):
        name = " ".join(str(t.get("name", "")).split())[:80]
        if len(name) < 3:
            raise PlanError(f"Task {i}: give it a name.")
        if name.lower() in names:
            raise PlanError(f"{name} is listed twice.")
        names.add(name.lower())
        key = str(t.get("key") or "").strip() or f"t{i}"
        if not re.fullmatch(r"[a-z0-9_]{1,30}", key) or key in keys:
            key = f"t{i}"
            while key in keys:
                key += "x"
        keys.add(key)
        phase = " ".join(str(t.get("phase", "")).split())[:60]
        if len(phase) < 3:
            raise PlanError(f"{name}: choose the phase it belongs to.")
        try:
            duration = int(t.get("duration", 0))
        except (TypeError, ValueError):
            raise PlanError(f"{name}: the duration is a whole number of working days.") from None
        if not 0 <= duration <= 365:
            raise PlanError(f"{name}: the duration must be 0 to 365 working days (0 for a milestone).")
        role = str(t.get("owner_role", "")).strip()
        if role and role not in OWNER_ROLES:
            raise PlanError(f"{name}: choose the owner from the list.")
        out.append({"key": key, "phase": phase, "name": name, "duration": duration, "owner_role": role,
                    "billing": bool(t.get("billing")), "links": t.get("links") or []})
    by_name = {t["name"].lower(): t["key"] for t in out}
    for t in out:
        links = []
        for ln in t["links"]:
            ref = str(ln.get("task", ""))
            ref = ref if ref in keys else by_name.get(ref.lower(), ref)     # links may name a task by key or name
            if ref not in keys:
                raise PlanError(f"{t['name']} is linked to a task that is not in the template.")
            links.append({"task": ref, "type": str(ln.get("type", "FS")).upper(), "lag": ln.get("lag", 0)})
        t["links"] = [{"task": x.task, "type": x.type, "lag": x.lag} for x in _links(t["name"], links)]
    try:
        schedule([Task(t["key"], t["duration"], links_from(t["links"])) for t in out])
    except ScheduleError as e:
        names_by_key = {t["key"]: t["name"] for t in out}
        msg = str(e)
        for k, n in names_by_key.items():
            msg = re.sub(rf"\b{k}\b", n, msg)
        raise PlanError(msg) from None
    return out


def _links(name: str, raw: list[dict[str, Any]]) -> list[Any]:
    try:
        return links_from(raw)
    except ScheduleError as e:
        raise PlanError(f"{name}: {e}") from None


def templates(s: Session) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT DISTINCT ON (key) id, key, version, name, description, tasks, created_by, created_at FROM wbs_templates "
        "ORDER BY key, version DESC")).all()
    out = []
    for r in rows:
        tasks = r.tasks
        try:
            sched = schedule([Task(t["key"], t["duration"], links_from(t["links"])) for t in tasks])
            span = max(t.finish_n for t in sched) + 1
        except ScheduleError:
            span = 0
        out.append({"id": str(r.id), "key": r.key, "version": r.version, "name": r.name, "description": r.description,
                    "task_count": len(tasks), "phases": list(dict.fromkeys(t["phase"] for t in tasks)),
                    "billing_points": sum(1 for t in tasks if t.get("billing")), "working_days": span,
                    "updated_by": r.created_by, "updated_at": r.created_at.isoformat()})
    return sorted(out, key=lambda x: x["name"])


def template(s: Session, tid: Any) -> dict[str, Any]:
    try:
        r = s.execute(text("SELECT id, key, version, name, description, tasks FROM wbs_templates WHERE id = :i"), {"i": str(tid)}).first()
    except Exception:
        r = None
    if not r:
        raise PlanError("Template not found.", 404)
    return {"id": str(r.id), "key": r.key, "version": r.version, "name": r.name, "description": r.description, "tasks": r.tasks,
            "link_types": LINK_TYPES, "owner_roles": OWNER_ROLES}


def save_template(s: Session, body: dict[str, Any], by: str, by_name: str) -> dict[str, Any]:
    name = " ".join(str(body.get("name", "")).split())[:80]
    if len(name) < 3:
        raise PlanError("Give the template a name.")
    tasks = clean_template_tasks(body.get("tasks") or [])
    key = str(body.get("key") or "").strip()
    if key:
        cur: Any = s.execute(text("SELECT MAX(version) FROM wbs_templates WHERE key = :k"), {"k": key}).scalar_one()
        if cur is None:
            raise PlanError("Template not found.", 404)
        version = int(cur) + 1
    else:
        key = (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "template")[:36]
        base, n = key, 1
        while s.execute(text("SELECT 1 FROM wbs_templates WHERE key = :k"), {"k": key}).first():
            n += 1
            key = f"{base}_{n}"
        version = 1
    tid: Any = s.execute(text(
        "INSERT INTO wbs_templates (tenant_id, key, version, name, description, tasks, created_by) VALUES "
        "(current_setting('app.tenant_id')::uuid, :k, :v, :n, :d, CAST(:t AS jsonb), :by) RETURNING id"),
        {"k": key, "v": version, "n": name, "d": " ".join(str(body.get("description", "")).split())[:200],
         "t": json.dumps(tasks), "by": by}).scalar_one()
    tenant_config.audit(s, by, by_name, "projects", f"Template {name} version {version} saved",
                        f"{len(tasks)} tasks in {len(dict.fromkeys(t['phase'] for t in tasks))} phases; "
                        f"{sum(1 for t in tasks if t['billing'])} billing points")
    return template(s, tid)


# ---- plans --------------------------------------------------------------------------------------

def _project(s: Session, code: str) -> Any:
    r = s.execute(text("SELECT p.code, p.name, p.city, p.stage, p.contract_value, p.capacity_kwp, p.kind, p.capacity_kld, p.target_commissioning, "
                       "COALESCE(p.site_state, pa.state) AS state, pa.name AS customer FROM projects p "
                       "JOIN parties pa ON pa.id = p.party_id WHERE p.code = :c"), {"c": code}).first()
    if not r:
        raise PlanError("Project not found.", 404)
    return r


def _plan_row(s: Session, code: str) -> Any:
    return s.execute(text("SELECT * FROM project_plans WHERE project_code = :c"), {"c": code}).first()


# Words that say which stage of a solar job a billing task or a payment term belongs to.
_STAGES = [("advance", ("advance", "kick-off", "kickoff", "purchase order", "order confirmed", "booking")),
           ("supply", ("deliver", "supply", "material", "dispatch")),
           ("install", ("install", "erection", "mechanical completion")),
           ("commission", ("commission", "net meter", "net-meter", "handover", "hand over")),
           ("performance", ("performance", "pr test", "after 3 months", "retention"))]


def _stage(name: str) -> str | None:
    n = name.lower()
    return next((st for st, words in _STAGES if any(w in n for w in words)), None)


def tie_billing(tasks: list[tuple[str, str]], milestones: list[tuple[Any, str]]) -> dict[str, Any]:
    """Tie billing tasks to the project's milestones: same stage first (advance, supply, installation, commissioning),
    then whatever is left in order. A task with nothing sensible left stays untied rather than billing the wrong amount."""
    tie: dict[str, Any] = {}
    free = list(milestones)
    for key, name in tasks:
        st = _stage(name)
        hit = next((m for m in free if st and _stage(m[1]) == st), None)
        if hit:
            tie[key] = hit[0]
            free.remove(hit)
    rest = [(k, n) for k, n in tasks if k not in tie]
    for key, name in rest:
        st = _stage(name)
        hit = next((m for m in free if not (st and _stage(m[1]) and _stage(m[1]) != st)), None)
        if hit:
            tie[key] = hit[0]
            free.remove(hit)
    return tie


def _build(s: Session, code: str, template_id: Any, start: dt.date) -> list[dict[str, Any]]:
    """Tasks from a template, dated on the site's working calendar and tied to the billing milestones in order."""
    tpl = template(s, template_id)
    proj = _project(s, code)
    tasks = tpl["tasks"]
    sched = schedule([Task(t["key"], t["duration"], links_from(t["links"])) for t in tasks])
    when = dates(sched, calendar(s), start, proj.state)
    milestones = [(r.id, r.name) for r in s.execute(text(
        "SELECT id, name FROM project_milestones WHERE project_code = :c ORDER BY seq, created_at"), {"c": code})]
    tie = tie_billing([(t["key"], t["name"]) for t in tasks if t.get("billing")], milestones)
    return [{**t, "seq": i, "start": when[t["key"]][0], "finish": when[t["key"]][1], "milestone_id": tie.get(t["key"])}
            for i, t in enumerate(tasks, start=1)]


def _insert_tasks(s: Session, plan_id: Any, rows: list[dict[str, Any]]) -> None:
    for t in rows:
        s.execute(text(
            "INSERT INTO project_tasks (tenant_id, plan_id, seq, key, phase, name, duration, links, owner_role, billing, milestone_id, "
            "start_date, finish_date) VALUES (current_setting('app.tenant_id')::uuid, :p, :seq, :k, :ph, :n, :d, CAST(:l AS jsonb), :o, :b, "
            ":m, :s, :f)"),
            {"p": plan_id, "seq": t["seq"], "k": t["key"], "ph": t["phase"], "n": t["name"], "d": t["duration"], "l": json.dumps(t["links"]),
             "o": t.get("owner_role", ""), "b": bool(t.get("billing")), "m": t.get("milestone_id"), "s": t["start"], "f": t["finish"]})


def create_plan(s: Session, code: str, template_id: Any, start: dt.date, by: str) -> dict[str, Any]:
    _project(s, code)
    if _plan_row(s, code):
        raise PlanError(f"{code} already has a plan.", 409)
    rows = _build(s, code, template_id, start)
    pid: Any = s.execute(text("INSERT INTO project_plans (tenant_id, project_code, template_id, start_date, created_by) VALUES "
                         "(current_setting('app.tenant_id')::uuid, :c, :t, :s, :by) RETURNING id"),
                    {"c": code, "t": str(template_id), "s": start, "by": by}).scalar_one()
    _insert_tasks(s, pid, rows)
    return plan(s, code)


def _draft(s: Session, code: str) -> Any:
    p = _plan_row(s, code)
    if not p:
        raise PlanError(f"{code} has no plan yet.", 404)
    if p.status != "draft":
        raise PlanError("The plan is approved. To change it, propose a plan change; the Purchase head approves it.", 409)
    return p


def _reschedule(s: Session, p: Any) -> None:
    rows = s.execute(text("SELECT id, key, duration, links FROM project_tasks WHERE plan_id = :p"), {"p": p.id}).all()
    proj = _project(s, p.project_code)
    try:
        sched = schedule([Task(r.key, r.duration, links_from(r.links)) for r in rows])
    except ScheduleError as e:
        raise PlanError(str(e)) from None
    when = dates(sched, calendar(s), p.start_date, proj.state)
    for r in rows:
        s.execute(text("UPDATE project_tasks SET start_date = :s, finish_date = :f WHERE id = :i"),
                  {"s": when[r.key][0], "f": when[r.key][1], "i": r.id})


def update_draft(s: Session, code: str, start: dt.date | None, template_id: Any | None) -> dict[str, Any]:
    p = _draft(s, code)
    if template_id and str(template_id) != str(p.template_id):
        # Before approval nothing has happened on site, so the whole template can still be swapped.
        rows = _build(s, code, template_id, start or p.start_date)
        s.execute(text("DELETE FROM project_tasks WHERE plan_id = :p"), {"p": p.id})
        s.execute(text("UPDATE project_plans SET template_id = :t, start_date = :s WHERE id = :p"),
                  {"t": str(template_id), "s": start or p.start_date, "p": p.id})
        _insert_tasks(s, p.id, rows)
    elif start and start != p.start_date:
        s.execute(text("UPDATE project_plans SET start_date = :s WHERE id = :p"), {"s": start, "p": p.id})
        _reschedule(s, _plan_row(s, code))
    return plan(s, code)


def update_task_draft(s: Session, code: str, task_id: Any, duration: int | None, links: list[dict[str, Any]] | None,
                      milestone_id: str | None, set_milestone: bool) -> dict[str, Any]:
    p = _draft(s, code)
    t = s.execute(text("SELECT id, key, name FROM project_tasks WHERE id = :i AND plan_id = :p"), {"i": str(task_id), "p": p.id}).first()
    if not t:
        raise PlanError("Task not found.", 404)
    if duration is not None:
        if not 0 <= duration <= 365:
            raise PlanError("The duration must be 0 to 365 working days.")
        s.execute(text("UPDATE project_tasks SET duration = :d WHERE id = :i"), {"d": duration, "i": t.id})
    if links is not None:
        keys = {r.key for r in s.execute(text("SELECT key FROM project_tasks WHERE plan_id = :p"), {"p": p.id})}
        clean = _links(t.name, links)
        if any(x.task not in keys for x in clean):
            raise PlanError(f"{t.name} is linked to a task that is not in the plan.")
        s.execute(text("UPDATE project_tasks SET links = CAST(:l AS jsonb) WHERE id = :i"),
                  {"l": json.dumps([{"task": x.task, "type": x.type, "lag": x.lag} for x in clean]), "i": t.id})
    if set_milestone:
        if milestone_id:
            ok = s.execute(text("SELECT 1 FROM project_milestones WHERE id = :m AND project_code = :c"), {"m": milestone_id, "c": code}).first()
            if not ok:
                raise PlanError("Choose a billing milestone of this project.")
            other = s.execute(text("SELECT name FROM project_tasks WHERE plan_id = :p AND milestone_id = :m AND id <> :i"),
                              {"p": p.id, "m": milestone_id, "i": t.id}).scalar_one_or_none()
            if other:
                raise PlanError(f"That milestone is already earned by {other}.")
        s.execute(text("UPDATE project_tasks SET milestone_id = :m WHERE id = :i"), {"m": milestone_id or None, "i": t.id})
    _reschedule(s, p)
    return plan(s, code)


def approve(s: Session, code: str, email: str, note: str) -> dict[str, Any]:
    """The Purchase head approves the plan (the CEO when nobody holds that duty), never the person who drew it up."""
    p = _draft(s, code)
    holders = approval_store.holders(s)
    duty = "purchase_head" if "purchase_head" in holders else "ceo"
    acting = ap.acting_as(duty, holders, email, dt.date.today())
    if not acting:
        who = ap.DUTIES[duty]
        raise PlanError(f"Plans are approved by the {who}" + (" (no Purchase head is set)" if duty == "ceo" else "") + ".", 403)
    if p.created_by == email:
        raise PlanError("You drew up this plan, so someone else must approve it.", 403)
    # The dates as approved become the baseline that every later change is measured against.
    s.execute(text("UPDATE project_tasks SET baseline_start = start_date, baseline_finish = finish_date WHERE plan_id = :p"), {"p": p.id})
    s.execute(text("UPDATE project_plans SET status = 'approved', approved_by = :e, approved_as = :a, approved_at = now(), "
                   "approval_note = :n WHERE id = :p"), {"e": email, "a": acting, "n": note.strip() or None, "p": p.id})
    finish: Any = s.execute(text("SELECT MAX(finish_date) FROM project_tasks WHERE plan_id = :p"), {"p": p.id}).scalar_one()
    s.execute(text("UPDATE projects SET target_commissioning = :f WHERE code = :c"), {"f": finish, "c": code})
    return plan(s, code)


def update_progress(s: Session, code: str, task_id: Any, status: str, pct: int, actual_start: dt.date | None,
                    actual_finish: dt.date | None, note: str, by: str, delay_reason: str | None = None) -> dict[str, Any]:
    p = _plan_row(s, code)
    if not p:
        raise PlanError(f"{code} has no plan yet.", 404)
    if p.status != "approved":
        raise PlanError("Progress is recorded once the plan is approved.", 409)
    t = s.execute(text("SELECT * FROM project_tasks WHERE id = :i AND plan_id = :p"), {"i": str(task_id), "p": p.id}).first()
    if not t:
        raise PlanError("Task not found.", 404)
    if status not in STATUSES:
        raise PlanError("Choose the status.")
    today = dt.date.today()
    if status == "done":
        pct, actual_finish = 100, actual_finish or today
        actual_start = actual_start or t.actual_start or actual_finish
    elif status == "not_started":
        pct, actual_start, actual_finish = 0, None, None
    else:
        pct = max(0, min(int(pct), 99))
        actual_start, actual_finish = actual_start or t.actual_start or today, None
    if status == "blocked" and len(note.strip()) < 5:
        raise PlanError("Say what is blocking the task.")
    late_now = status != "done" and t.finish_date < today
    finished_late = status == "done" and actual_finish is not None and actual_finish > t.finish_date
    if delay_reason is not None and delay_reason not in DELAY_REASONS:
        raise PlanError("Choose the reason for the delay from the list.")
    if (status == "blocked" or late_now or finished_late) and not delay_reason:
        why = "blocked" if status == "blocked" else "finished after its planned date" if finished_late else "past its planned finish"
        raise PlanError(f"The task is {why}: choose the reason for the delay.")
    for d_ in (actual_start, actual_finish):
        if d_ and d_ > today:
            raise PlanError("Actual dates cannot be in the future.")
    if actual_start and actual_finish and actual_finish < actual_start:
        raise PlanError("The task cannot finish before it starts.")
    s.execute(text("UPDATE project_tasks SET status = :st, pct = :pc, actual_start = :a, actual_finish = :f, note = :n, updated_by = :by, "
                   "updated_at = now(), delay_reason = :dr WHERE id = :i"),
              {"st": status, "pc": pct, "a": actual_start, "f": actual_finish, "n": note.strip()[:300], "by": by, "i": t.id,
               "dr": delay_reason or None})
    if status in ("in_progress", "done"):
        s.execute(text("UPDATE projects SET stage = 'installation' WHERE code = :c AND stage = 'planning'"), {"c": code})
    return plan(s, code)


def plan(s: Session, code: str) -> dict[str, Any]:
    proj = _project(s, code)
    p = _plan_row(s, code)
    if not p:
        return {"project": code, "plan": None}
    tpl = s.execute(text("SELECT name, version FROM wbs_templates WHERE id = :i"), {"i": p.template_id}).first()
    rows = s.execute(text(
        "SELECT t.*, m.name AS milestone_name, m.amount AS milestone_amount, "
        "(SELECT d.number FROM finance_documents d WHERE d.milestone_id = t.milestone_id) AS invoice_number, "
        "(SELECT full_name FROM users u WHERE u.email = t.updated_by) AS updated_name "
        "FROM project_tasks t LEFT JOIN project_milestones m ON m.id = t.milestone_id WHERE t.plan_id = :p ORDER BY t.seq"),
        {"p": p.id}).all()
    today = dt.date.today()
    tasks = []
    for r in rows:
        late = r.status != "done" and r.finish_date < today
        tasks.append({
            "id": str(r.id), "seq": r.seq, "key": r.key, "phase": r.phase, "name": r.name, "duration": r.duration, "links": r.links,
            "owner_role": r.owner_role, "billing": r.billing, "milestone_id": str(r.milestone_id) if r.milestone_id else None,
            "milestone_name": r.milestone_name, "milestone_amount": str(r.milestone_amount) if r.milestone_amount is not None else None,
            "invoice_number": r.invoice_number,
            "ready_to_invoice": bool(r.milestone_id and r.status == "done" and not r.invoice_number),
            "start": r.start_date.isoformat(), "finish": r.finish_date.isoformat(), "status": r.status, "status_label": STATUSES[r.status],
            "pct": r.pct, "actual_start": r.actual_start.isoformat() if r.actual_start else None,
            "actual_finish": r.actual_finish.isoformat() if r.actual_finish else None, "note": r.note, "late": late,
            "baseline_start": r.baseline_start.isoformat() if r.baseline_start else None,
            "baseline_finish": r.baseline_finish.isoformat() if r.baseline_finish else None,
            "slip_days": (r.finish_date - r.baseline_finish).days if r.baseline_finish else 0,
            "delay_reason": r.delay_reason, "delay_label": DELAY_REASONS.get(r.delay_reason or ""),
            "updated_by": r.updated_name or r.updated_by, "updated_at": r.updated_at.isoformat() if r.updated_at else None})
    weight = sum(max(t["duration"], 1) for t in tasks) or 1
    done_pct = round(sum(max(t["duration"], 1) * t["pct"] for t in tasks) / weight)
    start = min((r.start_date for r in rows), default=p.start_date)
    finish = max((r.finish_date for r in rows), default=p.start_date)
    cal = calendar(s)
    # Days off between the plan's first and last day (plus a margin), for the Gantt and calendar to grey out.
    lo, hi = start - dt.timedelta(days=7), finish + dt.timedelta(days=31)
    off = []
    d = lo
    while d <= hi:
        why = cal.off_reason(d, proj.state)
        if why:
            off.append({"date": d.isoformat(), "reason": why, "holiday": not why.startswith(("Weekly off", "2nd or 4th"))})
        d += dt.timedelta(days=1)
    nxt = next((t for t in tasks if t["milestone_id"] and t["status"] != "done"), None)
    holders = approval_store.holders(s)
    approver_duty = "purchase_head" if "purchase_head" in holders else "ceo"
    return {
        "project": code, "project_name": proj.name, "customer": proj.customer, "state": proj.state, "stage": proj.stage,
        "capacity_kwp": str(proj.capacity_kwp), "kind": proj.kind,
        "capacity_kld": str(proj.capacity_kld) if proj.capacity_kld is not None else None, "contract_value": str(proj.contract_value),
        "plan": {"id": str(p.id), "status": p.status, "template_id": str(p.template_id), "template_name": tpl.name if tpl else "",
                 "template_version": tpl.version if tpl else None, "start_date": p.start_date.isoformat(), "created_by": p.created_by,
                 "approved_by": (s.execute(text("SELECT full_name FROM users WHERE email = :e"), {"e": p.approved_by}).scalar()
                                 or p.approved_by) if p.approved_by else None,
                 "approved_as": p.approved_as,
                 "approved_at": p.approved_at.isoformat() if p.approved_at else None, "approval_note": p.approval_note,
                 "approver": ap.DUTIES[approver_duty], "revision": p.revision},
        "tasks": tasks, "start": start.isoformat(), "finish": finish.isoformat(), "pct": done_pct,
        "late_count": sum(1 for t in tasks if t["late"]), "blocked_count": sum(1 for t in tasks if t["status"] == "blocked"),
        "next_milestone": {"task": nxt["name"], "milestone": nxt["milestone_name"], "amount": nxt["milestone_amount"],
                           "date": nxt["finish"]} if nxt else None,
        "off_days": off, "link_types": LINK_TYPES, "statuses": STATUSES, "delay_reasons": DELAY_REASONS,
        "revision": p.revision,
        "baseline_finish": max((r.baseline_finish for r in rows if r.baseline_finish), default=None) and
                           max(r.baseline_finish for r in rows if r.baseline_finish).isoformat(),
        "slip_days": (finish - max(r.baseline_finish for r in rows if r.baseline_finish)).days if any(r.baseline_finish for r in rows) else 0,
        "revisions": revisions(s, p.id),
    }


def can_approve(s: Session, p: dict[str, Any], email: str) -> bool:
    """Whether this person may approve this draft plan: they hold the approving duty and did not draw it up."""
    if p["status"] != "draft" or p["created_by"] == email:
        return False
    holders = approval_store.holders(s)
    duty = "purchase_head" if "purchase_head" in holders else "ceo"
    return bool(ap.acting_as(duty, holders, email, dt.date.today()))


def waiting_for(s: Session, email: str) -> list[dict[str, Any]]:
    """Draft plans this person can approve, for the Approvals inbox."""
    holders = approval_store.holders(s)
    duty = "purchase_head" if "purchase_head" in holders else "ceo"
    acting = ap.acting_as(duty, holders, email, dt.date.today())
    if not acting:
        return []
    rows = s.execute(text(
        "SELECT p.project_code, p.created_by, p.created_at, pr.name, pa.name AS customer, "
        "(SELECT full_name FROM users u WHERE u.email = p.created_by) AS created_name, "
        "(SELECT MAX(finish_date) FROM project_tasks t WHERE t.plan_id = p.id) AS finish "
        "FROM project_plans p JOIN projects pr ON pr.code = p.project_code JOIN parties pa ON pa.id = pr.party_id "
        "WHERE p.status = 'draft' AND p.created_by <> :e ORDER BY p.created_at"), {"e": email}).all()
    out = [{"project": r.project_code, "title": f"{r.customer}: plan for {r.project_code}", "submitted_by": r.created_name or r.created_by,
            "submitted_at": r.created_at.isoformat(), "finish": r.finish.isoformat() if r.finish else None, "acting_as": acting,
            "kind": "plan"} for r in rows]
    revs = s.execute(text(
        "SELECT p.project_code, v.number, v.requested_by, v.requested_at, v.preview, v.reason_code, pa.name AS customer, "
        "(SELECT full_name FROM users u WHERE u.email = v.requested_by) AS requested_name "
        "FROM plan_revisions v JOIN project_plans p ON p.id = v.plan_id JOIN projects pr ON pr.code = p.project_code "
        "JOIN parties pa ON pa.id = pr.party_id WHERE v.status = 'pending' AND v.requested_by <> :e ORDER BY v.requested_at"),
        {"e": email}).all()
    out += [{"project": r.project_code, "title": f"{r.customer}: change {r.number} to the plan for {r.project_code} "
             f"({DELAY_REASONS[r.reason_code]})", "submitted_by": r.requested_name or r.requested_by,
             "submitted_at": r.requested_at.isoformat(), "finish": r.preview.get("finish_after"), "acting_as": acting, "kind": "revision"}
            for r in revs]
    return out


# ---- changes to an approved plan ------------------------------------------------------------------
# A change names a new start date (only before any work has started), new durations and new links, with a reason.
# It is previewed, sent to the approver, and applied only when approved. Finished tasks keep their plan.

def _approved(s: Session, code: str) -> Any:
    p = _plan_row(s, code)
    if not p:
        raise PlanError(f"{code} has no plan yet.", 404)
    if p.status != "approved":
        raise PlanError("The plan is still a draft: change it directly, then send it for approval.", 409)
    return p


def _approver(s: Session, email: str) -> tuple[str | None, str]:
    holders = approval_store.holders(s)
    duty = "purchase_head" if "purchase_head" in holders else "ceo"
    return ap.acting_as(duty, holders, email, dt.date.today()), ap.DUTIES[duty]


def _apply_changes(s: Session, p: Any, changes: dict[str, Any], check: bool) -> tuple[dt.date, dict[str, tuple[dt.date, dt.date]], list[Any]]:
    """The schedule the plan would have with these changes. With check, refuses changes that are not allowed."""
    rows = s.execute(text("SELECT id, key, name, duration, links, status, actual_start, start_date, finish_date "
                          "FROM project_tasks WHERE plan_id = :p ORDER BY seq"), {"p": p.id}).all()
    by_id = {str(r.id): r for r in rows}
    keys = {r.key for r in rows}
    start = p.start_date
    if changes.get("start_date"):
        start = dt.date.fromisoformat(changes["start_date"])
        if check and start != p.start_date and any(r.actual_start for r in rows):
            raise PlanError("Work has already started, so the plan's start date stays. Change the durations of the remaining tasks instead.")
    durations = {r.key: r.duration for r in rows}
    links = {r.key: r.links for r in rows}
    for tid, ch in (changes.get("tasks") or {}).items():
        r = by_id.get(tid)
        if not r:
            raise PlanError("One of the changed tasks is not in this plan. Reload the page.")
        if check and r.status == "done":
            raise PlanError(f"{r.name} is done; its plan stays as it was.")
        if "duration" in ch:
            d = int(ch["duration"])
            if not 0 <= d <= 365:
                raise PlanError(f"{r.name}: the duration must be 0 to 365 working days.")
            durations[r.key] = d
        if "links" in ch:
            clean = _links(r.name, ch["links"])
            if any(x.task not in keys for x in clean):
                raise PlanError(f"{r.name} is linked to a task that is not in the plan.")
            links[r.key] = [{"task": x.task, "type": x.type, "lag": x.lag} for x in clean]
    try:
        sched = schedule([Task(r.key, durations[r.key], links_from(links[r.key])) for r in rows])
    except ScheduleError as e:
        raise PlanError(str(e)) from None
    when = dates(sched, calendar(s), start, _project(s, p.project_code).state)
    return start, {k: (v[0], v[1]) for k, v in when.items()}, [(r, durations[r.key], links[r.key]) for r in rows]


def _preview(s: Session, p: Any, changes: dict[str, Any]) -> dict[str, Any]:
    start, when, rows = _apply_changes(s, p, changes, check=True)
    before = max(r.finish_date for r, _, _ in rows)
    after = max(f for _, f in when.values())
    moved = [{"task": r.name, "start_before": r.start_date.isoformat(), "finish_before": r.finish_date.isoformat(),
              "start_after": when[r.key][0].isoformat(), "finish_after": when[r.key][1].isoformat(),
              "duration_before": r.duration, "duration_after": d}
             for r, d, l in rows if (r.start_date, r.finish_date) != when[r.key] or r.duration != d or r.links != l]
    return {"finish_before": before.isoformat(), "finish_after": after.isoformat(), "days": (after - before).days,
            "start_before": p.start_date.isoformat(), "start_after": start.isoformat(), "moved": moved}


def _clean_changes(body: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"tasks": {}}
    if body.get("start_date"):
        out["start_date"] = str(body["start_date"])
    for tid, ch in (body.get("tasks") or {}).items():
        c = {k: ch[k] for k in ("duration", "links") if k in ch and ch[k] is not None}
        if c:
            out["tasks"][str(tid)] = c
    return out


def preview_revision(s: Session, code: str, body: dict[str, Any]) -> dict[str, Any]:
    return _preview(s, _approved(s, code), _clean_changes(body))


def propose_revision(s: Session, code: str, body: dict[str, Any], email: str) -> dict[str, Any]:
    p = _approved(s, code)
    if s.execute(text("SELECT 1 FROM plan_revisions WHERE plan_id = :p AND status = 'pending'"), {"p": p.id}).first():
        raise PlanError("A change to this plan is already waiting for approval. Wait for the decision, or withdraw it first.", 409)
    reason_code, reason = body.get("reason_code"), str(body.get("reason") or "").strip()
    if reason_code not in DELAY_REASONS:
        raise PlanError("Choose the reason for the change.")
    if len(reason) < 5:
        raise PlanError("Explain the change in a few words, so the approver can decide.")
    changes = _clean_changes(body)
    preview = _preview(s, p, changes)
    if not preview["moved"] and preview["start_after"] == preview["start_before"]:
        raise PlanError("Nothing would change. Change a duration, a link or the start date first.")
    number = int(s.execute(text("SELECT COALESCE(MAX(number), 0) + 1 FROM plan_revisions WHERE plan_id = :p"), {"p": p.id}).scalar_one())
    s.execute(text("INSERT INTO plan_revisions (tenant_id, plan_id, number, reason_code, reason, changes, preview, requested_by) "
                   "VALUES (current_setting('app.tenant_id')::uuid, :p, :n, :rc, :r, CAST(:c AS jsonb), CAST(:pv AS jsonb), :by)"),
              {"p": p.id, "n": number, "rc": reason_code, "r": reason[:500], "c": json.dumps(changes), "pv": json.dumps(preview), "by": email})
    return plan(s, code)


def _pending(s: Session, p: Any, rev_id: Any) -> Any:
    r = s.execute(text("SELECT * FROM plan_revisions WHERE id = :i AND plan_id = :p"), {"i": str(rev_id), "p": p.id}).first()
    if not r:
        raise PlanError("That plan change was not found.", 404)
    if r.status != "pending":
        raise PlanError("That plan change has already been decided.", 409)
    return r


def decide_revision(s: Session, code: str, rev_id: Any, email: str, approve_it: bool, note: str) -> dict[str, Any]:
    """The approver (Purchase head) approves or returns a change; an approved change is applied at once."""
    p = _approved(s, code)
    r = _pending(s, p, rev_id)
    acting, who = _approver(s, email)
    if not acting:
        raise PlanError(f"Changes to a plan are approved by the {who}.", 403)
    if r.requested_by == email:
        raise PlanError("You proposed this change, so someone else must decide on it.", 403)
    if not approve_it and len(note.strip()) < 5:
        raise PlanError("Say why the change is returned, so the team knows what to do next.")
    s.execute(text("UPDATE plan_revisions SET status = :st, decided_by = :e, decided_as = :a, decided_at = now(), decision_note = :n "
                   "WHERE id = :i"),
              {"st": "approved" if approve_it else "rejected", "e": email, "a": acting, "n": note.strip()[:500] or None, "i": r.id})
    if approve_it:
        start, when, rows = _apply_changes(s, p, r.changes, check=False)
        for row, d, l in rows:
            s.execute(text("UPDATE project_tasks SET duration = :d, links = CAST(:l AS jsonb), start_date = :s, finish_date = :f WHERE id = :i"),
                      {"d": d, "l": json.dumps(l), "s": when[row.key][0], "f": when[row.key][1], "i": row.id})
        s.execute(text("UPDATE project_plans SET start_date = :s, revision = revision + 1 WHERE id = :p"), {"s": start, "p": p.id})
        s.execute(text("UPDATE plan_revisions SET applied_at = now() WHERE id = :i"), {"i": r.id})
        finish = max(f for _, f in when.values())
        s.execute(text("UPDATE projects SET target_commissioning = :f WHERE code = :c"), {"f": finish, "c": code})
    return plan(s, code)


def withdraw_revision(s: Session, code: str, rev_id: Any, email: str) -> dict[str, Any]:
    p = _approved(s, code)
    r = _pending(s, p, rev_id)
    if r.requested_by != email:
        raise PlanError("Only the person who proposed the change can withdraw it.", 403)
    s.execute(text("UPDATE plan_revisions SET status = 'withdrawn', decided_by = :e, decided_at = now() WHERE id = :i"),
              {"e": email, "i": r.id})
    return plan(s, code)


def revisions(s: Session, plan_id: Any) -> list[dict[str, Any]]:
    rows = s.execute(text(
        "SELECT v.*, (SELECT full_name FROM users u WHERE u.email = v.requested_by) AS req_name, "
        "(SELECT full_name FROM users u WHERE u.email = v.decided_by) AS dec_name "
        "FROM plan_revisions v WHERE v.plan_id = :p ORDER BY v.number DESC"), {"p": plan_id}).all()
    label = {"pending": "Waiting for approval", "approved": "Approved", "rejected": "Returned", "withdrawn": "Withdrawn"}
    return [{"id": str(r.id), "number": r.number, "status": r.status, "status_label": label[r.status],
             "reason_code": r.reason_code, "reason_label": DELAY_REASONS[r.reason_code], "reason": r.reason,
             "preview": r.preview, "requested_by": r.req_name or r.requested_by, "requested_email": r.requested_by,
             "requested_at": r.requested_at.isoformat(), "decided_by": r.dec_name or r.decided_by, "decided_as": r.decided_as,
             "decided_at": r.decided_at.isoformat() if r.decided_at else None, "decision_note": r.decision_note} for r in rows]


def revision_flags(s: Session, out: dict[str, Any], email: str) -> None:
    """What this person may do with the waiting change, if there is one."""
    pend = next((v for v in out.get("revisions", []) if v["status"] == "pending"), None)
    acting, _ = _approver(s, email)
    out["pending_revision"] = pend
    out["can_decide_revision"] = bool(pend and acting and pend["requested_email"] != email)
    out["can_withdraw_revision"] = bool(pend and pend["requested_email"] == email)
