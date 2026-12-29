import math

from review_extraction.rater_invariant import analyse, fleiss_kappa, krippendorff_alpha
from review_extraction.variables import build_variables

UNITS = [["a", "a"], ["a", "b"], ["b", "b"], ["b", "b"]]


def test_fleiss_equals_scott_pi_for_two_raters():
    assert math.isclose(fleiss_kappa(UNITS), (0.75 - 34 / 64) / (1 - 34 / 64))


def test_krippendorff_alpha_nominal():
    assert math.isclose(krippendorff_alpha(UNITS), 1 - 7 * 2 / 30)
    assert krippendorff_alpha([["a", "a"], ["b", "b"]]) == 1.0
    assert krippendorff_alpha([["a", "a"], ["a", "a"]]) is None


def _row(**values):
    row = {v.name: "0" if v.binary else "no" for v in build_variables()}
    row.update(values)
    return row


def test_analysis_is_invariant_to_rater_order():
    h1 = {f"s{i}": _row(thorax_used="yes" if i % 2 else "no") for i in range(8)}
    h2 = {f"s{i}": _row(thorax_used="yes" if i % 3 else "no") for i in range(8)}
    ai = {f"s{i}": _row(thorax_used="yes") for i in range(8)}
    a = analyse(h1, h2, ai, reps=50)
    b = analyse(h2, h1, ai, reps=50)
    assert a["overall"] == b["overall"]
    full = a["overall"][0]
    assert full["n_studies"] == 8 and 0 <= full["aih_agreement"] <= 1


def test_holm_and_sign_flip():
    from review_extraction.rater_invariant import holm, sign_flip_p

    assert holm([0.01, 0.04, 0.03]) == [0.03, 0.06, 0.06]
    same = [(f"s{i}", "x", "x", "x") for i in range(5)]
    assert sign_flip_p(same) == 1.0
    worse = [(f"s{i}", "x", "x", "y") for i in range(6)]  # AI disagrees with two agreeing humans in 6 studies
    assert math.isclose(sign_flip_p(worse), 2 / 64)


def test_matches_any():
    from review_extraction.rater_invariant import _stats

    s = _stats([("s1", "x", "x", "x"), ("s2", "x", "y", "x"), ("s3", "x", "y", "z")])
    assert math.isclose(s["ai_matches_any"], 2 / 3)
    assert math.isclose(s["human_matches_any"], (1 + 0.5 + 0) / 3)
    assert s["ai_agrees_when_humans_agree"] == 1.0
    assert s["ai_sides_with_one_when_humans_disagree"] == 0.5
