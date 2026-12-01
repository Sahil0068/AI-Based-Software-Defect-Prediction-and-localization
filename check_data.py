import joblib
import pandas as pd
from sklearn.model_selection import (
    train_test_split,
    StratifiedKFold,
    cross_val_predict,
)
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import precision_score, recall_score, confusion_matrix

data = pd.read_csv("dataset/jm1.csv")
X = data.drop(columns=["defects"])
y = data["defects"]

settings = {
    "n_estimators": 100,
    "random_state": 42,
    "class_weight": "balanced",
}
folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)

cv_model = RandomForestClassifier(**settings)
cv_probabilities = cross_val_predict(
    cv_model, X, y, cv=folds, method="predict_proba"
)[:, 1]

print("Five-fold cross-validation results")
print("threshold | precision | recall | TN | FP | FN | TP")

for threshold in [0.20, 0.30, 0.40, 0.50]:
    predictions = cv_probabilities >= threshold
    tn, fp, fn, tp = confusion_matrix(
        y, predictions, labels=[False, True]
    ).ravel()
    precision = precision_score(y, predictions, zero_division=0)
    recall = recall_score(y, predictions, zero_division=0)

    print(
        f"{threshold:9.2f} | {precision:9.2f} | {recall:6.2f} | "
        f"{tn:4d} | {fp:4d} | {fn:4d} | {tp:4d}"
    )

X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

model = RandomForestClassifier(**settings)
model.fit(X_train, y_train)

probabilities = model.predict_proba(X_test)[:, 1]
results = pd.DataFrame({
    "dataset_row": X_test.index,
    "actual_defects": y_test.values,
    "predicted_risk": probabilities,
    "predicted_defects_at_0.30": probabilities >= 0.30,
}).sort_values("predicted_risk", ascending=False)

results.to_csv("module_risk_ranking.csv", index=False)
joblib.dump(model, "defect_prediction_model.joblib")

print("\nRecreated module_risk_ranking.csv")
print("Recreated defect_prediction_model.joblib")
