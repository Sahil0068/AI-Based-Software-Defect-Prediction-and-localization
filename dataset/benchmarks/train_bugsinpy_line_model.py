"""Train and evaluate line-localization scores with complete projects held out."""
import json
import math
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix, hstack, load_npz
from sklearn.feature_extraction.text import HashingVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score
from sklearn.model_selection import GroupKFold
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parent
DATA = HERE / "bugsinpy_line_dataset.csv"
TEXT = HERE / "bugsinpy_line_text_features.npz"
SCHEMA = HERE / "bugsinpy_line_feature_schema.json"
MODEL = HERE / "bugsinpy_line_model.joblib"
REPORT = HERE / "bugsinpy_line_ml_report.json"
PREDICTIONS = HERE / "bugsinpy_line_ml_predictions.csv"


def make_vectorizer():
    return HashingVectorizer(n_features=2**14, alternate_sign=False, norm="l2",
                             ngram_range=(1, 2), token_pattern=r"(?u)\b\w+\b",
                             dtype=np.float32)


def make_model():
    return LogisticRegression(solver="liblinear", class_weight="balanced",
                              max_iter=400, C=1.0, random_state=42)


def top_k_metrics(frame, score_column):
    cases = [g for _, g in frame.groupby("file_case", sort=False)
             if int(g["bug_associated"].sum()) > 0]
    ranks = []
    random_expected = {k: 0.0 for k in (1, 3, 5)}
    for group in cases:
        positives = int(group["bug_associated"].sum())
        size = len(group)
        ranked = group.sort_values(score_column, ascending=False, kind="stable")
        positions = np.flatnonzero(ranked["bug_associated"].to_numpy() == 1)
        if len(positions):
            ranks.append(int(positions[0]) + 1)
        for k in random_expected:
            sample_size = min(k, size)
            if sample_size <= size-positives:
                random_expected[k] += 1 - math.comb(size-positives, sample_size) / math.comb(size, sample_size)
            else:
                random_expected[k] += 1.0
    total = len(cases)
    return {
        "cases": total,
        "random_expected_top_1_rate": round(random_expected[1]/total, 4) if total else None,
        "random_expected_top_3_rate": round(random_expected[3]/total, 4) if total else None,
        "random_expected_top_5_rate": round(random_expected[5]/total, 4) if total else None,
        "top_1_hits": sum(rank <= 1 for rank in ranks),
        "top_1_rate": round(sum(rank <= 1 for rank in ranks)/total, 4) if total else None,
        "top_3_hits": sum(rank <= 3 for rank in ranks),
        "top_3_rate": round(sum(rank <= 3 for rank in ranks)/total, 4) if total else None,
        "top_5_hits": sum(rank <= 5 for rank in ranks),
        "top_5_rate": round(sum(rank <= 5 for rank in ranks)/total, 4) if total else None,
        "mean_reciprocal_rank": round(float(np.mean([1/r for r in ranks])), 4) if ranks else None,
    }

def main():
    data = pd.read_csv(DATA)
    feature_names = json.loads(SCHEMA.read_text(encoding="utf-8"))["features"]
    numeric = data[feature_names].apply(pd.to_numeric, errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    text = load_npz(TEXT).tocsr()
    if text.shape[0] != len(data):
        raise SystemExit("Hashed text rows do not align with the line dataset.")
    labels = data["bug_associated"].astype(int).to_numpy()
    projects = data["project"].astype(str).to_numpy()
    splits = min(5, len(set(projects)))
    if splits < 2 or len(set(labels)) < 2:
        raise SystemExit("Need at least two projects and both line-label classes.")

    scores = np.full(len(data), np.nan, dtype=float)
    fold_results = []
    for fold, (train_idx, test_idx) in enumerate(
        GroupKFold(n_splits=splits).split(numeric, labels, groups=projects), 1
    ):
        scaler = StandardScaler(with_mean=False)
        train_x = hstack([text[train_idx], csr_matrix(scaler.fit_transform(numeric[train_idx]))], format="csr")
        test_x = hstack([text[test_idx], csr_matrix(scaler.transform(numeric[test_idx]))], format="csr")
        model = make_model()
        model.fit(train_x, labels[train_idx])
        scores[test_idx] = model.predict_proba(test_x)[:, 1]
        held = sorted(set(projects[test_idx]))
        fold_results.append({"fold": fold, "held_out_projects": held, "test_lines": int(len(test_idx))})
        print(f"Completed fold {fold}/{splits}; held-out: {', '.join(held)}", flush=True)
    if np.isnan(scores).any():
        raise RuntimeError("Some lines did not receive held-out predictions.")

    predictions = data[["project", "bug_id", "file_case", "file", "function", "line", "bug_associated"]].copy()
    predictions["held_out_ml_score"] = scores
    predictions["function_risk"] = data["function_risk"].to_numpy()
    topk = top_k_metrics(predictions, "held_out_ml_score")
    function_risk_baseline = top_k_metrics(predictions, "function_risk")
    threshold = .5
    binary = (scores >= threshold).astype(int)
    prevalence = float(labels.mean())
    per_project = {}
    for project, group in predictions.groupby("project"):
        metric = top_k_metrics(group, "held_out_ml_score")
        per_project[project] = metric

    report = {
        "benchmark": "BugsInPy",
        "task": "Rank source lines associated with bug-fix patches",
        "label_warning": "Patch-touched old-side line is a fix-associated proxy; it may not be the original root cause.",
        "line_candidates": int(len(data)),
        "patch_associated_lines": int(labels.sum()),
        "positive_fraction": round(prevalence, 6),
        "projects": int(len(set(projects))),
        "changed_file_cases": int(data["file_case"].nunique()),
        "split": f"{splits}-fold GroupKFold; each test fold holds out complete projects",
        "features": ["hashed three-line context", *feature_names],
        "classification_at_threshold_0_5": {
            "precision": round(float(precision_score(labels, binary, zero_division=0)), 4),
            "recall": round(float(recall_score(labels, binary, zero_division=0)), 4),
            "f1": round(float(f1_score(labels, binary, zero_division=0)), 4),
            "average_precision": round(float(average_precision_score(labels, scores)), 4),
            "random_average_precision_reference": round(prevalence, 4),
            "note": "Uncalibrated ranking score, not defect probability."
        },
        "localization_top_k": topk,
        "transparent_function_risk_top_k": function_risk_baseline,
        "per_project_localization_top_k": per_project,
        "folds": fold_results,
        "raw_source_saved": False,
    }
    predictions.to_csv(PREDICTIONS, index=False)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    scaler = StandardScaler(with_mean=False)
    full_x = hstack([text, csr_matrix(scaler.fit_transform(numeric))], format="csr")
    final = make_model()
    final.fit(full_x, labels)
    joblib.dump({
        "model": final, "scaler": scaler, "vectorizer": make_vectorizer(),
        "numeric_features": feature_names,
        "score_note": "Uncalibrated line-ranking score against fix-associated patch-location labels.",
    }, MODEL)
    print(json.dumps({"classification": report["classification_at_threshold_0_5"], "top_k": topk}, indent=2))
    print(f"Saved {REPORT.name}, {PREDICTIONS.name}, and {MODEL.name}.")


if __name__ == "__main__":
    main()


