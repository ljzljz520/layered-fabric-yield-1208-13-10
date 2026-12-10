import random
import unittest

from fabric_nesting.geometry import (
    axis_aligned_rect_bounds,
    contour_contains,
    point_in_or_on,
)
from fabric_nesting.samples import crafted_sample
from fabric_nesting.verify import _random_layer, _random_piece
from tests.rigorous import rigorous_contains


class TestPredicateBasics(unittest.TestCase):
    def test_rect_fast_path(self):
        layer = [(0, 0), (100, 0), (100, 100), (0, 100)]
        self.assertEqual(axis_aligned_rect_bounds(layer), (0, 0, 100, 100))
        inside = [(10, 10), (90, 10), (90, 90), (10, 90)]
        self.assertTrue(contour_contains(layer, inside))
        # touching the outer boundary is allowed (closed containment)
        touching = [(0, 0), (50, 0), (50, 50), (0, 50)]
        self.assertTrue(contour_contains(layer, touching))
        outside = [(90, 90), (110, 90), (110, 110), (90, 110)]
        self.assertFalse(contour_contains(layer, outside))

    def test_point_in_or_on_boundary_and_ray(self):
        poly = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertTrue(point_in_or_on(5, 0, poly))   # on edge
        self.assertTrue(point_in_or_on(10, 5, poly))   # on edge
        self.assertTrue(point_in_or_on(5, 5, poly))
        self.assertFalse(point_in_or_on(11, 5, poly))
        self.assertFalse(point_in_or_on(5, 11, poly))

    def test_notch_witness_pairs(self):
        layers, pieces, manual = crafted_sample()
        by_id = {p.piece_id: p.polygon for p in pieces}
        lid_to_poly = {l.layer_id: l.polygon for l in layers}

        # Boundary-touch witnesses must be accepted.
        self.assertTrue(
            contour_contains(lid_to_poly["LY-NOTCH-C"], by_id["P22"])
        )
        self.assertTrue(
            contour_contains(lid_to_poly["LY-NOTCH-C"], by_id["P30"])
        )
        self.assertTrue(
            contour_contains(lid_to_poly["LY-SHORTEDGE-B"], by_id["P23"])
        )
        self.assertTrue(
            contour_contains(lid_to_poly["LY-SHORTEDGE-B"], by_id["P31"])
        )
        self.assertTrue(
            contour_contains(lid_to_poly["LY-NOTCH2-F"], by_id["P24"])
        )
        # Crossing / inside-defect witnesses must be rejected.
        self.assertFalse(
            contour_contains(lid_to_poly["LY-NOTCH-C"], by_id["P18"])
        )
        self.assertFalse(
            contour_contains(lid_to_poly["LY-NOTCH-C"], by_id["P14"])
        )
        self.assertFalse(
            contour_contains(lid_to_poly["LY-SHORTEDGE-B"], by_id["P17"])
        )
        self.assertFalse(
            contour_contains(lid_to_poly["LY-NOTCH2-F"], by_id["P19"])
        )


class TestRigorousOracleOnSample(unittest.TestCase):
    def test_fast_predicate_matches_rigorous_and_manual_ledger(self):
        layers, pieces, manual = crafted_sample()
        for layer in layers:
            got_ids = []
            for piece in pieces:
                fast = contour_contains(layer.polygon, piece.polygon)
                rigorous = rigorous_contains(layer.polygon, piece.polygon)
                self.assertEqual(
                    fast, rigorous,
                    msg=f"{layer.layer_id} vs {piece.piece_id}: "
                        f"fast={fast} rigorous={rigorous}",
                )
                if rigorous:
                    got_ids.append(piece.piece_id)
            self.assertEqual(
                sorted(got_ids), sorted(manual[layer.layer_id]),
                msg=f"rigorous oracle disagrees with manual ledger for "
                    f"{layer.layer_id}",
            )


class TestRigorousOracleFuzz(unittest.TestCase):
    def test_fast_predicate_matches_rigorous_on_random_batches(self):
        rng = random.Random(0xA17E_001)
        checked = 0
        for b in range(24):
            layers = [_random_layer(rng, i) for i in range(rng.randint(1, 4))]
            pieces = [_random_piece(rng, i) for i in range(rng.randint(1, 12))]
            for layer in layers:
                for piece in pieces:
                    fast = contour_contains(layer.polygon, piece.polygon)
                    rigorous = rigorous_contains(layer.polygon, piece.polygon)
                    self.assertEqual(
                        fast, rigorous,
                        msg=f"batch {b} {layer.layer_id} vs {piece.piece_id} "
                            f"fast={fast} rigorous={rigorous}\n"
                            f"layer={layer.polygon}\npiece={piece.polygon}",
                    )
                    checked += 1
        self.assertGreater(checked, 200)


if __name__ == "__main__":
    unittest.main()
