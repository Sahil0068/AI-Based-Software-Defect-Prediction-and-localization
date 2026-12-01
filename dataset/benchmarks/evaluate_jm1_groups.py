"""Run the JM1 metric-profile audit. Prints results and leaves trained artifacts untouched."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import average_precision_score, confusion_matrix
from sklearn.model_selection import StratifiedGroupKFold


def evaluate(path):
    data = pd.read_csv(path)
    x = data.drop(columns="defects")
    y = data["defects"]
    if data.isna().any().any() or set(y.unique()) != {False, True}:
        raise ValueError("Expected complete metric rows with boolean labels.")
    groups, profiles = pd.factorize(pd.MultiIndex.from_frame(x), sort=True)
    grouped_labels = y.groupby(groups)
    conflicting = grouped_labels.nunique().gt(1)
    scores = np.full(len(data), np.nan)
    splitter = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42)
    for train, test in splitter.split(x, y, groups):
        if np.intersect1d(groups[train], groups[test]).size:
            raise RuntimeError("A metric profile crossed the fold boundary.")
        model = RandomForestClassifier(n_estimators=100, class_weight="balanced", random_state=42, n_jobs=1)
        model.fit(x.iloc[train], y.iloc[train])
        scores[test] = model.predict_proba(x.iloc[test])[:, list(model.classes_).index(True)]
    if not np.isfinite(scores).all():
        raise ValueError("Missing out-of-fold predictions.")
    tn, fp, fn, tp = map(int, confusion_matrix(y, scores >= 0.30, labels=[False, True]).ravel())
    return {
        "rows": len(data), "profiles": len(profiles), "conflicting_profiles": int(conflicting.sum()),
        "rows_in_conflicting_profiles": int(grouped_labels.size()[conflicting].sum()),
        "threshold": 0.30, "tn": tn, "fp": fp, "fn": fn, "tp": tp,
        "precision": round(tp / (tp + fp), 4), "recall": round(tp / (tp + fn), 4),
        "f1": round(2 * tp / (2 * tp + fp + fn), 4),
        "average_precision": round(float(average_precision_score(y, scores)), 4),
    }


if __name__ == "__main__":
    print("JM1 grouped evaluation", json.dumps(evaluate(Path(__file__).resolve().parents[1] / "jm1.csv"), sort_keys=True))
