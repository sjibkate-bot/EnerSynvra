"""Command line for the posting proof of concept.

    python -m enersynvra.posting.cli rules                 # list the India EPC rule set
    python -m enersynvra.posting.cli golden                # post the blueprint scenario, check control totals
    python -m enersynvra.posting.cli simulate events.json  # dry-run events from a file, nothing posted
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import PostingEvent
from .money import fmt
from .simulator import render, simulate
from .templates import india_epc


def _load_events(path: Path) -> list[PostingEvent]:
    raw = json.loads(path.read_text(), parse_float=str)  # never let JSON floats become binary floats
    return [
        PostingEvent.of(
            event_key=e["event_key"],
            company=e.get("company", india_epc.COMPANY),
            event_type=e["event_type"],
            event_date=date.fromisoformat(e["event_date"]),
            source_document=e.get("source_document", ""),
            amounts={k: str(v) for k, v in e["amounts"].items()},
            attributes=e.get("attributes", {}),
            dimensions=e.get("dimensions", {}),
        )
        for e in raw
    ]


def cmd_rules() -> int:
    for r in india_epc.rule_book().all():
        sel = ", ".join(f"{k}={v}" for k, v in r.selectors.items()) or "any"
        print(f"{r.label:<26} {r.event_type:<28} when {sel:<40} {r.status.value} by {r.approved_by}")
        for ln in r.lines:
            print(f"    {ln.side.value:<6} {ln.account.describe():<16} {ln.amount_key}")
    return 0


def cmd_golden() -> int:
    eng = india_epc.engine()
    names = india_epc.account_names()
    for event in india_epc.golden_scenario():
        print(render(simulate(eng, event), names))
        eng.post(event, by="poc.runner")
        print()
    tb = eng.ledger.trial_balance(india_epc.COMPANY)
    print("Trial balance (debit positive)")
    for code, bal in tb.items():
        expected = Decimal(india_epc.GOLDEN_CONTROL_TOTALS.get(code, "0"))
        mark = "ok" if bal == expected else f"EXPECTED {fmt(expected)}"
        print(f"  {code} {names[code]:<30} {fmt(bal):>14}  {mark}")
    total = sum(tb.values(), Decimal("0"))
    print(f"  {'Total':<37} {fmt(total):>14}")
    failures = [c for c, v in india_epc.GOLDEN_CONTROL_TOTALS.items() if tb.get(c, Decimal("0")) != Decimal(v)]
    gp = -tb.get("410100", Decimal(0)) - tb.get("510100", Decimal(0))
    net_gst = -tb.get("220100", Decimal(0)) - tb.get("140100", Decimal(0))
    print(f"\nGross profit {fmt(gp)} | net GST payable {fmt(net_gst)} | journals {len(eng.ledger.journals())}")
    if failures or total != 0:
        print(f"FAILED: {failures or 'trial balance does not sum to zero'}")
        return 1
    print("All control totals match the blueprint.")
    return 0


def cmd_simulate(path: Path) -> int:
    eng = india_epc.engine()
    names = india_epc.account_names()
    bad = 0
    for event in _load_events(path):
        sim = simulate(eng, event)
        bad += 0 if sim.ok else 1
        print(render(sim, names))
        print()
    print(f"{bad} event(s) would go to the exception queue" if bad else "All events would post cleanly.")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="enersynvra-posting", description="Enervelo posting engine PoC")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rules", help="list the India EPC rule set")
    sub.add_parser("golden", help="post the blueprint golden scenario and check control totals")
    sim = sub.add_parser("simulate", help="dry-run events from a JSON file")
    sim.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "rules":
        return cmd_rules()
    if args.cmd == "golden":
        return cmd_golden()
    return cmd_simulate(args.file)


if __name__ == "__main__":
    sys.exit(main())

