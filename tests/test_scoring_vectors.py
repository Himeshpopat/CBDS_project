"""Scoring test vectors derived from published rules (no invented accuracy figures).

Ishihara: numerals follow the published 38-plate Ishihara answer key (normal reading vs.
red-green deficient reading). D-15: Farnsworth/Vingrys & King-Smith conventions for the
correct order and the Protan/Deutan/Tritan confusion axes. The app's Total Error Score is a
cap-index approximation (|step|-1 per adjacent pair), NOT the colorimetric TES of
Vingrys & King-Smith (1988); these tests pin the app's documented behaviour only.
"""
import os
import random
import sys
from pathlib import Path

import pytest

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-at-least-32-characters-long")
os.environ.setdefault("OTP_SENDER_EMAIL", "test-sender@example.com")
os.environ.setdefault("OTP_SENDER_PASSWORD", "test-only-app-password")
os.environ["FLASK_ENV"] = "development"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scoring as sc  # noqa: E402

# (normal reading, red-green deficient reading or None) from the published Ishihara key.
PUBLISHED_ISHIHARA_PAIRS = {
    "12": "12", "8": "3", "29": "70", "3": "5", "15": "17", "74": "21",
    "2": None, "6": None, "45": None, "5": None, "7": None, "16": None, "73": None,
}
PLATES = {p["id"]: p for p in sc.ISHIHARA_PLATES}


def _run(answers):
    scored = []
    n = p = d = 0
    for plate in sc.ISHIHARA_PLATES:
        r = sc._score_plate(plate, answers(plate))
        n += r["normal_point"]; p += r["protan_point"]; d += r["deutan_point"]
        scored.append({"type": plate["type"], "result": r["result"]})
    return sc.build_ishihara_diagnosis(n, p, d, len(sc.ISHIHARA_PLATES), scored), (n, p, d)


def test_ishihara_key_matches_published_numerals():
    normals = {p["normal_answer"] for p in sc.ISHIHARA_PLATES}
    assert normals == set(PUBLISHED_ISHIHARA_PAIRS) | {"26", "42"}
    for p in sc.ISHIHARA_PLATES:
        n, ded = p["normal_answer"], p["protan_answer"]
        if p["type"] == "transformation":
            assert PUBLISHED_ISHIHARA_PAIRS[n] == ded == p["deutan_answer"]
        if p["type"] == "vanishing":
            assert PUBLISHED_ISHIHARA_PAIRS[n] is None and ded == ""
    # published 38-plate key: plate 26 -> protan 6 / deutan 2; plate 42 -> protan 2 / deutan 4
    assert (PLATES[14]["normal_answer"], PLATES[14]["protan_answer"], PLATES[14]["deutan_answer"]) == ("26", "6", "2")
    assert (PLATES[15]["normal_answer"], PLATES[15]["protan_answer"], PLATES[15]["deutan_answer"]) == ("42", "2", "4")
    assert PLATES[1]["type"] == "control" and PLATES[1]["normal_answer"] == "12"


def test_ishihara_all_normal_answers_is_normal():
    diag, (n, p, d) = _run(lambda pl: pl["normal_answer"])
    assert diag == "Normal Color Vision" and n == len(PLATES) and p == d == 0


def test_ishihara_all_protan_key_is_protan_signal():
    diag, (n, p, d) = _run(lambda pl: pl["normal_answer"] if pl["type"] == "control" else pl["protan_answer"])
    assert "Protan" in diag and p > d


def test_ishihara_deutan_key_is_deutan_signal():
    diag, (n, p, d) = _run(lambda pl: pl["normal_answer"] if pl["type"] == "control" else pl["deutan_answer"])
    assert "Deutan" in diag and d > p


def test_ishihara_missed_control_is_inconclusive():
    diag, _ = _run(lambda pl: "99" if pl["type"] == "control" else pl["normal_answer"])
    assert "Inconclusive" in diag


def test_ishihara_random_answers_never_look_normal():
    rng = random.Random(1234)
    for _ in range(50):
        diag, (n, _, _) = _run(lambda pl: str(rng.randint(10, 99)) if pl["type"] != "control" else "12")
        assert diag != "Normal Color Vision" and n < len(PLATES) * 0.9


@pytest.mark.parametrize("ans,expected", [(" 12 ", "normal"), ("", "colorblind"), ("nothing", "colorblind")])
def test_ishihara_plate_input_normalisation(ans, expected):
    plate = PLATES[4] if expected == "colorblind" else PLATES[1]
    if expected == "colorblind":
        assert sc._score_plate(plate, ans)["result"] == "colorblind"
    else:
        assert sc._score_plate(plate, ans)["result"] == "normal"


# ---------------- Farnsworth D-15 ----------------
def test_d15_perfect_order():
    s = sc.score_d15(list(range(16)))
    assert s["total_error_score"] == 0 and s["crossings"] == 0
    assert sc.diagnose_d15(s) == "Normal Color Vision"


def test_d15_reversed_order_tes_26_and_inconclusive():
    s = sc.score_d15([0] + list(range(14, 0, -1)) + [15])
    assert s["total_error_score"] == 26
    assert "Inconclusive" in sc.diagnose_d15(s)


def test_d15_single_adjacent_swap_is_minor():
    order = list(range(16)); order[5], order[6] = order[6], order[5]
    s = sc.score_d15(order)
    assert s["total_error_score"] == 2 and s["crossings"] == 0
    assert "Near Normal" in sc.diagnose_d15(s)


def test_d15_confusion_axes_match_published_poles():
    assert sc.D15_CONFUSION_AXES["Protan"] == (frozenset({1, 2}), frozenset({12, 13}))
    assert sc.D15_CONFUSION_AXES["Deutan"] == (frozenset({4, 5}), frozenset({10, 11}))
    assert sc.D15_CONFUSION_AXES["Tritan"] == (frozenset({6, 7}), frozenset({14, 15}))


@pytest.mark.parametrize("a,b,axis", [(1, 13, "Protan"), (2, 12, "Protan"), (4, 11, "Deutan"), (5, 10, "Deutan"), (6, 15, "Tritan"), (7, 14, "Tritan")])
def test_d15_pole_to_pole_step_counts_on_expected_axis(a, b, axis):
    c = sc._count_crossings([a, b])
    assert c[axis] >= 1 and sum(c.values()) >= 1


def test_d15_deutan_like_arrangement_dominant_axis():
    order = [0, 1, 2, 3, 4, 11, 10, 9, 8, 7, 6, 5, 12, 13, 14, 15]
    s = sc.score_d15(order)
    assert s["confusion_axis"] == "Deutan" and s["crossings"] >= 1


def test_d15_random_orders_are_scored_and_mostly_not_normal():
    rng = random.Random(42)
    errors = []
    inconclusive = 0
    for _ in range(500):
        mid = list(range(1, 15)); rng.shuffle(mid)
        s = sc.score_d15([0] + mid + [15])
        assert s["total_error_score"] >= 0
        diag = sc.diagnose_d15(s)
        assert diag
        if "Inconclusive" in diag:
            inconclusive += 1
        errors.append(s["total_error_score"])
    assert sum(1 for e in errors if e == 0) <= 1  # chance of a perfect random order is 1/14!
    assert sum(errors) / len(errors) > 10
    assert inconclusive >= 495  # >= 99% of random shuffles must be gated Inconclusive via VKS selectivity
