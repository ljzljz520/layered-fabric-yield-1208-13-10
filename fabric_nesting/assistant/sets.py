"""Strict complete-garment set accounting.

A garment set is only complete when EVERY BOM line is available in the
required quantity.  In particular an excess of isolated left panels (or any
single side / component) can never be booked as a set by itself:

    sets = min over BOM lines of floor(available[kind] / per_set)

The assistant reports both the strict number and the naive piece/left count so
the master can see exactly why a pile of lone left pieces adds zero sets.
"""

from __future__ import annotations

from dataclasses import dataclass

from .domain import Style


def count_complete_sets(style: Style, available: dict[str, int]) -> int:
    """Number of fully matched garment sets from component counts."""
    if not style.bom:
        return 0
    return min(
        int(available.get(line.kind_id, 0)) // line.per_set
        for line in style.bom
    )


@dataclass(frozen=True)
class SetPreview:
    style_id: str
    before_sets: int
    after_sets: int
    gained_sets: int
    available_before: dict[str, int]
    added_cut: dict[str, int]
    available_after: dict[str, int]
    shortage_qty: dict[str, int]
    covered: bool
    lone_left_stray: int
    naive_left_guess: int

    def to_dict(self) -> dict:
        return {
            "style_id": self.style_id,
            "before_sets": self.before_sets,
            "after_sets": self.after_sets,
            "gained_sets": self.gained_sets,
            "available_before": dict(self.available_before),
            "added_cut": dict(self.added_cut),
            "available_after": dict(self.available_after),
            "shortage_qty": dict(self.shortage_qty),
            "shortage_covered": self.covered,
            "lone_left_stray": self.lone_left_stray,
            "naive_left_guess": self.naive_left_guess,
            "rule": "每套必须 BOM 全部件配齐；孤立左片不充套",
        }


def preview_sets(
    style: Style,
    stray: dict[str, int],
    added_cut: dict[str, int],
    shortage: dict[str, int] | None = None,
) -> SetPreview:
    """Compute the honest set gain of a candidate re-lay plan."""
    before = {line.kind_id: int(stray.get(line.kind_id, 0))
              for line in style.bom}
    after = {k: before.get(k, 0) + int(added_cut.get(k, 0))
             for k in before}
    before_sets = count_complete_sets(style, before)
    after_sets = count_complete_sets(style, after)

    shortage_qty = dict(shortage or {})
    covered = all(
        int(added_cut.get(k, 0)) >= qty
        for k, qty in shortage_qty.items()
    ) if shortage_qty else True

    lone_left = sum(
        q for kid, q in stray.items()
        if style.kinds[kid].side == "L"
    )
    cut_left = sum(
        q for kid, q in added_cut.items()
        if style.kinds[kid].side == "L"
    )
    # Deliberately wrong bookkeeping a careless counter might produce:
    # count every left panel (stray + newly cut) as one finished set.
    naive_left_guess = lone_left + cut_left

    return SetPreview(
        style_id=style.style_id,
        before_sets=before_sets,
        after_sets=after_sets,
        gained_sets=max(0, after_sets - before_sets),
        available_before=before,
        added_cut=dict(added_cut),
        available_after=after,
        shortage_qty=shortage_qty,
        covered=covered,
        lone_left_stray=lone_left,
        naive_left_guess=naive_left_guess,
    )
