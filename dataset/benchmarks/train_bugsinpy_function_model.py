"""Evaluate and train a BugsInPy function-ranking model with project-held-out folds."""
import json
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
DATA = HERE / "bugsinpy_function_dataset.csv"
TEXT = HERE / "bugsinpy_function_text_features.npz"
MODEL = HERE / "bugsinpy_function_model.joblib"
REPORT = HERE / "bugsinpy_ml_report.json"
PREDICTIONS = HERE / "bugsinpy_ml_predictions.csv"

def make_vectorizer():
    return HashingVectorizer(n_features=2**14, alternate_sign=False, norm="l2", ngram_range=(1, 2), token_pattern=r"(?u)\b\w+\b", dtype=np.float32)

def make_model():
    return LogisticRegression(solver="liblinear", class_weight="balanced", max_iter=400, C=1.0, random_state=42)

def top_k_hits(frame, score_column, ks=(1, 3, 5)):
    counts = frame.groupby("file_case")["bug_associated"].sum()
    cases = set(counts[counts > 0].index)
    grouped = {case: group for case, group in frame.groupby("file_case", sort=False) if case in cases}
    result = {}
    for k in ks:
        hits = sum(int((group.nlargest(k, score_column)["bug_associated"] == 1).any()) for group in grouped.values())
        result[f"top_{k}"] = {"hits": hits, "cases": len(grouped), "rate": round(hits / len(grouped), 4) if grouped else None}
    return result

def main():
    data = pd.read_csv(DATA)
    features = json.loads((HERE / "feature_schema.json").read_text(encoding="utf-8"))["features"]
    data_preparation = json.loads((HERE / "bugsinpy_dataset_summary.json" ).read_text(encoding="utf-8"))
    numeric = data[features].apply(pd.to_numeric, errors="coerce").fillna(0).to_numpy(dtype=np.float32)
    text = load_npz(TEXT).tocsr()
    if text.shape[0] != len(data):
        raise SystemExit("Text feature rows do not align with the numeric dataset.")
    y = data["bug_associated"].astype(int).to_numpy()
    projects = data["project"].astype(str).to_numpy()
    n_splits = min(5, len(set(projects)))
    if n_splits < 2 or len(set(y)) < 2:
        raise SystemExit("Need at least two projects and both label classes for grouped evaluation.")
    scores = np.full(len(data), np.nan, dtype=float)
    folds = []
    for fold, (tr, te) in enumerate(GroupKFold(n_splits=n_splits).split(numeric, y, groups=projects), 1):
        scaler = StandardScaler(with_mean=False)
        Xtr = hstack([text[tr], csr_matrix(scaler.fit_transform(numeric[tr]))], format="csr")
        Xte = hstack([text[te], csr_matrix(scaler.transform(numeric[te]))], format="csr")
        model = make_model(); model.fit(Xtr, y[tr]); scores[te] = model.predict_proba(Xte)[:, 1]
        held = sorted(set(projects[te])); folds.append({"fold":fold,"held_out_projects":held,"test_functions":int(len(te))})
        print(f"Completed fold {fold}/{n_splits}; held-out projects: {', '.join(held)}", flush=True)
    if np.isnan(scores).any(): raise RuntimeError("Some rows did not receive held-out predictions.")
    pred = (scores >= .5).astype(int)
    scored = data[["project","bug_id","file_case","file","function","line","end_line","heuristic_score","bug_associated"]].copy()
    scored["held_out_ml_score"] = scores
    ml_top = top_k_hits(scored,"held_out_ml_score"); heuristic_top = top_k_hits(scored,"heuristic_score")
    prevalence = float(y.mean())
    report = {"benchmark":"BugsInPy","task":"Rank Python functions containing bug-fix patch locations","label_definition":"Function overlaps an old-side changed line in a bug fix patch; this is a proxy, not a verified root cause.","dataset_rows":int(len(data)),"positive_function_rows":int(y.sum()),"negative_function_rows":int((y==0).sum()),"positive_fraction":round(prevalence,4),"projects":int(len(set(projects)),),"changed_file_cases":int(data.file_case.nunique()),"data_preparation":data_preparation,"split":f"{n_splits}-fold GroupKFold; each test fold holds out complete projects","feature_types":["numeric structure metrics","hashed code unigrams and bigrams"],"classification_at_threshold_0_5":{"precision":round(float(precision_score(y,pred,zero_division=0)),4),"recall":round(float(recall_score(y,pred,zero_division=0)),4),"f1":round(float(f1_score(y,pred,zero_division=0)),4),"average_precision":round(float(average_precision_score(y,scores)),4),"random_average_precision_reference":round(prevalence,4),"note":"Uncalibrated ranking score, not defect probability."},"localization_top_k":{"BugsInPy_ML":ml_top,"transparent_heuristic":heuristic_top},"folds":folds,"license_note":"BugsInPy repository metadata has no repository license file; review underlying project terms before redistributing source or artifacts."}
    scored.to_csv(PREDICTIONS,index=False); REPORT.write_text(json.dumps(report,indent=2),encoding="utf-8")
    scaler=StandardScaler(with_mean=False); Xall=hstack([text,csr_matrix(scaler.fit_transform(numeric))],format="csr")
    final=make_model(); final.fit(Xall,y)
    joblib.dump({"model":final,"scaler":scaler,"vectorizer":make_vectorizer(),"numeric_features":features,"score_note":"Uncalibrated review-ranking score, not defect probability."},MODEL)
    print("\nBugsInPy project-held-out evaluation")
    print(json.dumps(report["classification_at_threshold_0_5"],indent=2))
    print("Top-K localization, ML:",json.dumps(ml_top)); print("Top-K localization, transparent heuristic:",json.dumps(heuristic_top))
    print(f"Saved {REPORT.name}, {PREDICTIONS.name}, and {MODEL.name}.")

if __name__ == "__main__": main()
