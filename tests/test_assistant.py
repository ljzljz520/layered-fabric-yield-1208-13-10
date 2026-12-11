"""Tests for the lay-adjustment assistant (domain, strict sets, ledger,
30-plan generation, the 20-order reconciliation campaign and the HTTP API).

Run from the repository root::

    python3 -m unittest tests.test_assistant -v
"""

from __future__ import annotations

import io
import json
import contextlib
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace

from fabric_nesting.assistant.domain import (
    REVIEW_ORDERS,
    STYLES,
    WORKSHOP_ROLLS,
    build_review_catalog,
)
from fabric_nesting.assistant.ledger import (
    AssistantService,
    RollQuotaLedger,
)
from fabric_nesting.assistant.packing import plan_generation_seconds
from fabric_nesting.assistant.reconcile import run_review
from fabric_nesting.assistant.sets import count_complete_sets, preview_sets
from fabric_nesting.assistant.server import run_in_thread
from fabric_nesting.cli import main


class StrictSetAccountingTests(unittest.TestCase):
    def test_bom_every_component_required(self):
        jk = STYLES["STY-JK"]
        # All paired panels + sleeves present, collar missing -> zero sets.
        missing_collar = {
            "JK-BODY-L": 3, "JK-BODY-R": 3,
            "JK-SLV-L": 3, "JK-SLV-R": 3,
        }
        self.assertEqual(count_complete_sets(jk, missing_collar), 0)
        missing_collar["JK-COLLAR"] = 3
        self.assertEqual(count_complete_sets(jk, missing_collar), 3)
        # Quantities are floored per BOM line.
        uneven = dict(missing_collar, **{"JK-COLLAR": 2})
        self.assertEqual(count_complete_sets(jk, uneven), 2)

    def test_isolated_lone_left_panels_never_book_a_set(self):
        tr = STYLES["STY-TR"]
        # Five stray left legs on the floor, no right legs / waistbands.
        stray = {"TR-LEG-L": 5}
        self.assertEqual(count_complete_sets(tr, stray), 0)

        added = {"TR-LEG-R": 3, "TR-WAIST": 3}
        sp = preview_sets(
            tr, stray, added,
            shortage={"TR-LEG-R": 3, "TR-WAIST": 3},
        )
        self.assertEqual(sp.before_sets, 0)
        # After the re-lay: L=5, R=3, waist=3 -> exactly 3 complete sets.
        self.assertEqual(sp.after_sets, 3)
        self.assertEqual(sp.gained_sets, 3)
        self.assertTrue(sp.covered)
        # The wrong "count every left panel" bookkeeping would report 5.
        self.assertEqual(sp.lone_left_stray, 5)
        self.assertEqual(sp.naive_left_guess, 5)
        self.assertGreater(sp.naive_left_guess, sp.gained_sets)
        self.assertIn("孤立左片不充套", sp.to_dict()["rule"])

    def test_extra_lone_left_after_cut_still_capped_by_pairs(self):
        dr = STYLES["STY-DR"]
        # Cut 4 right bodices/skirts and all lefts are abundant -> 4 sets.
        added = {
            "DR-BODICE-L": 10, "DR-BODICE-R": 4,
            "DR-SKIRT-L": 10, "DR-SKIRT-R": 4,
        }
        sp = preview_sets(dr, {}, added)
        self.assertEqual(sp.gained_sets, 4)
        self.assertEqual(sp.naive_left_guess, 20)


class ReviewCatalogTests(unittest.TestCase):
    def test_exactly_twenty_fixed_orders(self):
        self.assertEqual(len(REVIEW_ORDERS), 20)
        self.assertEqual(
            [o.order_id for o in REVIEW_ORDERS],
            [f"ORD-2026-{i:03d}" for i in range(1, 21)],
        )

    def test_strips_and_stray_trap_shape(self):
        roll_ids = {r.roll_id for r in WORKSHOP_ROLLS[:2]}
        for order in REVIEW_ORDERS:
            self.assertEqual(len(order.strips), 7)
            residual = [s for s in order.strips if s.origin == "residual"]
            rolls = [s for s in order.strips if s.origin == "roll"]
            self.assertEqual(len(residual), 5)
            self.assertEqual(len(rolls), 2)
            self.assertTrue(all(s.width >= 560 for s in residual))
            for s in rolls:
                self.assertIn(s.roll_id, roll_ids)
                roll = next(r for r in WORKSHOP_ROLLS if r.roll_id == s.roll_id)
                self.assertEqual(s.width, roll.width_mm)
            # Every order embeds the isolated-left trap.
            self.assertGreater(order.to_summary()["stray_left"], 0)
            self.assertTrue(order.shortage)
            for line in order.shortage:
                self.assertGreater(line.qty, 0)

    def test_catalog_is_deterministic(self):
        again = build_review_catalog(seed=20261211)
        self.assertEqual(
            [(o.order_id, o.confirmed_sets,
              tuple(s.strip_id for s in o.strips),
              dict(o.stray)) for o in again],
            [(o.order_id, o.confirmed_sets,
              tuple(s.strip_id for s in o.strips),
              dict(o.stray)) for o in REVIEW_ORDERS],
        )


class PlanGenerationTests(unittest.TestCase):
    def test_thirty_plans_fast_and_recommended_completes_order(self):
        order = REVIEW_ORDERS[0]
        plans, seconds = plan_generation_seconds(order, threads=4)
        self.assertEqual(len(plans), 30)
        self.assertLess(seconds, 2.0,
                        f"30 plans took {seconds:.3f}s on 4 threads")
        self.assertEqual([p.plan_id for p in plans],
                         [f"PLAN-{i:02d}" for i in range(1, 31)])
        recommended = [p for p in plans if p.strategy.recommended]
        self.assertEqual(len(recommended), 1)
        rec = recommended[0]
        self.assertEqual(rec.plan_id, "PLAN-01")
        self.assertIsNotNone(rec.set_preview)
        sp = rec.set_preview
        self.assertEqual(sp.gained_sets, order.confirmed_sets)
        self.assertEqual(sp.after_sets, order.confirmed_sets)
        self.assertTrue(sp.covered)
        # Every plan was actually evaluated by the native engine.
        for p in plans:
            self.assertIsNotNone(p.set_preview)
            self.assertTrue(p.evaluated)
            self.assertGreaterEqual(len(p.cut_placement_index), 0)


class LedgerStateMachineTests(unittest.TestCase):
    def test_ledger_reserve_release_debit_invariants(self):
        ledger = RollQuotaLedger()
        before = {rid: r.remaining_mm for rid, r in ledger.rolls.items()}

        ev = ledger.reserve("T-1", {"ROLL-A1": 3000})
        self.assertEqual(ev["kind"], "reserve")
        self.assertEqual(ledger.rolls["ROLL-A1"].remaining_mm, before["ROLL-A1"])
        self.assertEqual(ledger.reserved_mm["ROLL-A1"], 3000)
        snap = ledger.snapshot()
        a1 = next(r for r in snap["rolls"] if r["roll_id"] == "ROLL-A1")
        self.assertEqual(a1["available_mm"], before["ROLL-A1"] - 3000)

        ledger.release("T-1", {"ROLL-A1": 3000})
        self.assertNotIn("ROLL-A1", ledger.reserved_mm)
        self.assertEqual(ledger.rolls["ROLL-A1"].remaining_mm, before["ROLL-A1"])

        ledger.reserve("T-2", {"ROLL-A1": 3000})
        ledger.debit("T-2", {"ROLL-A1": 3000})
        self.assertEqual(ledger.rolls["ROLL-A1"].remaining_mm,
                         before["ROLL-A1"] - 3000)
        self.assertNotIn("ROLL-A1", ledger.reserved_mm)
        self.assertEqual([e["kind"] for e in ledger.events],
                         ["reserve", "release", "reserve", "debit"])
        # Ledger owns copies: the shared workshop catalog must stay pristine.
        self.assertEqual(
            next(r for r in WORKSHOP_ROLLS if r.roll_id == "ROLL-A1").remaining_mm,
            18600)

    def test_service_approve_then_cancel_deducts_nothing(self):
        svc = AssistantService()
        svc.plans_for_order("ORD-2026-001")
        before = {r["roll_id"]: r["remaining_mm"]
                  for r in svc.ledger.snapshot()["rolls"]}

        ticket = svc.approve("ORD-2026-001", "PLAN-01")
        self.assertEqual(ticket.status, "signed")
        state = svc.state()
        for roll in state["ledger"]["rolls"]:
            self.assertEqual(roll["remaining_mm"], before[roll["roll_id"]],
                             "approve must only freeze, never deduct")
            self.assertEqual(roll["reserved_mm"],
                             ticket.allocations_mm.get(roll["roll_id"], 0))

        cancelled = svc.cancel(ticket.ticket_id)
        self.assertEqual(cancelled.status, "cancelled")
        state = svc.state()
        for roll in state["ledger"]["rolls"]:
            self.assertEqual(roll["remaining_mm"], before[roll["roll_id"]],
                             "cancel must restore quota exactly")
            self.assertEqual(roll["reserved_mm"], 0)
        settlement = cancelled.history[-1]
        self.assertEqual(settlement["kind"], "cancel_settlement")
        for rid, deducted in settlement["deducted_mm"].items():
            self.assertEqual(deducted, 0)
        # The settlement also enters the immutable ledger event stream.
        ledger_kinds = [e["kind"] for e in svc.ledger.events]
        self.assertIn("cancel_settlement", ledger_kinds)
        settlement_event = next(
            e for e in svc.ledger.events
            if e["kind"] == "cancel_settlement")
        self.assertTrue(all(
            v == 0 for v in settlement_event["deducted_mm"].values()))

        with self.assertRaises(ValueError):
            svc.cancel(ticket.ticket_id)

    def test_service_issue_debits_exact_allocations(self):
        svc = AssistantService()
        svc.plans_for_order("ORD-2026-002")
        before = {r["roll_id"]: r["remaining_mm"]
                  for r in svc.ledger.snapshot()["rolls"]}
        ticket = svc.approve("ORD-2026-002", "PLAN-01")
        issued = svc.issue(ticket.ticket_id)
        self.assertEqual(issued.status, "issued")
        for rid, amount in ticket.allocations_mm.items():
            self.assertEqual(svc.ledger.rolls[rid].remaining_mm,
                             before[rid] - amount)
        with self.assertRaises(ValueError):
            svc.issue(ticket.ticket_id)
        with self.assertRaises(ValueError):
            svc.cancel(ticket.ticket_id)

    def test_zero_gain_plan_cannot_be_approved(self):
        svc = AssistantService(catalog=[REVIEW_ORDERS[0]])
        fake = SimpleNamespace(
            plan_id="PLAN-ZERO",
            roll_usage_mm={},
            set_preview=SimpleNamespace(gained_sets=0),
            to_dict=lambda: {},
        )
        svc._plan_cache["ORD-2026-001"] = [fake]
        with self.assertRaises(ValueError):
            svc.approve("ORD-2026-001", "PLAN-ZERO")
        self.assertEqual(svc.tickets, {})
        self.assertEqual(svc.ledger.events, [])


class ReviewCampaignTests(unittest.TestCase):
    def test_full_20_order_campaign_all_gates_pass(self):
        report = run_review(verbose=False, write=False)
        if not report.passed:
            self.fail("review gates failed: "
                      + json.dumps(report.gates, ensure_ascii=False))
        g = report.gates
        self.assertTrue(g["twenty_orders_completable"])
        self.assertTrue(g["reconciliation_exact"])
        self.assertTrue(g["computation_saving_75pct"])
        self.assertTrue(g["plans_30_within_2s_quadcore"])
        self.assertEqual(g["orders_reviewed"], 20)
        self.assertEqual(g["plan_count_per_order"], 30)
        self.assertEqual(report.total_plans, 600)

        rec = report.reconciliation
        self.assertEqual(rec["plans_reconciled"], 600)
        self.assertEqual(rec["id_map_mismatch_count"], 0)
        self.assertEqual(rec["aggregate_mismatch_count"], 0)
        self.assertEqual(rec["consolidation_mismatch_count"], 0)
        self.assertEqual(rec["spec_reference_mismatch_orders"], [])
        self.assertTrue(rec["exact_match"])

        t = report.timing
        self.assertLessEqual(t["ratio_native_over_reference"], 0.25)
        self.assertGreaterEqual(t["saved_fraction"], 0.75)
        self.assertLess(report.plan_generation_max_seconds, 2.0)

        self.assertEqual(len(report.style_rows), 20)
        for row in report.style_rows:
            self.assertTrue(row["completion_pass"], row["order_id"])
            self.assertTrue(row["left_match"], row["order_id"])
            self.assertTrue(row["right_match"], row["order_id"])
            self.assertTrue(row["widths_match"], row["order_id"])
            self.assertTrue(row["id_map_match"], row["order_id"])
            self.assertTrue(row["spec_reference_match"], row["order_id"])
            for w in row["width_rows"]:
                self.assertTrue(w["match"],
                                f"{row['order_id']} {w['strip_id']}")


class CliAssistantTests(unittest.TestCase):
    def test_assistant_plan_command(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["assistant-plan", "ORD-2026-001", "--threads", "4"])
        out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("generated 30 plans", out)
        self.assertIn("PLAN-01", out)
        self.assertIn("ORD-2026-001", out)

    def test_assistant_plan_unknown_order_exit_2(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["assistant-plan", "ORD-9999-999"])
        self.assertEqual(rc, 2)
        self.assertIn("unknown order", buf.getvalue())


class HttpWorkbenchTests(unittest.TestCase):
    def setUp(self):
        self.service = AssistantService()
        self.httpd, self.thread = run_in_thread(self.service, port=0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type"), resp.read()

    def _get_json(self, path):
        try:
            status, _ctype, raw = self._get(path)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        return status, json.loads(raw.decode("utf-8"))

    def _post_json(self, path, payload):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_static_assets_and_api_approve_cancel_flow(self):
        status, ctype, html = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("铺布调整助手".encode("utf-8"), html)

        status, ctype, js = self._get("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", ctype)
        self.assertIn("renderPreview".encode("utf-8"), js)
        status, _ctype, css = self._get("/styles.css")
        self.assertEqual(status, 200)
        self.assertIn(".plan-row".encode("utf-8"), css)

        status, data = self._get_json("/api/orders")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["orders"]), 20)
        self.assertEqual(data["orders"][0]["order_id"], "ORD-2026-001")

        status, plans_data = self._get_json(
            "/api/plans?order_id=ORD-2026-001")
        self.assertEqual(status, 200)
        self.assertEqual(plans_data["plan_count"], 30)
        self.assertLess(plans_data["generation_seconds"], 2.0)
        rec = next(p for p in plans_data["plans"] if p["recommended"])
        self.assertEqual(rec["plan_id"], "PLAN-01")
        self.assertGreater(rec["sets"]["gained_sets"], 0)
        self.assertTrue(rec["sets"]["shortage_covered"])

        _status, state0 = self._get_json("/api/state")
        remaining0 = {r["roll_id"]: r["remaining_mm"]
                      for r in state0["ledger"]["rolls"]}

        status, approved = self._post_json(
            "/api/approve",
            {"order_id": "ORD-2026-001", "plan_id": "PLAN-01"},
        )
        self.assertEqual(status, 201, approved)
        ticket = approved["ticket"]
        self.assertEqual(ticket["status"], "signed")
        self.assertIn("冻结未扣", ticket["status_cn"])
        for roll in approved["state"]["ledger"]["rolls"]:
            self.assertEqual(roll["remaining_mm"], remaining0[roll["roll_id"]])
            self.assertEqual(
                roll["reserved_mm"],
                ticket["allocations_mm"].get(roll["roll_id"], 0),
            )

        status, cancelled = self._post_json(
            "/api/cancel", {"ticket_id": ticket["ticket_id"]})
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(cancelled["ticket"]["status"], "cancelled")
        for roll in cancelled["state"]["ledger"]["rolls"]:
            self.assertEqual(roll["remaining_mm"], remaining0[roll["roll_id"]])
            self.assertEqual(roll["reserved_mm"], 0)

        # A second signed ticket can be issued and must debit exactly.
        status, approved2 = self._post_json(
            "/api/approve",
            {"order_id": "ORD-2026-001", "plan_id": "PLAN-01"},
        )
        self.assertEqual(status, 201, approved2)
        t2 = approved2["ticket"]
        status, issued = self._post_json(
            "/api/issue", {"ticket_id": t2["ticket_id"]})
        self.assertEqual(status, 200, issued)
        self.assertEqual(issued["ticket"]["status"], "issued")
        for roll in issued["state"]["ledger"]["rolls"]:
            self.assertEqual(
                roll["remaining_mm"],
                remaining0[roll["roll_id"]]
                - t2["allocations_mm"].get(roll["roll_id"], 0),
            )

        # Unknown plan -> structured 404.
        status, err = self._post_json(
            "/api/approve",
            {"order_id": "ORD-2026-001", "plan_id": "PLAN-99"},
        )
        self.assertEqual(status, 404)
        self.assertIn("error", err)

        # Unknown order on plans -> KeyError mapped to 404.
        status, err = self._get_json("/api/plans?order_id=ORD-9999-999")
        self.assertEqual(status, 404)
        self.assertIn("error", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
