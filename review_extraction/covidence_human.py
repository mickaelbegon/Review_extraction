"""Convert a Covidence data-extraction export (one row per reviewer) into wide tables and compute agreement.

The export ("Extracted data" sheet) has one row per (study, reviewer) and the form's columns in form order:
4 measurement columns, 4 segment blocks (thorax, clavicle, scapula, humerus; the humerus block has the extra
"SCS option" column) and 6 joint blocks. Labels are mapped to the review's codes (form_schema).

Covidence skip logic leaves the dependent fields blank when a segment is not used / a joint is not reported. The
"full" analysis fills those blanks with the coding rules applied by Claude (no_method_or_reference, not_assessed,
not_applicable); the "conditional" analysis compares dependent items only on articles where BOTH raters answered
"yes" to the gating question (the gating question itself is always compared).

CLI: review-human-agreement --export review_xxx.xlsx --claude outputs_consensus [--claude other_dir ...] --out dir
"""

from __future__ import annotations

import argparse
import csv
import json
import unicodedata
from collections import defaultdict
from pathlib import Path

from .agreement import cohen_kappa, compare_tables, wilson_ci, write_report
from .form_schema import EXTRACTION_ITEMS
from .variables import build_variables, load_results, result_to_row

SEGMENTS = ["thorax", "clavicle", "scapula", "humerus"]
JOINTS = ["thorax_global", "clavicle_thorax", "scapula_clavicle", "scapula_thorax", "humerus_scapula", "humerus_thorax"]

ASSESSMENT = [
    ("isb recommendations explicitly stated, and method described and aligned", "isb_explicit_method_aligned"),
    ("isb recommendations explicitly stated, but no method described", "isb_explicit_no_method"),
    ("isb recommendations explicitly stated, but the method described is inconsistent", "isb_explicit_method_inconsistent"),
    ("isb recommendations not explicitly stated, but method described and aligned", "isb_not_explicit_method_aligned"),
    ("recommendations not followed / not explicitly stated, and alternative method described", "isb_not_followed_alternative_described"),
    ("recommendations not followed / not explicitly stated, and alternative method cited", "isb_not_followed_alternative_cited"),
    ("no method described nor cited", "no_method_or_reference"),
    ("i don", "i_dont_know"),
    ("not assessed", "not_assessed"),
]
CONSTRUCTION = [
    ("body/segment-oriented", "body_or_segment_oriented"),
    ("articular surface-oriented", "articular_surface_oriented"),
    ("anatomical landmarks", "anatomical_landmarks"),
    ("geometrical features", "geometrical_features"),
    ("other", "other"),
]
ORIENTATION = [("z-up", "z_up_convention"), ("other", "other")]
ISB_OPTION = [("option 1", "isb_option_1"), ("option 2", "isb_option_2"), ("other", "other")]
ROTATION = [("another euler sequence", "other_euler_sequence"), ("helical", "helical_angle"), ("other", "other")]
TRANSLATION = [("joint coordinate system", "joint_coordinate_system"), ("distal", "distal_coordinate_system"), ("other", "other")]
METHODS = {
    "skin": [("3d optical", "skin_markers_3d_optical"), ("2d video", "skin_markers_2d_video"), ("magnetic", "skin_magnetic_tracking"), ("inertial", "skin_imu"), ("other", "other")],
    "pins": [("3d optical", "bone_pins_3d_optical"), ("2d video", "bone_pins_2d_video"), ("magnetic", "bone_pins_magnetic_tracking"), ("inertial", "bone_pins_imu"), ("other", "other")],
    "sensorless": [("multiple cameras", "sensorless_multiple_cameras"), ("single camera", "sensorless_single_camera"), ("other", "other")],
    "imaging": [
        ("single-plane fluoroscopy", "single_plane_fluoroscopy_ct_mri"),
        ("biplane fluoroscopy", "biplane_fluoroscopy_ct_mri"),
        ("dynamic ct", "dynamic_ct_4dct"),
        ("dynamic mri", "dynamic_mri"),
        ("ultrasound", "ultrasound_ct_mri"),
        ("other", "other"),
    ],
}


def _norm(text: object) -> str:
    s = unicodedata.normalize("NFKC", str(text)).replace("\ufffd", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    return " ".join(s.lower().split())


def _code(text: object, table: list[tuple[str, str]]) -> str:
    n = _norm(text)
    for key, code in table:
        if key in n:
            return code
    raise ValueError(f"Unmapped Covidence answer: {text!r}")


def _multi(text: object, table: list[tuple[str, str]]) -> list[str]:
    if text is None or str(text).strip() == "":
        return []
    return sorted({_code(part, table) for part in str(text).replace("\n", ";").split(";") if part.strip()})


def _single(text: object, table: list[tuple[str, str]]) -> str:
    return "" if text is None or str(text).strip() == "" else _code(text, table)


def _yes_no(text: object) -> str:
    return "" if text is None or str(text).strip() == "" else _norm(text)


def parse_row(cells: list[object]) -> dict[str, object]:
    """Map one export row (columns from 'Sensors on the skin' onwards) to item answers (lists for multi-response)."""
    it = iter(cells)
    answers: dict[str, object] = {}
    methods: list[str] = []
    for kind in ("skin", "pins", "sensorless", "imaging"):
        methods += _multi(next(it), METHODS[kind])
    answers["measurement_methods"] = sorted(set(methods)) or ["not_reported"]
    for seg in SEGMENTS:
        answers[f"{seg}_used"] = _yes_no(next(it))
        answers[f"{seg}_axes_orientation"] = _single(next(it), ASSESSMENT)
        orientation_details = _multi(next(it), ORIENTATION)
        if seg == "thorax":
            answers["thorax_axes_orientation_details"] = orientation_details[0] if orientation_details else ""
        answers[f"{seg}_axes_construction"] = _single(next(it), ASSESSMENT)
        if seg == "humerus":
            answers["humerus_axes_construction_isb_option"] = _single(next(it), ISB_OPTION)
        answers[f"{seg}_axes_construction_details"] = _multi(next(it), CONSTRUCTION)
        answers[f"{seg}_scs_origin"] = _single(next(it), ASSESSMENT)
    for joint in JOINTS:
        answers[f"{joint}_reported"] = _yes_no(next(it))
        answers[f"{joint}_rotations"] = _single(next(it), ASSESSMENT)
        answers[f"{joint}_rotation_details"] = _multi(next(it), ROTATION)
        answers[f"{joint}_translations"] = _single(next(it), ASSESSMENT)
        answers[f"{joint}_translation_details"] = _multi(next(it), TRANSLATION)
    return answers


def harmonize(answers: dict[str, object]) -> dict[str, object]:
    """Fill the blanks left by Covidence skip logic with the review's coding rules (same as Claude's)."""
    out = dict(answers)
    for seg in SEGMENTS:
        gated_off = out[f"{seg}_used"] == "no"
        for item in ("axes_orientation", "axes_construction", "scs_origin"):
            if gated_off and not out[f"{seg}_{item}"]:
                out[f"{seg}_{item}"] = "no_method_or_reference"
        if not out[f"{seg}_axes_construction_details"]:
            out[f"{seg}_axes_construction_details"] = ["not_applicable"]
    if not out["thorax_axes_orientation_details"]:
        out["thorax_axes_orientation_details"] = "not_applicable"
    if not out["humerus_axes_construction_isb_option"]:
        out["humerus_axes_construction_isb_option"] = "not_applicable"
    for joint in JOINTS:
        gated_off = out[f"{joint}_reported"] == "no"
        for item in ("rotations", "translations"):
            if gated_off and not out[f"{joint}_{item}"]:
                out[f"{joint}_{item}"] = "not_assessed"
        for item in ("rotation_details", "translation_details"):
            if not out[f"{joint}_{item}"]:
                out[f"{joint}_{item}"] = ["not_applicable"]
    return out


def answers_to_row(article_id: str, answers: dict[str, object]) -> dict[str, str]:
    row = {"article_id": article_id}
    for var in build_variables():
        value = answers.get(var.item_id, "")
        if var.binary:
            row[var.name] = "" if value in ("", []) else ("1" if var.option in value else "0")
        else:
            row[var.name] = value if isinstance(value, str) else "|".join(value)
    return row


def read_export(path: Path) -> list[dict[str, object]]:
    """[{article_id, reviewer, order, row}] in file order; order = 1 for the first reviewer of a study, 2 for the second."""
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook["Extracted data"] if "Extracted data" in workbook.sheetnames else workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    header = [str(c or "").strip() for c in rows[0]]
    start = header.index("Sensors on the skin")
    seen: dict[str, int] = defaultdict(int)
    records = []
    for cells in rows[1:]:
        if not cells or cells[0] is None:
            continue
        article_id = f"cov{int(str(cells[0]).lstrip('#'))}"
        seen[article_id] += 1
        answers = harmonize(parse_row(list(cells[start:])))
        records.append(
            {
                "article_id": article_id,
                "study": cells[1],
                "reviewer": str(cells[header.index("Reviewer Name")] or "").strip(),
                "order": seen[article_id],
                "row": answers_to_row(article_id, answers),
            }
        )
    return records


GATES = {f"{seg}_": f"{seg}_used" for seg in SEGMENTS} | {f"{j}_": f"{j}_reported" for j in JOINTS}


def _gate_of(item_id: str) -> str | None:
    best = None
    for prefix, gate in GATES.items():
        if item_id.startswith(prefix) and item_id != gate and (best is None or len(prefix) > len(best[0])):
            best = (prefix, gate)
    # "humerus_thorax_*" must gate on humerus_thorax_reported, not humerus_used
    return best[1] if best else None


def conditional(table_a: dict[str, dict[str, str]], table_b: dict[str, dict[str, str]]) -> tuple[dict, dict]:
    """Blank dependent variables unless both raters answered yes to the gating question."""
    out_a, out_b = {}, {}
    for aid in set(table_a) & set(table_b):
        ra, rb = dict(table_a[aid]), dict(table_b[aid])
        for var in build_variables():
            gate = _gate_of(var.item_id)
            if gate and not (ra.get(gate) == "yes" and rb.get(gate) == "yes"):
                ra[var.name] = rb[var.name] = ""
        out_a[aid], out_b[aid] = ra, rb
    return out_a, out_b


def load_claude(dirs: list[Path]) -> dict[str, dict[str, str]]:
    table: dict[str, dict[str, str]] = {}
    for d in dirs:
        for result in load_results(d):
            table.setdefault(result.article_id, result_to_row(result))
    return table


def pooled_pairs(claude: dict, records: list[dict], cond: bool) -> list[tuple[str, str, str, str]]:
    """(variable, claude, human, reviewer) for every (article, reviewer) with a Claude extraction."""
    pairs = []
    for rec in records:
        aid = rec["article_id"]
        if aid not in claude:
            continue
        ta, tb = {aid: claude[aid]}, {aid: rec["row"]}
        if cond:
            ta, tb = conditional(ta, tb)
        for item in EXTRACTION_ITEMS:
            a, b = item_value(ta[aid], item.id), item_value(tb[aid], item.id)
            if a != "" and b != "":
                pairs.append((item.id, a, b, rec["reviewer"]))
    return pairs


def item_value(row: dict[str, str], item_id: str) -> str:
    """Item-level value: categorical answer, or the sorted set of selected options of a multi-response item."""
    if item_id in row:
        return row[item_id]
    chosen = [v.option for v in build_variables() if v.item_id == item_id and row.get(v.name) == "1"]
    blank = all(row.get(v.name, "") == "" for v in build_variables() if v.item_id == item_id)
    return "" if blank else "|".join(sorted(chosen))


def item_agreement(table_a: dict, table_b: dict, articles: set[str] | None) -> list[dict[str, object]]:
    ids = sorted(set(table_a) & set(table_b) & (articles if articles is not None else set(table_a)))
    rows = []
    for item in EXTRACTION_ITEMS:
        pairs = [(item_value(table_a[i], item.id), item_value(table_b[i], item.id)) for i in ids]
        pairs = [p for p in pairs if p[0] and p[1]]
        n = len(pairs)
        match = sum(a == b for a, b in pairs)
        kappa = cohen_kappa([p[0] for p in pairs], [p[1] for p in pairs]) if n else None
        lo, hi = wilson_ci(match, n) if n else (None, None)
        rows.append(
            {
                "item_id": item.id,
                "domain": item.theme,
                "n_articles": n,
                "exact_agreement": round(match / n, 4) if n else "",
                "agreement_ci95_low": round(lo, 4) if n else "",
                "agreement_ci95_high": round(hi, 4) if n else "",
                "kappa": "" if kappa is None else round(kappa, 4),
            }
        )
    return rows


def _item_summary(rows: list[dict[str, object]]) -> dict[str, object]:
    ev = [r for r in rows if r["n_articles"]]
    n = sum(r["n_articles"] for r in ev)
    match = sum(round(r["exact_agreement"] * r["n_articles"]) for r in ev)
    kappas = sorted(r["kappa"] for r in ev if r["kappa"] != "")
    return {
        "items_evaluable": len(ev),
        "item_pooled_agreement": round(match / n, 4) if n else "",
        "item_median_kappa": round(kappas[len(kappas) // 2], 3) if kappas else "",
        "items_kappa_ge_0.80_and_agreement_ge_0.90": sum(1 for r in ev if r["kappa"] != "" and r["kappa"] >= 0.8 and r["exact_agreement"] >= 0.9),
    }


def _summary(label: str, stats) -> dict[str, object]:
    evaluable = [s for s in stats if s.n > 0]
    n = sum(s.n for s in evaluable)
    match = sum(round(s.agreement * s.n) for s in evaluable)
    kappas = sorted(s.kappa for s in evaluable if s.kappa is not None)
    return {
        "comparison": label,
        "articles": max((s.n for s in evaluable), default=0),
        "variables_evaluable": len(evaluable),
        "pooled_exact_agreement": round(match / n, 4) if n else "",
        "median_kappa": round(kappas[len(kappas) // 2], 3) if kappas else "",
        "variables_kappa_ge_0.80_and_agreement_ge_0.90": sum(s.verdict.startswith("pass") for s in evaluable),
    }


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def run(export: Path, claude_dirs: list[Path], out: Path, reps: int = 1000, seed: int = 20260101) -> list[dict[str, object]]:
    out.mkdir(parents=True, exist_ok=True)
    records = read_export(export)
    r1 = {r["article_id"]: r["row"] for r in records if r["order"] == 1}
    r2 = {r["article_id"]: r["row"] for r in records if r["order"] == 2}
    double = sorted(set(r1) & set(r2))
    claude = load_claude(claude_dirs)
    names = {(r["article_id"], r["order"]): r["reviewer"] for r in records}

    columns = ["article_id", *(v.name for v in build_variables())]
    for name, table in (("human_rater1.csv", r1), ("human_rater2.csv", r2)):
        _write_csv(out / name, [{c: table[a].get(c, "") for c in columns} for a in sorted(table)])
    _write_csv(
        out / "human_ratings_long.csv",
        [{"article_id": r["article_id"], "study": r["study"], "reviewer": r["reviewer"], "order": r["order"], "claude_available": r["article_id"] in claude} for r in records],
    )

    comparisons = {
        "human1_vs_human2": (r1, r2, set(double)),
        "claude_vs_human1": (r1, claude, set(double)),
        "claude_vs_human2": (r2, claude, set(double)),
        "claude_vs_human1_all_rated": (r1, claude, None),
    }
    summary = []
    for mode in ("full", "conditional"):
        for label, (ta, tb, arts) in comparisons.items():
            a, b = (ta, tb) if mode == "full" else conditional(ta, tb)
            stats, domains, ids = compare_tables(a, b, articles=arts, reps=reps, seed=seed)
            write_report(out / mode / label, stats, domains, {"label": label, "mode": mode, "n_articles_compared": len(ids), "articles": ids})
            row = _summary(label, stats)
            row["mode"], row["articles"] = mode, len(ids)
            items = item_agreement(a, b, arts)
            _write_csv(out / mode / label / "agreement_items.csv", items)
            row.update(_item_summary(items))
            summary.append(row)
        # Claude vs every individual rating (pooled over reviewers) and per reviewer
        pairs = pooled_pairs(claude, records, mode == "conditional")
        by_rev: dict[str, list[bool]] = defaultdict(list)
        for _, a, b, rev in pairs:
            by_rev[rev].append(a == b)
        _write_csv(
            out / mode / "claude_vs_each_reviewer.csv",
            [
                {"reviewer": rev, "articles": sum(1 for r in records if r["reviewer"] == rev and r["article_id"] in claude), "item_answers": len(v), "item_exact_agreement": round(sum(v) / len(v), 4)}
                for rev, v in sorted(by_rev.items(), key=lambda kv: -len(kv[1]))
            ],
        )
    human_pairs: dict[str, list[bool]] = defaultdict(list)
    for aid in double:
        pair = " / ".join(sorted((names[(aid, 1)], names[(aid, 2)])))
        values = [(item_value(r1[aid], it.id), item_value(r2[aid], it.id)) for it in EXTRACTION_ITEMS]
        human_pairs[pair] += [a == b for a, b in values if a and b]
    _write_csv(
        out / "full" / "human_pairs.csv",
        [{"pair": p, "item_answers": len(v), "item_exact_agreement": round(sum(v) / len(v), 4)} for p, v in sorted(human_pairs.items())],
    )
    _write_csv(out / "summary.csv", summary)
    _workbook(out, summary)
    (out / "meta.json").write_text(
        json.dumps(
            {
                "export": export.name,
                "ratings": len(records),
                "studies": len(r1),
                "double_rated": len(double),
                "claude_available_double_rated": len(set(double) & set(claude)),
                "claude_available_any": len(set(r1) & set(claude)),
                "claude_dirs": [str(d) for d in claude_dirs],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return summary


def _workbook(out: Path, summary: list[dict[str, object]]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    sheets = [("Summary", summary)]
    for mode in ("full", "conditional"):
        for label in ("human1_vs_human2", "claude_vs_human1", "claude_vs_human2"):
            with (out / mode / label / "agreement_domains.csv").open(encoding="utf-8-sig") as h:
                sheets.append((f"{mode[:4]} dom {label.replace('_vs_', 'v')}"[:31], list(csv.DictReader(h))))
        with (out / mode / "claude_vs_each_reviewer.csv").open(encoding="utf-8-sig") as h:
            sheets.append((f"{mode[:4]} claude v reviewer", list(csv.DictReader(h))))
    items: dict[str, dict[str, object]] = {}
    for mode in ("full", "conditional"):
        for label in ("human1_vs_human2", "claude_vs_human1", "claude_vs_human2"):
            with (out / mode / label / "agreement_items.csv").open(encoding="utf-8-sig") as h:
                for r in csv.DictReader(h):
                    row = items.setdefault(r["item_id"], {"item_id": r["item_id"], "domain": r["domain"]})
                    row[f"{mode}:{label}:n"] = r["n_articles"]
                    row[f"{mode}:{label}:agree"] = r["exact_agreement"]
                    row[f"{mode}:{label}:kappa"] = r["kappa"]
    sheets.insert(1, ("Items", list(items.values())))
    # variable-level side by side
    side: dict[str, dict[str, object]] = {}
    for label in ("human1_vs_human2", "claude_vs_human1", "claude_vs_human2"):
        for mode in ("full", "conditional"):
            with (out / mode / label / "agreement_variables.csv").open(encoding="utf-8-sig") as h:
                for r in csv.DictReader(h):
                    row = side.setdefault(r["variable"], {"variable": r["variable"], "domain": r["domain"]})
                    row[f"{mode}:{label}:n"] = r["n_articles"]
                    row[f"{mode}:{label}:agree"] = r["exact_agreement"]
                    row[f"{mode}:{label}:kappa"] = r["kappa"]
    sheets.append(("Variables", list(side.values())))
    with (out / "full" / "human_pairs.csv").open(encoding="utf-8-sig") as h:
        sheets.append(("Human pairs", list(csv.DictReader(h))))
    for title, rows in sheets:
        ws = wb.create_sheet(title)
        if not rows:
            continue
        ws.append(list(rows[0].keys()))
        for r in rows:
            ws.append([_num(v) for v in r.values()])
    wb.save(out / "agreement_summary.xlsx")


def _num(v: object) -> object:
    if isinstance(v, str):
        try:
            return float(v) if "." in v else int(v)
        except ValueError:
            return v
    return v


def main() -> None:
    parser = argparse.ArgumentParser(description="Human-human and Claude-human agreement from a Covidence extraction export.")
    parser.add_argument("--export", type=Path, required=True, help="Covidence export (review_<id>_<date>.xlsx).")
    parser.add_argument("--claude", type=Path, action="append", required=True, help="Folder(s) of Claude JSON results (first wins).")
    parser.add_argument("--out", type=Path, default=Path("agreement_covidence"))
    parser.add_argument("--reps", type=int, default=1000)
    args = parser.parse_args()
    for row in run(args.export, args.claude, args.out, reps=args.reps):
        print(row)


if __name__ == "__main__":
    main()
