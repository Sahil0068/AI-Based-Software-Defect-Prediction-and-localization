import joblib
import pandas as pd
from pathlib import Path

feature_names = [
    "loc", "v(g)", "ev(g)", "iv(g)", "n", "v", "l", "d", "i", "e",
    "b", "t", "lOCode", "lOComment", "lOBlank", "locCodeAndComment",
    "uniq_Op", "uniq_Opnd", "total_Op", "total_Opnd", "branchCount",
]

input_file = Path("new_modules.csv")

if not input_file.exists():
    template = pd.DataFrame(
        [{"module_id": "module_1", **{name: "" for name in feature_names}}]
    )
    template.to_csv(input_file, index=False)
    print("Created new_modules.csv.")
    print("Fill in its 21 metric values, save it, then run this program again.")
else:
    modules = pd.read_csv(input_file)

    missing_columns = [name for name in feature_names if name not in modules.columns]
    if missing_columns:
        print("The input file is missing these columns:", missing_columns)
    elif modules[feature_names].isna().any().any():
        print("Fill in all 21 metric values in new_modules.csv before running again.")
    else:
        model = joblib.load("defect_prediction_model.joblib")
        risks = model.predict_proba(modules[feature_names])[:, 1]

        results = pd.DataFrame({
            "module_id": modules["module_id"]
                if "module_id" in modules.columns
                else range(1, len(modules) + 1),
            "predicted_risk": risks,
            "flagged_for_review_at_0.30": risks >= 0.30,
        })

        results.to_csv("new_module_predictions.csv", index=False)
        print("Saved predictions to new_module_predictions.csv")
        print(results.to_string(index=False))
