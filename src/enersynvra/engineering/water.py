"""Water and wastewater treatment: sales-stage sizing and the bill of materials from a template.

Flow, loads and removal are worked out from the capacity and the inlet and outlet quality; the outlet is checked against
a discharge or use standard. The bill of materials comes from a template whose quantities scale with capacity, flow or
organic load. This is a sales-stage estimate, good for the proposal and the bill of materials; the detailed process design
is the engineer's, and every figure is shown with how it was worked out.

Templates also serve control panels: a panel design is a template multiplied by the number of sets.

Pure functions only: no database.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .design import BomLine, Check, DesignError, Item

PROCESSES = {
    "ro": "Reverse osmosis (RO) plant",
    "stp": "Sewage treatment plant (STP)",
    "etp": "Effluent treatment plant (ETP)",
    "wtp": "Water treatment plant (filtration)",
    "softener": "Water softener",
}
PARAMS = {"ph": ("pH", ""), "tds": ("TDS", "mg/l"), "tss": ("TSS", "mg/l"), "bod": ("BOD", "mg/l"), "cod": ("COD", "mg/l"),
          "oil_grease": ("Oil and grease", "mg/l"), "hardness": ("Hardness", "mg/l as CaCO₃")}

# The usual limit each process is checked against. These are starting points: the plant's consent conditions decide,
# and the engineer enters them as the outlet targets.
STANDARDS: dict[str, tuple[str, dict[str, Decimal]]] = {
    "stp": ("CPCB sewage treatment norms (2017)", {"bod": Decimal(30), "tss": Decimal(100), "cod": Decimal(250)}),
    "etp": ("General standards for discharge to inland surface water", {"bod": Decimal(30), "cod": Decimal(250), "tss": Decimal(100),
                                                                           "oil_grease": Decimal(10)}),
    "ro": ("IS 10500 drinking water, acceptable limit", {"tds": Decimal(500)}),
    "wtp": ("IS 10500 drinking water, acceptable limit", {"tds": Decimal(500)}),
    "softener": ("IS 10500 drinking water, acceptable limit", {"hardness": Decimal(200)}),
}
PH_RANGE = (Decimal("5.5"), Decimal("9.0"))
BASES = {"fixed": "Fixed", "per_kld": "Per KLD of capacity", "per_m3h": "Per m³/h of design flow", "per_feed_m3h": "Per m³/h of RO feed",
         "per_kg_bod": "Per kg/day of BOD load", "per_set": "Per set"}
# Typical raw water and sewage quality, so a new design starts with sensible figures the engineer then replaces with the
# customer's analysis report.
DEFAULT_QUALITY: dict[str, dict[str, Any]] = {
    "stp": {"hours": "20", "peak_factor": "2", "inlet": {"ph": "7.2", "bod": "250", "cod": "450", "tss": "300"},
            "outlet": {"ph": "7.5", "bod": "10", "cod": "50", "tss": "20"}},
    "etp": {"hours": "20", "peak_factor": "1.5", "inlet": {"ph": "6.5", "bod": "800", "cod": "2000", "tss": "400", "oil_grease": "40"},
            "outlet": {"ph": "7.5", "bod": "30", "cod": "250", "tss": "100", "oil_grease": "10"}},
    "ro": {"hours": "20", "recovery_pct": "70", "inlet": {"ph": "7.4", "tds": "1500", "hardness": "400"}, "outlet": {"tds": "100"}},
    "wtp": {"hours": "20", "inlet": {"ph": "7.4", "tds": "450", "tss": "60"}, "outlet": {"tds": "450", "tss": "5"}},
    "softener": {"hours": "20", "inlet": {"hardness": "400"}, "outlet": {"hardness": "10"}},
}

RO_REJECTION = Decimal("0.97")      # salt rejection of a single pass of brackish-water membranes


def _q(v: Decimal, places: str = "0.01") -> Decimal:
    return v.quantize(Decimal(places), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class TemplateLine:
    item_code: str
    basis: str
    qty: Decimal
    round_up: bool = True
    note: str = ""


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    kind: str
    process: str | None
    min_capacity: Decimal | None
    max_capacity: Decimal | None
    lines: tuple[TemplateLine, ...]


@dataclass
class WaterInput:
    template_id: str
    capacity: Decimal                         # KLD for water; number of sets for panels
    hours: Decimal = Decimal(20)              # operating hours a day
    peak_factor: Decimal = Decimal("1.5")
    recovery_pct: Decimal = Decimal(70)       # RO only
    inlet: dict[str, Decimal] = field(default_factory=dict)
    outlet: dict[str, Decimal] = field(default_factory=dict)


@dataclass
class WaterResult:
    kind: str
    process: str | None
    capacity: Decimal
    flow_m3h: Decimal
    peak_m3h: Decimal
    loads: dict[str, Decimal]
    removal: dict[str, Decimal]
    ro: dict[str, Decimal] | None
    standard: str | None
    limits: dict[str, Decimal]
    checks: list[Check]
    bom: list[BomLine]
    template: Template

    @property
    def ok(self) -> bool:
        return not any(c.status == "fail" for c in self.checks)

    @property
    def bom_total(self) -> Decimal:
        return _q(sum((b.amount for b in self.bom), Decimal(0)))


def _basis_value(basis: str, inp: WaterInput, flow: Decimal, feed_m3h: Decimal | None, bod_kg: Decimal | None) -> Decimal:
    if basis == "fixed":
        return Decimal(1)
    if basis in ("per_kld", "per_set"):
        return inp.capacity
    if basis == "per_m3h":
        return flow
    if basis == "per_feed_m3h":
        return feed_m3h if feed_m3h is not None else flow
    if basis == "per_kg_bod":
        return bod_kg or Decimal(0)
    raise DesignError(f"Unknown quantity basis {basis}.")


def bom_from_template(t: Template, items: dict[str, Item], inp: WaterInput, flow: Decimal, feed_m3h: Decimal | None,
                      bod_kg: Decimal | None) -> list[BomLine]:
    out: list[BomLine] = []
    for ln in t.lines:
        it = items.get(ln.item_code)
        if it is None:
            raise DesignError(f"The template uses {ln.item_code}, which is not an active item in the item master. Fix the template.")
        raw = ln.qty * _basis_value(ln.basis, inp, flow, feed_m3h, bod_kg)
        qty = Decimal(math.ceil(raw)) if ln.round_up else _q(raw, "0.001")
        if qty <= 0:
            continue
        how = BASES.get(ln.basis, ln.basis)
        basis = "From the template" if ln.basis == "fixed" else f"{how}: {ln.qty.normalize():f} × {_q(raw / ln.qty if ln.qty else Decimal(0)).normalize():f}"
        if ln.note:
            basis += f" ({ln.note})"
        out.append(BomLine(it.code, it.name, it.category, it.unit, qty, it.unit_cost, basis))
    # Keep each category together, in the order the template first uses it, so the BOM reads in sections.
    first = {c: i for i, c in reversed(list(enumerate(x.category for x in out)))}
    return sorted(out, key=lambda x: first[x.category])


def compute(inp: WaterInput, t: Template, items: dict[str, Item]) -> WaterResult:
    if inp.capacity <= 0:
        raise DesignError("Enter the capacity.")
    checks: list[Check] = []
    if t.min_capacity is not None and inp.capacity < t.min_capacity or t.max_capacity is not None and inp.capacity > t.max_capacity:
        rng = f"{t.min_capacity.normalize():f} to {t.max_capacity.normalize():f}" if t.min_capacity is not None and t.max_capacity is not None else ""
        checks.append(Check("range", "warn", f"The template {t.name} is meant for {rng} {'KLD' if t.kind == 'water' else 'sets'}; "
                                              "check the quantities or choose another template."))
    if t.kind != "water":
        bom = bom_from_template(t, items, inp, Decimal(0), None, None)
        if not bom:
            checks.append(Check("bom", "fail", "The template gives no lines for this quantity."))
        return WaterResult(t.kind, None, inp.capacity, Decimal(0), Decimal(0), {}, {}, None, None, {}, checks, bom, t)

    if not (Decimal(4) <= inp.hours <= Decimal(24)):
        raise DesignError("Operating hours a day are between 4 and 24.")
    if not (Decimal(1) <= inp.peak_factor <= Decimal(4)):
        raise DesignError("The peak factor is between 1 and 4.")
    flow = _q(inp.capacity / inp.hours, "0.001")
    peak = _q(flow * inp.peak_factor, "0.001")
    loads: dict[str, Decimal] = {k: _q(inp.capacity * inp.inlet[k] / 1000) for k in ("bod", "cod", "tss") if k in inp.inlet}
    removal = {k: _q((inp.inlet[k] - inp.outlet[k]) / inp.inlet[k] * 100, "0.1")
               for k in PARAMS if k != "ph" and k in inp.inlet and k in inp.outlet and inp.inlet[k] > 0}
    process = t.process
    std_name, limits = STANDARDS.get(process or "", (None, {}))
    for k, lim in limits.items():
        label = PARAMS[k][0]
        if k not in inp.outlet:
            checks.append(Check(f"target-{k}", "warn", f"Enter the outlet {label} to check it against {lim.normalize():f} mg/l."))
        elif inp.outlet[k] > lim:
            checks.append(Check(f"target-{k}", "fail", f"Outlet {label} of {inp.outlet[k].normalize():f} is above the "
                                                       f"{lim.normalize():f} limit of the {std_name}."))
        else:
            checks.append(Check(f"target-{k}", "pass", f"Outlet {label} {inp.outlet[k].normalize():f} is within {lim.normalize():f}."))
    for k in inp.outlet:
        if k != "ph" and k in inp.inlet and inp.outlet[k] > inp.inlet[k]:
            checks.append(Check(f"inlet-{k}", "warn", f"The outlet {PARAMS[k][0]} is higher than the inlet."))
    if "ph" in inp.outlet and process in ("stp", "etp") and not (PH_RANGE[0] <= inp.outlet["ph"] <= PH_RANGE[1]):
        checks.append(Check("ph", "fail", f"Outlet pH {inp.outlet['ph']} is outside {PH_RANGE[0]} to {PH_RANGE[1]}."))
    if process in ("stp", "etp") and "bod" in inp.inlet and "cod" in inp.inlet and inp.inlet["cod"] > 0:
        ratio = inp.inlet["bod"] / inp.inlet["cod"]
        if ratio < Decimal("0.3"):
            checks.append(Check("biodegradable", "warn", f"BOD/COD of {_q(ratio)} is low: the effluent is hard to treat biologically; "
                                                         "plan physico-chemical treatment ahead of the biology."))
    ro = None
    feed_m3h = None
    if process == "ro":
        r = inp.recovery_pct / 100
        if not (Decimal("0.3") <= r <= Decimal("0.9")):
            raise DesignError("RO recovery is between 30 and 90%.")
        feed = _q(inp.capacity / r)
        feed_m3h = _q(feed / inp.hours, "0.001")
        ro = {"recovery_pct": inp.recovery_pct, "feed_kld": feed, "reject_kld": _q(feed - inp.capacity), "feed_m3h": feed_m3h}
        if not (Decimal(50) <= inp.recovery_pct <= Decimal(80)):
            checks.append(Check("recovery", "warn", f"A recovery of {inp.recovery_pct.normalize():f}% is unusual for brackish water; "
                                                    "50 to 80% is typical."))
        if "tds" in inp.inlet:
            permeate = _q(inp.inlet["tds"] * (1 - RO_REJECTION), "1")
            ro["permeate_tds"] = permeate
            if "tds" in inp.outlet and inp.outlet["tds"] < permeate:
                checks.append(Check("passes", "warn", f"A single pass gives about {permeate.normalize():f} mg/l TDS; the target of "
                                                      f"{inp.outlet['tds'].normalize():f} needs a second pass or polishing."))
            if inp.inlet["tds"] > 10000:
                checks.append(Check("seawater", "warn", "Inlet TDS above 10,000 mg/l needs seawater membranes and pressures."))
    bom = bom_from_template(t, items, inp, flow, feed_m3h, loads.get("bod"))
    if not bom:
        checks.append(Check("bom", "fail", "The template gives no lines for this capacity."))
    return WaterResult("water", process, inp.capacity, flow, peak, loads, removal, ro, std_name, limits, checks, bom, t)


def result_json(r: WaterResult) -> dict[str, Any]:
    def s(v: Any) -> str:
        return f"{Decimal(v).normalize():f}"
    return {
        "kind": r.kind, "process": r.process, "process_label": PROCESSES.get(r.process or "", None),
        "template": {"id": r.template.id, "name": r.template.name},
        "capacity": s(r.capacity), "flow_m3h": s(r.flow_m3h), "peak_m3h": s(r.peak_m3h),
        "loads": {k: s(v) for k, v in r.loads.items()}, "removal": {k: s(v) for k, v in r.removal.items()},
        "ro": {k: s(v) for k, v in r.ro.items()} if r.ro else None,
        "standard": r.standard, "limits": {k: s(v) for k, v in r.limits.items()},
        "ok": r.ok, "checks": [{"key": c.key, "status": c.status, "message": c.message} for c in r.checks],
        "bom_total": str(r.bom_total),
        "cost_per_unit": str(_q(r.bom_total / r.capacity)) if r.capacity else None,
        # Solar fields, so lists and quotations built for solar read a water or panel design without special cases.
        "dc_kwp": "0", "ac_kw": "0", "annual_kwh": "0", "yield_kwh_per_kwp": "0", "cost_per_wp": None,
    }


def template_from_row(r: Any) -> Template:
    return Template(str(r.id), r.name, r.kind, r.process, Decimal(r.min_capacity) if r.min_capacity is not None else None,
                    Decimal(r.max_capacity) if r.max_capacity is not None else None,
                    tuple(TemplateLine(x["item_code"], x["basis"], Decimal(str(x["qty"])), bool(x.get("round_up", True)), x.get("note", ""))
                          for x in r.lines))


def input_from(raw: dict[str, Any]) -> WaterInput:
    def d(v: Any, default: str | None = None) -> Decimal:
        try:
            out = Decimal(str(v if v not in (None, "") else default))
        except Exception:
            raise DesignError("Enter numbers for capacity, hours and quality.") from None
        if not out.is_finite() or out < 0 or out > Decimal("100000000"):
            raise DesignError("Enter sensible numbers for capacity, hours and quality.")
        return out

    def quality(q: Any) -> dict[str, Decimal]:
        out = {}
        for k, v in (q or {}).items():
            if k in PARAMS and v not in (None, ""):
                out[k] = d(v)
        return out
    if not raw.get("template_id"):
        raise DesignError("Choose a template.")
    return WaterInput(str(raw["template_id"]), d(raw.get("capacity")), d(raw.get("hours"), "20"), d(raw.get("peak_factor"), "1.5"),
                      d(raw.get("recovery_pct"), "70"), quality(raw.get("inlet")), quality(raw.get("outlet")))


def input_dict(i: WaterInput) -> dict[str, Any]:
    def s(v: Any) -> str:
        return f"{Decimal(v).normalize():f}"
    return {"template_id": i.template_id, "capacity": s(i.capacity), "hours": s(i.hours), "peak_factor": s(i.peak_factor),
            "recovery_pct": s(i.recovery_pct), "inlet": {k: s(v) for k, v in i.inlet.items()}, "outlet": {k: s(v) for k, v in i.outlet.items()}}
