from review_extraction.covidence_human import answers_to_row, harmonize, parse_row
from review_extraction.reviewer_agreement import analyse, compare

from test_covidence_human import _row


def _base():
    return answers_to_row("a", harmonize(parse_row(_row())))


def test_compare_identical_and_conditional():
    row = _base()
    full = compare(row, row, cond=False)
    assert full and all(a == b for _, a, b in full)
    other = dict(row, humerus_used="no")
    cond = compare(row, other, cond=True)
    items = {i for i, _, _ in cond}
    assert "humerus_used" in items and "humerus_scs_origin" not in items


def test_analyse_per_reviewer():
    row = _base()
    changed = dict(row, thorax_scs_origin="no_method_or_reference")
    records = [
        {"article_id": "a", "reviewer": "R1", "order": 1, "row": row},
        {"article_id": "a", "reviewer": "R2", "order": 2, "row": changed},
        {"article_id": "b", "reviewer": "R1", "order": 1, "row": row},
        {"article_id": "c", "reviewer": "R2", "order": 1, "row": row},
    ]
    claude = {"a": row, "b": row}  # no AI for c
    tables = analyse(records, claude, reps=50)
    rows = {r["reviewer"]: r for r in tables["reviewer_vs_ai"]}
    assert rows["R1"]["studies_with_ai"] == 2 and rows["R1"]["flag_lt_5_studies"]
    assert rows["R1"]["conditional:ai:agreement"] == 1.0
    assert rows["R2"]["studies_rated"] == 2 and rows["R2"]["studies_with_ai"] == 1
    assert rows["R2"]["conditional:ai:agreement"] < 1.0
    # same study: R1 agrees with AI fully, less with co-reviewer
    assert rows["R1"]["conditional:double:n_studies"] == 1
    assert rows["R1"]["conditional:double:ai_minus_co"] > 0
    worst = [d for d in tables["reviewer_disagreements"] if d["reviewer"] == "R2"]
    assert worst[0]["item_id"] == "thorax_scs_origin" and worst[0]["agreement"] == 0.0
    assert not [d for d in tables["reviewer_disagreements"] if d["reviewer"] == "R1"]
    assert {d["domain"] for d in tables["reviewer_vs_ai_by_domain"] if d["reviewer"] == "R1"} >= {"measurement_methods"}
