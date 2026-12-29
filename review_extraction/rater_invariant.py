"""Rater-order-invariant agreement for studies rated by two interchangeable humans (different people per study) and the AI.

Why: in Covidence the two reviewers of a study are not the same people across studies, so "rater 1" / "rater 2"
are arbitrary labels. Cohen's kappa (rater-specific marginals) and "AI vs rater 1 / AI vs rater 2" comparisons depend
on that arbitrary order. This module only uses statistics that are invariant to it:

1. Human-human: exact agreement, Fleiss' kappa (= Scott's pi for 2 raters) and Krippendorff's alpha (nominal).
2. AI-human vs human-human, paired on the same studies: per study, AIH = mean(AI == H_a, AI == H_b) and
   HH = (H_a == H_b); difference AIH - HH with a percentile bootstrap CI over studies; non-inferiority when the lower
   CI bound is above -margin (default 0.05).
Item-level tests: two-sided paired sign-flip permutation test on per-study differences (exact when <= 16 non-zero
studies), Holm-adjusted over the items of each mode.
2b. "Matches at least one": AI == H_a or AI == H_b, compared with the symmetric human counterpart (each human matches
   the other human or the AI, averaged over the two humans) — comparing AI-any with plain R-R would favour the AI,
   which gets two chances. Also: AI agreement when the humans agree, and how often the AI sides with one of them
   when they disagree.
3. AI as a third rater: Krippendorff's alpha for (H_a, H_b) vs (H_a, H_b, AI); alpha of the AI-human pairs.

Values are item-level (a multi-response item is one set). Modes: "full" (Covidence skip-logic blanks filled by the
coding rules) and "conditional" (dependent items kept only when ALL raters of the triad answered yes to the gate, so
the paired comparison uses identical studies). Kappa/alpha of a domain or overall row = n-weighted mean of the
per-item coefficients (items whose coefficient is undefined, e.g. a single category, are left out).
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict

from .covidence_human import _gate_of, item_value
from .form_schema import EXTRACTION_ITEMS

MARGIN = 0.05


def fleiss_kappa(units: list[list[str]]) -> float | None:
    """Fleiss' kappa for units with the same number m >= 2 of ratings (None if undefined)."""
    units = [u for u in units if len(u) >= 2]
    if not units:
        return None
    m = len(units[0])
    if any(len(u) != m for u in units):
        raise ValueError("Fleiss' kappa needs the same number of ratings per unit")
    totals: Counter = Counter()
    p_bar = 0.0
    for u in units:
        c = Counter(u)
        totals.update(c)
        p_bar += (sum(v * v for v in c.values()) - m) / (m * (m - 1))
    p_bar /= len(units)
    n = sum(totals.values())
    pe = sum((v / n) ** 2 for v in totals.values())
    if abs(1 - pe) < 1e-12:
        return None
    return (p_bar - pe) / (1 - pe)


def krippendorff_alpha(units: list[list[str]]) -> float | None:
    """Krippendorff's alpha, nominal data; units may have different numbers of ratings (units with < 2 are ignored)."""
    coincid: dict[tuple[str, str], float] = defaultdict(float)
    for u in units:
        m = len(u)
        if m < 2:
            continue
        for i, a in enumerate(u):
            for j, b in enumerate(u):
                if i != j:
                    coincid[(a, b)] += 1 / (m - 1)
    n_c: Counter = Counter()
    for (a, _), v in coincid.items():
        n_c[a] += v
    n = sum(n_c.values())
    if n <= 1:
        return None
    observed = sum(v for (a, b), v in coincid.items() if a != b)
    expected = (n * n - sum(v * v for v in n_c.values())) / (n - 1)
    if expected == 0:
        return None
    return 1 - observed / expected


def _mask(rows: list[dict[str, str]], item_id: str) -> bool:
    """True when the item is evaluable for this set of raters in conditional mode (all answered yes to its gate)."""
    gate = _gate_of(item_id)
    return gate is None or all(r.get(gate) == "yes" for r in rows)


def triads(h_a: dict, h_b: dict, ai: dict, studies: list[str], conditional: bool) -> dict[str, list[tuple[str, str, str, str]]]:
    """item_id -> [(study, Ha, Hb, AI)] with all three values present."""
    out: dict[str, list[tuple[str, str, str, str]]] = defaultdict(list)
    for s in studies:
        rows = [h_a[s], h_b[s], ai[s]]
        for item in EXTRACTION_ITEMS:
            if conditional and not _mask(rows, item.id):
                continue
            a, b, c = (item_value(r, item.id) for r in rows)
            if a and b and c:  # prefixed so that pooled statistics never merge categories of different items
                out[item.id].append((s, f"{item.id}={a}", f"{item.id}={b}", f"{item.id}={c}"))
    return out


def _per_item(fn, units_by_item: dict[str, list[list[str]]]) -> float | None:
    """n-weighted mean over items of a per-item coefficient (pooling raw values across items is not meaningful)."""
    num = den = 0.0
    for units in units_by_item.values():
        v = fn(units)
        if v is not None:
            num += v * len(units)
            den += len(units)
    return num / den if den else None


def _stats(data: list[tuple[str, str, str, str]]) -> dict[str, object]:
    hh = [a == b for _, a, b, _ in data]
    aih = [((c == a) + (c == b)) / 2 for _, a, b, c in data]
    n = len(data)
    groups: dict[str, list[tuple]] = defaultdict(list)
    for t in data:
        groups[t[1].split("=", 1)[0]].append(t)
    hh_units = {k: [[a, b] for _, a, b, _ in v] for k, v in groups.items()}
    ai_any = [c in (a, b) for _, a, b, c in data]
    human_any = [((a in (b, c)) + (b in (a, c))) / 2 for _, a, b, c in data]
    agree = [c == a for _, a, b, c in data if a == b]
    split = [c in (a, b) for _, a, b, c in data if a != b]
    return {
        "n_answers": n,
        "ai_matches_any": sum(ai_any) / n,
        "human_matches_any": sum(human_any) / n,
        "any_difference": (sum(ai_any) - sum(human_any)) / n,
        "ai_agrees_when_humans_agree": sum(agree) / len(agree) if agree else None,
        "humans_disagree_share": len(split) / n,
        "ai_sides_with_one_when_humans_disagree": sum(split) / len(split) if split else None,
        "hh_agreement": sum(hh) / n,
        "aih_agreement": sum(aih) / n,
        "difference": (sum(aih) - sum(hh)) / n,
        "hh_fleiss_kappa": _per_item(fleiss_kappa, hh_units),
        "hh_alpha": _per_item(krippendorff_alpha, hh_units),
        "aih_alpha": _per_item(krippendorff_alpha, {k: [[a, c] for _, a, _, c in v] + [[b, c] for _, _, b, c in v] for k, v in groups.items()}),
        "alpha_3_raters": _per_item(krippendorff_alpha, {k: [[a, b, c] for _, a, b, c in v] for k, v in groups.items()}),
    }


def _boot(data_by_study: dict[str, list[tuple]], fn, reps: int, seed: str) -> tuple[float, float] | None:
    studies = sorted(data_by_study)
    if len(studies) < 2:
        return None
    rng = random.Random(seed)
    values = []
    for _ in range(reps):
        sample = [rng.choice(studies) for _ in studies]
        rows = [t for s in sample for t in data_by_study[s]]
        v = fn(rows)
        if v is not None:
            values.append(v)
    if len(values) < reps / 2:
        return None
    values.sort()
    return values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]


def sign_flip_p(data: list[tuple[str, str, str, str]], reps: int = 10000, seed: str = "") -> float:
    """Two-sided paired permutation test of mean(AIH - HH) = 0: per-study differences with random signs."""
    diffs: dict[str, float] = defaultdict(float)
    for s, a, b, c in data:
        diffs[s] += ((c == a) + (c == b)) / 2 - (a == b)
    d = [v for v in diffs.values() if v != 0]
    if not d:
        return 1.0
    observed = abs(sum(d))
    if len(d) <= 16:  # exact enumeration
        import itertools

        hits = sum(abs(sum(x * s for x, s in zip(d, signs))) >= observed - 1e-12 for signs in itertools.product((1, -1), repeat=len(d)))
        return hits / 2 ** len(d)
    rng = random.Random(seed)
    hits = sum(abs(sum(x if rng.random() < 0.5 else -x for x in d)) >= observed - 1e-12 for _ in range(reps))
    return (hits + 1) / (reps + 1)


def holm(pvalues: list[float]) -> list[float]:
    """Holm step-down adjusted p-values (same order as the input)."""
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def _by_study(data):
    d = defaultdict(list)
    for t in data:
        d[t[0]].append(t)
    return d


def _diff(rows):
    return None if not rows else _stats(rows)["difference"]


def _alpha_gain(rows):
    if not rows:
        return None
    s = _stats(rows)
    return None if s["alpha_3_raters"] is None or s["hh_alpha"] is None else s["alpha_3_raters"] - s["hh_alpha"]


def _r(x, k=4):
    return "" if x is None else round(x, k)


def _row(label: dict[str, object], data, reps: int, seed: str, margin: float, with_alpha_ci: bool) -> dict[str, object]:
    s = _stats(data)
    by = _by_study(data)
    ci = _boot(by, _diff, reps, seed)
    row = dict(label)
    row.update({k: _r(v) for k, v in s.items()})
    row["n_studies"] = len(by)
    row["difference_ci95_low"], row["difference_ci95_high"] = (_r(ci[0]), _r(ci[1])) if ci else ("", "")
    row[f"ai_non_inferior_margin_{margin:g}"] = bool(ci and ci[0] > -margin)
    any_ci = _boot(by, lambda rows: None if not rows else _stats(rows)["any_difference"], reps, seed + ":any")
    row["any_difference_ci95_low"], row["any_difference_ci95_high"] = (_r(any_ci[0]), _r(any_ci[1])) if any_ci else ("", "")
    if with_alpha_ci:
        g = _boot(by, _alpha_gain, reps, seed + ":alpha")
        row["alpha_gain_with_ai"] = _r(_alpha_gain(data))
        row["alpha_gain_ci95_low"], row["alpha_gain_ci95_high"] = (_r(g[0]), _r(g[1])) if g else ("", "")
    return row


def analyse(h_a: dict, h_b: dict, ai: dict, *, reps: int = 1000, seed: int = 20260101, margin: float = MARGIN) -> dict[str, list[dict[str, object]]]:
    studies = sorted(set(h_a) & set(h_b) & set(ai))
    theme = {i.id: i.theme for i in EXTRACTION_ITEMS}
    out: dict[str, list[dict[str, object]]] = {"overall": [], "domains": [], "items": []}
    for mode in ("full", "conditional"):
        data = triads(h_a, h_b, ai, studies, mode == "conditional")
        everything = [t for item in data for t in data[item]]
        out["overall"].append(_row({"mode": mode, "items": len(data)}, everything, reps, f"{seed}:{mode}", margin, True))
        by_dom: dict[str, list] = defaultdict(list)
        for item, rows in data.items():
            by_dom[theme[item]] += rows
            if rows:
                row = _row({"mode": mode, "item_id": item, "domain": theme[item]}, rows, reps, f"{seed}:{mode}:{item}", margin, False)
                row["p_sign_flip"] = sign_flip_p(rows, seed=f"{seed}:{mode}:{item}:p")
                out["items"].append(row)
        mode_items = [r for r in out["items"] if r["mode"] == mode]
        for r, adj in zip(mode_items, holm([r["p_sign_flip"] for r in mode_items])):
            r["p_holm"] = round(adj, 4)
            r["p_sign_flip"] = round(r["p_sign_flip"], 4)
        for dom, rows in by_dom.items():
            out["domains"].append(_row({"mode": mode, "domain": dom}, rows, reps, f"{seed}:{mode}:{dom}", margin, True))
    return out
