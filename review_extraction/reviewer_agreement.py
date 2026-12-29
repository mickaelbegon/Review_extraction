"""Per-reviewer agreement with Claude (the AI) and with the human co-reviewer, from a Covidence extraction export.

For every reviewer (Covidence "Reviewer Name") and every study they extracted that Claude also extracted, the 53
form items are compared at item level (multi-response items = sorted set of options), in two modes:

* full: Covidence skip-logic blanks are filled with the coding rules (see covidence_human.harmonize);
* conditional: items that depend on a gate (segment used / joint reported) are compared only when both raters
  answered "yes" to the gate (the gate itself is always compared).

Statistics per reviewer: exact item agreement with a Wilson 95% CI (treats item answers as independent, hence too
narrow) and a study-level cluster-bootstrap 95% CI; a pooled Cohen kappa over all (item, study) pairs, where each
answer is prefixed with its item id so that categories of different items are never merged (this pooled kappa still
mixes items with very different prevalences: read it as a summary, not as an item-level kappa); the median per-item
kappa over items with n >= 5 for that reviewer (few reviewers reach it; skewed items give low or undefined kappa
despite high agreement: kappa paradox).

For double-rated studies, the reviewer's agreement with the co-reviewer and with Claude is computed on the same
studies (studies with a Claude extraction), so that the human-vs-AI gap is measured on identical articles.

Outputs contain reviewer names: write them only into a git-ignored folder (default agreement_covidence/per_reviewer).

CLI: review-reviewer-agreement --export review_xxx.xlsx --claude outputs_consensus [--claude ...] [--out dir]
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from .agreement import cohen_kappa, wilson_ci
from .covidence_human import _num, _write_csv, conditional, item_value, load_claude, read_export
from .form_schema import EXTRACTION_ITEMS

MIN_STUDIES = 5
MIN_ITEM_N = 5
MODES = ("full", "conditional")
THEME = {item.id: item.theme for item in EXTRACTION_ITEMS}


def compare(row_a: dict[str, str], row_b: dict[str, str], cond: bool) -> list[tuple[str, str, str]]:
    """(item_id, value_a, value_b) for every item answered by both raters on one study."""
    ta, tb = {"x": row_a}, {"x": row_b}
    if cond:
        ta, tb = conditional(ta, tb)
    out = []
    for item in EXTRACTION_ITEMS:
        a, b = item_value(ta["x"], item.id), item_value(tb["x"], item.id)
        if a != "" and b != "":
            out.append((item.id, a, b))
    return out


def _stats(per_study: dict[str, list[tuple[str, str, str]]], reps: int, seed: int) -> dict[str, object]:
    """Agreement statistics over {study: [(item, a, b)]}."""
    triples = [t for v in per_study.values() for t in v]
    n = len(triples)
    if not n:
        return {"n_studies": 0, "n_items": 0}
    match = sum(a == b for _, a, b in triples)
    lo, hi = wilson_ci(match, n)
    kappa = cohen_kappa([f"{i}={a}" for i, a, _ in triples], [f"{i}={b}" for i, _, b in triples])
    by_item: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for i, a, b in triples:
        by_item[i].append((a, b))
    item_kappas = sorted(
        k for k in (cohen_kappa([a for a, _ in v], [b for _, b in v]) for v in by_item.values() if len(v) >= MIN_ITEM_N) if k is not None
    )
    studies = [v for v in per_study.values() if v]
    rng = random.Random(seed)
    boots = []
    for _ in range(reps if len(studies) > 1 else 0):
        sample = [studies[rng.randrange(len(studies))] for _ in studies]
        tot = sum(len(s) for s in sample)
        boots.append(sum(a == b for s in sample for _, a, b in s) / tot)
    boots.sort()
    return {
        "n_studies": len(studies),
        "n_items": n,
        "agreement": round(match / n, 4),
        "wilson_low": round(lo, 4),
        "wilson_high": round(hi, 4),
        "cluster_boot_low": round(boots[int(0.025 * len(boots))], 4) if boots else "",
        "cluster_boot_high": round(boots[min(len(boots) - 1, int(0.975 * len(boots)))], 4) if boots else "",
        "pooled_kappa": "" if kappa is None else round(kappa, 4),
        "items_kappa_n_ge_5": len(item_kappas),
        "median_item_kappa": round(item_kappas[len(item_kappas) // 2], 4) if item_kappas else "",
    }


def analyse(records: list[dict], claude: dict[str, dict[str, str]], reps: int = 1000, seed: int = 20260101) -> dict[str, list[dict[str, object]]]:
    """Tables reviewer_vs_ai, reviewer_vs_ai_by_domain and reviewer_disagreements from export records."""
    by_article: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        by_article[rec["article_id"]].append(rec)
    reviewers = sorted({r["reviewer"] for r in records})
    main_rows, domain_rows, disagreement_rows = [], [], []
    for rev in reviewers:
        mine = [r for r in records if r["reviewer"] == rev]
        rated = {r["article_id"] for r in mine}
        with_ai = [r for r in mine if r["article_id"] in claude]
        row: dict[str, object] = {
            "reviewer": rev,
            "studies_rated": len(rated),
            "studies_with_ai": len({r["article_id"] for r in with_ai}),
            "flag_lt_5_studies": len({r["article_id"] for r in with_ai}) < MIN_STUDIES,
        }
        for mode in MODES:
            cond = mode == "conditional"
            vs_ai = {r["article_id"]: compare(r["row"], claude[r["article_id"]], cond) for r in with_ai}
            for k, v in _stats(vs_ai, reps, seed).items():
                row[f"{mode}:ai:{k}"] = v
            # same studies, double-rated with AI available: co-reviewer vs AI
            vs_co, vs_ai_same, co_names = {}, {}, set()
            for r in with_ai:
                others = [o for o in by_article[r["article_id"]] if o is not r and o["reviewer"] != rev]
                if not others:
                    continue
                other = others[0]
                co_names.add(other["reviewer"])
                vs_co[r["article_id"]] = compare(r["row"], other["row"], cond)
                vs_ai_same[r["article_id"]] = vs_ai[r["article_id"]]
            sc, sa = _stats(vs_co, reps, seed), _stats(vs_ai_same, reps, seed)
            row[f"{mode}:double:n_studies"] = sc["n_studies"]
            for tag, s in (("co", sc), ("ai_same", sa)):
                for k in ("n_items", "agreement", "wilson_low", "wilson_high", "pooled_kappa"):
                    row[f"{mode}:double:{tag}:{k}"] = s.get(k, "")
            row[f"{mode}:double:ai_minus_co"] = round(sa["agreement"] - sc["agreement"], 4) if sc["n_studies"] else ""
            if cond:
                row["co_reviewers"] = len(co_names)
                by_dom: dict[str, list[bool]] = defaultdict(list)
                by_item: dict[str, list[bool]] = defaultdict(list)
                for triples in vs_ai.values():
                    for i, a, b in triples:
                        by_dom[THEME[i]].append(a == b)
                        by_item[i].append(a == b)
                for dom in sorted(by_dom):
                    v = by_dom[dom]
                    lo, hi = wilson_ci(sum(v), len(v))
                    domain_rows.append({"reviewer": rev, "domain": dom, "n": len(v), "agreement": round(sum(v) / len(v), 4), "wilson_low": round(lo, 4), "wilson_high": round(hi, 4)})
                worst = sorted(((sum(v) / len(v), -len(v), i) for i, v in by_item.items() if sum(v) < len(v)))[:5]
                for rank, (agr, neg_n, i) in enumerate(worst, 1):
                    disagreement_rows.append({"reviewer": rev, "rank": rank, "item_id": i, "domain": THEME[i], "n": -neg_n, "disagreements": round(-neg_n * (1 - agr)), "agreement": round(agr, 4)})
        main_rows.append(row)
    main_rows.sort(key=lambda r: (-r["studies_with_ai"], r["reviewer"]))
    return {"reviewer_vs_ai": main_rows, "reviewer_vs_ai_by_domain": domain_rows, "reviewer_disagreements": disagreement_rows}


NOTES = [
    "Item-level exact agreement between each reviewer and Claude (AI); multi-response items compared as the sorted set of options.",
    "full: Covidence skip-logic blanks filled with the coding rules; conditional: gated items compared only when both raters said yes to the gate.",
    "Wilson CI treats item answers as independent (too narrow: answers are clustered within studies); cluster_boot = study-level bootstrap 95% CI.",
    "pooled_kappa: Cohen kappa over all (item, study) pairs with answers prefixed by item id; it mixes items of different prevalence and category sets.",
    "median_item_kappa: over items with n >= 5 for that reviewer; skewed items can give low/undefined kappa despite high agreement (kappa paradox).",
    "flag_lt_5_studies: fewer than 5 studies with an AI extraction -> estimates unstable, do not interpret alone.",
    "double:*: double-rated studies with an AI extraction; co = agreement with the human co-reviewer, ai_same = with the AI on the same studies; ai_minus_co > 0 means the reviewer agrees more with the AI than with the co-reviewer.",
    "by_domain and disagreements tables use the conditional mode.",
]


def run(export: Path, claude_dirs: list[Path], out: Path, reps: int = 1000, seed: int = 20260101) -> dict[str, list[dict[str, object]]]:
    from openpyxl import Workbook

    out.mkdir(parents=True, exist_ok=True)
    records = read_export(export)
    claude = load_claude(claude_dirs)
    tables = analyse(records, claude, reps=reps, seed=seed)
    for name, rows in tables.items():
        if rows:
            _write_csv(out / f"{name}.csv", rows)
    wb = Workbook()
    ws = wb.active
    ws.title = "Notes"
    for line in NOTES:
        ws.append([line])
    for name, rows in tables.items():
        ws = wb.create_sheet(name.replace("reviewer_", "")[:31])
        if rows:
            ws.append(list(rows[0].keys()))
            for r in rows:
                ws.append([_num(v) if not isinstance(v, bool) else v for v in r.values()])
    wb.save(out / "per_reviewer.xlsx")
    counts = {str(d): sum(1 for _ in d.glob("*.json")) for d in claude_dirs}
    (out / "meta.json").write_text(
        json.dumps({"export": export.name, "ratings": len(records), "claude_articles": len(claude), "claude_json_per_dir": counts, "notes": NOTES}, indent=2),
        encoding="utf-8",
    )
    return tables


def main() -> None:
    parser = argparse.ArgumentParser(description="Per-reviewer agreement with Claude and with the human co-reviewer (Covidence export).")
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--claude", type=Path, action="append", required=True, help="Folder(s) of Claude JSON results (first wins).")
    parser.add_argument("--out", type=Path, default=Path("agreement_covidence/per_reviewer"))
    parser.add_argument("--reps", type=int, default=1000)
    args = parser.parse_args()
    tables = run(args.export, args.claude, args.out, reps=args.reps)
    for r in tables["reviewer_vs_ai"]:
        print(
            r["reviewer"], r["studies_with_ai"],
            r["conditional:ai:agreement"] if "conditional:ai:agreement" in r else "",
            r.get("conditional:ai:pooled_kappa", ""),
            r["conditional:double:n_studies"], r["conditional:double:co:agreement"], r["conditional:double:ai_same:agreement"],
            sep="\t",
        )
    print(f"written to {args.out}")


if __name__ == "__main__":
    main()
