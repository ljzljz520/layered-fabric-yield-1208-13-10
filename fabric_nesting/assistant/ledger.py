"""Warehouse leftover-roll quota ledger and the approve / withdraw state
machine for the re-lay assistant.

Money-like invariant (enforced by construction and tested):

* previewing a plan changes nothing;
* ``approve`` (师傅批准领布 / 签补铺单) only places a *reservation hold* on
  roll quota -- the roll's ``remaining_mm`` (余卷额度) is untouched;
* ``cancel`` (中途撤签反悔) releases the hold -- ``remaining_mm`` and the
  reserved total return exactly to the pre-approval values;
* ``issue`` (确认出库 / 开裁) is the only step that debits ``remaining_mm``.

Every transition appends an immutable event record, so the UI and the review
report can show the quota proof for a cancel.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field, replace
from typing import Mapping

from .domain import WORKSHOP_ROLLS, RollSpec


@dataclass
class RollQuotaLedger:
    rolls: dict[str, RollSpec] = field(
        default_factory=lambda: {
            r.roll_id: replace(r) for r in WORKSHOP_ROLLS})
    reserved_mm: dict[str, int] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    _seq: itertools.count = field(default_factory=itertools.count, repr=False)

    def _log(self, kind: str, ticket_id: str, allocations: Mapping[str, int],
             note: str) -> dict:
        event = {
            "seq": next(self._seq),
            "ts": round(time.time(), 3),
            "kind": kind,
            "ticket_id": ticket_id,
            "allocations_mm": {k: int(v) for k, v in allocations.items() if v},
            "remaining_after_mm": {
                rid: self.rolls[rid].remaining_mm for rid in self.rolls},
            "reserved_after_mm": dict(self.reserved_mm),
            "note": note,
        }
        self.events.append(event)
        return event

    def snapshot(self) -> dict:
        return {
            "rolls": [
                {
                    **r.to_dict(),
                    "reserved_mm": self.reserved_mm.get(r.roll_id, 0),
                    "available_mm": r.remaining_mm
                    - self.reserved_mm.get(r.roll_id, 0),
                }
                for r in self.rolls.values()
            ],
            "events": list(self.events),
        }

    def reserve(self, ticket_id: str, allocations: Mapping[str, int],
                note: str = "批准领布：冻结余卷额度（未扣减）") -> dict:
        for roll_id, amount in allocations.items():
            amount = int(amount)
            if amount <= 0:
                continue
            roll = self.rolls.get(roll_id)
            if roll is None:
                raise KeyError(f"unknown roll {roll_id}")
            already = self.reserved_mm.get(roll_id, 0)
            if already + amount > roll.remaining_mm:
                raise ValueError(
                    f"余卷 {roll_id} 额度不足：剩余 {roll.remaining_mm}mm，"
                    f"已冻结 {already}mm，本次申请 {amount}mm")
            self.reserved_mm[roll_id] = already + amount
        return self._log("reserve", ticket_id, allocations, note)

    def release(self, ticket_id: str, allocations: Mapping[str, int],
                note: str = "撤签反悔：释放冻结，余卷额度不扣减") -> dict:
        for roll_id, amount in allocations.items():
            amount = int(amount)
            if amount <= 0:
                continue
            current = self.reserved_mm.get(roll_id, 0)
            self.reserved_mm[roll_id] = max(0, current - amount)
            if self.reserved_mm[roll_id] == 0:
                self.reserved_mm.pop(roll_id, None)
        return self._log("release", ticket_id, allocations, note)

    def log_cancel_settlement(self, ticket_id: str, before: Mapping[str, int],
                              after: Mapping[str, int],
                              deducted: Mapping[str, int],
                              note: str = "撤签完成：余卷额度零扣减") -> dict:
        """Immutable settlement record proving a cancel deducted nothing."""
        event = {
            "seq": next(self._seq),
            "ts": round(time.time(), 3),
            "kind": "cancel_settlement",
            "ticket_id": ticket_id,
            "allocations_mm": {},
            "remaining_after_mm": {rid: int(after[rid]) for rid in after},
            "reserved_after_mm": dict(self.reserved_mm),
            "remaining_before_mm": {rid: int(before[rid]) for rid in before},
            "deducted_mm": {rid: int(v) for rid, v in deducted.items()},
            "note": note,
        }
        self.events.append(event)
        return event

    def debit(self, ticket_id: str, allocations: Mapping[str, int],
              note: str = "确认出库开裁：实际扣减余卷额度") -> dict:
        for roll_id, amount in allocations.items():
            amount = int(amount)
            if amount <= 0:
                continue
            roll = self.rolls[roll_id]
            held = self.reserved_mm.get(roll_id, 0)
            if held < amount or amount > roll.remaining_mm:
                raise ValueError(
                    f"出库扣减失败 {roll_id}: hold={held} debit={amount}")
            roll.remaining_mm -= amount
            self.reserved_mm[roll_id] = held - amount
            if self.reserved_mm[roll_id] == 0:
                self.reserved_mm.pop(roll_id, None)
        return self._log("debit", ticket_id, allocations, note)


TICKET_SIGNED = "signed"
TICKET_CANCELLED = "cancelled"
TICKET_ISSUED = "issued"


@dataclass
class Ticket:
    ticket_id: str
    order_id: str
    plan_id: str
    status: str
    allocations_mm: dict[str, int]
    created_ts: float
    updated_ts: float
    preview_sets_gained: int = 0
    history: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ticket_id": self.ticket_id,
            "order_id": self.order_id,
            "plan_id": self.plan_id,
            "status": self.status,
            "status_cn": {
                TICKET_SIGNED: "已签单·额度冻结未扣",
                TICKET_CANCELLED: "已撤签·额度未扣",
                TICKET_ISSUED: "已出库·额度已扣",
            }[self.status],
            "allocations_mm": dict(self.allocations_mm),
            "allocations_m": {k: round(v / 1000, 2)
                              for k, v in self.allocations_mm.items()},
            "preview_sets_gained": self.preview_sets_gained,
            "created_ts": self.created_ts,
            "updated_ts": self.updated_ts,
            "history": list(self.history),
        }


class AssistantService:
    """Application facade used by both the HTTP server and the tests."""

    def __init__(self, catalog: list | None = None,
                 ledger: RollQuotaLedger | None = None) -> None:
        from .domain import REVIEW_ORDERS
        self.orders: dict[str, OrderCase] = {
            o.order_id: o for o in (catalog or REVIEW_ORDERS)}
        self.ledger = ledger or RollQuotaLedger()
        self.tickets: dict[str, Ticket] = {}
        self._ticket_seq = itertools.count(1)
        self._plan_cache: dict[str, list] = {}

    # ---- read models ------------------------------------------------------
    def order_summary(self, order_id: str) -> dict:
        return self.orders[order_id].to_summary()

    def list_orders(self) -> list[dict]:
        return [o.to_summary() for o in self.orders.values()]

    def state(self) -> dict:
        return {
            "ledger": self.ledger.snapshot(),
            "tickets": [t.to_dict() for t in self.tickets.values()],
            "order_count": len(self.orders),
        }

    def plans_for_order(self, order_id: str, threads: int = 4,
                        force: bool = False) -> dict:
        order = self.orders[order_id]
        if force or order_id not in self._plan_cache:
            from .packing import plan_generation_seconds
            plans, seconds = plan_generation_seconds(order, threads=threads)
            self._plan_cache[order_id] = plans
            self._last_generation_seconds = seconds
        plans = self._plan_cache[order_id]
        return {
            "order_id": order_id,
            "generation_seconds": round(
                getattr(self, "_last_generation_seconds", 0.0), 4),
            "plan_count": len(plans),
            "plans": [p.to_dict() for p in plans],
        }

    def get_plan(self, order_id: str, plan_id: str):
        payload = self.plans_for_order(order_id)
        for p in self._plan_cache[order_id]:
            if p.plan_id == plan_id:
                return p
        raise KeyError(f"plan {plan_id} for order {order_id} not found")

    # ---- approval workflow ------------------------------------------------
    def approve(self, order_id: str, plan_id: str) -> Ticket:
        order = self.orders[order_id]
        plan = self.get_plan(order_id, plan_id)
        gained = plan.set_preview.gained_sets if plan.set_preview else 0
        if gained <= 0:
            raise ValueError(
                f"方案 {plan_id} 预览实打实增益为 0 套，不能批准领布")
        allocations = {rid: mm for rid, mm in plan.roll_usage_mm.items()
                       if mm > 0}
        ticket_id = f"BPU-{order_id[-3:]}-{next(self._ticket_seq):03d}"
        now = time.time()
        ticket = Ticket(
            ticket_id=ticket_id, order_id=order_id, plan_id=plan_id,
            status=TICKET_SIGNED, allocations_mm=allocations,
            created_ts=now, updated_ts=now,
            preview_sets_gained=(plan.set_preview.gained_sets
                                 if plan.set_preview else 0),
        )
        event = self.ledger.reserve(ticket_id, allocations)
        ticket.history.append(event)
        self.tickets[ticket_id] = ticket
        return ticket

    def cancel(self, ticket_id: str) -> Ticket:
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            raise KeyError(f"unknown ticket {ticket_id}")
        if ticket.status != TICKET_SIGNED:
            raise ValueError(
                f"签单 {ticket_id} 状态为 {ticket.status}，不能撤签")
        before = {rid: r.remaining_mm for rid, r in self.ledger.rolls.items()}
        event = self.ledger.release(ticket_id, ticket.allocations_mm)
        ticket.status = TICKET_CANCELLED
        ticket.updated_ts = time.time()
        ticket.history.append(event)
        after = {rid: r.remaining_mm for rid, r in self.ledger.rolls.items()}
        deducted = {rid: before[rid] - after[rid] for rid in before}
        settlement = self.ledger.log_cancel_settlement(
            ticket_id, before, after, deducted)
        ticket.history.append(settlement)
        return ticket

    def issue(self, ticket_id: str) -> Ticket:
        ticket = self.tickets.get(ticket_id)
        if ticket is None:
            raise KeyError(f"unknown ticket {ticket_id}")
        if ticket.status != TICKET_SIGNED:
            raise ValueError(
                f"签单 {ticket_id} 状态为 {ticket.status}，不能出库")
        event = self.ledger.debit(ticket_id, ticket.allocations_mm)
        ticket.status = TICKET_ISSUED
        ticket.updated_ts = time.time()
        ticket.history.append(event)
        return ticket
