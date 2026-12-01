\# AI-Based Software Defect Prediction

## Python and Java source scanning

The CodeGuard website scans `.py` and `.java` files in a selected folder, or one pasted file. Python uses AST-based checks, a QuixBugs line-localization experiment, and a separate experimental function-ranking model trained on BugsInPy bug-fix locations. Java uses lightweight source-pattern and brace-structure checks; it does not compile Java or use a Java-trained model. Treat all scores as review priorities, not probabilities or proof of defects.
## Offline demo

For a no-internet presentation, double-click `Start_CodeGuard_Offline.bat`. It starts the local server and opens CodeGuard in your browser. Keep the separate server window open until the demo ends. See [`OFFLINE_DEMO_GUIDE.md`](OFFLINE_DEMO_GUIDE.md) for the preparation checklist and backup plan.

For a phone app link that works while your laptop is off, see [CLOUD_AND_PHONE_APP.md](CLOUD_AND_PHONE_APP.md). Hosted scans send code to the cloud server for analysis; submitted source is not saved.



This project uses the JM1 software metrics dataset to predict whether a software module may contain defects and to rank test modules by estimated defect risk.



\## Dataset



\- 13,204 modules and 22 columns

\- 21 software metric columns and one target column, `defects`

\- No missing values were found

\- 2,103 modules are labeled defective; 11,101 are labeled non-defective



The dataset contains module-level measurements, but no source code or line numbers. This project can rank modules by risk; it cannot identify the exact faulty line.



\## Model



The project uses a Random Forest classifier. The script splits the data into training and test sets, trains the model, ranks the test modules, and saves the trained model.



A trial using a 0.30 prediction threshold found 73% of the defective modules in the test set (recall 0.73). Precision for defective predictions was 0.32, so many flagged modules were not defective. These results are from one train/test split and may vary with other data.



\## Files



\- `dataset/jm1.csv` — dataset

\- `check\_data.py` — training and ranking script

## Broader Python benchmark inventory

The project includes `dataset/benchmarks/bugsinpy_inventory.csv`, a snapshot of the official BugsInPy metadata index with 501 bug records across 17 Python projects. Source: [BugsInPy](https://github.com/soarsmu/BugsInPy).

The earlier BugsInPy heuristic pilot sampled 82 bug records and measured CodeGuard's transparent function-priority score. It is retained as a separate baseline experiment; it is not the ML evaluation.

The full function-level ML study attempted all 501 inventory records across 17 projects. It produced 34,871 candidate functions from 562 changed-file cases, including 1,190 functions overlapping old-side patch locations. Five-fold GroupKFold held out complete projects. Average precision was 5.75% versus a 3.41% positive-label rate. Top-1 / Top-3 / Top-5 was 17.4% / 34.7% / 45.9%, below the transparent heuristic's 22.2% / 41.5% / 52.9%. Some files could not be mapped or fetched. The labels indicate fix-associated locations, not verified root causes.

A separate exact-line study now attempts the same 501-record inventory. It mapped 649,615 nonblank line candidates across 552 changed-file cases in 17 projects; 6,289 lines were selected by old-side patch locations. In five-fold project-held-out evaluation, Top-1 was 20/552 (3.6%), Top-3 was 36/552 (6.5%), and Top-5 was 57/552 (10.3%). The expected random-ranking rates were 3.0%, 6.6%, and 9.7%, respectively; average precision was 1.03% versus a 0.97% positive rate. This line model is close to random and is not used as a dependable live prediction. QuixBugs' 34 labeled lines remain a small separate benchmark, with Top-1 8/33 (24%). More data exposed the weakness; it did not establish reliable exact-line localization.
Rebuild with `python dataset/benchmarks/build_bugsinpy_function_dataset.py` and train/evaluate with `python dataset/benchmarks/train_bugsinpy_function_model.py`. Generated artifacts include `bugsinpy_function_dataset.csv`, `bugsinpy_function_text_features.npz`, `bugsinpy_function_model.joblib`, `bugsinpy_ml_report.json`, and `bugsinpy_ml_predictions.csv` under `dataset/benchmarks/`. For the expanded line study, run python dataset/benchmarks/build_bugsinpy_line_dataset.py and then python dataset/benchmarks/train_bugsinpy_line_model.py. The builder fetches source only in memory and writes feature tables and hashed text features, not raw source. The generated line table is about 92 MB and is intentionally not committed; rerun the builder to recreate it. The line model and compact report are saved under dataset/benchmarks/.
The BugsInPy repository currently has no repository license file; review the terms of each underlying project before redistributing source or derived artifacts. Do not bundle raw BugsInPy source files.

\- `module\_risk\_ranking.csv` — test modules ranked by predicted risk

\- `defect\_prediction\_model.joblib` — saved trained model

\- `requirements.txt` — Python packages used by the project



\## Run



Activate the virtual environment in Command Prompt:



```text

.venv\\Scripts\\activate







\## Test results at a 0.30 threshold



The model was evaluated on 2,641 held-out modules. The confusion matrix below uses rows for the actual label and columns for the predicted label, in the order non-defective (`False`) then defective (`True`):



| Actual | Predicted non-defective | Predicted defective |

|---|---:|---:|

| Non-defective | 1,572 | 648 |

| Defective | 114 | 307 |



The model found 307 of the 421 defective test modules and missed 114. It also flagged 648 non-defective modules for review. The threshold favors finding more defective modules, at the cost of more false alarms.

\## Threshold comparison



The same held-out test set gives different results depending on the risk threshold:



| Threshold | Defective modules found (recall) | False alarms |

|---:|---:|---:|

| 0.20 | 84% (354 of 421) | 973 |

| 0.30 | 73% (307 of 421) | 648 |

| 0.40 | 57% (239 of 421) | 366 |

| 0.50 | 40% (167 of 421) | 196 |



A lower threshold catches more defective modules but sends more non-defective modules for review. The appropriate threshold depends on how costly missed defects are compared with review effort.





\## Using the model with another module



`new\_modules.csv` is a template for entering 21 software measurements. JM1 provides these measurements for its own dataset rows, but it does not include source code or measurements for other projects. Leave the template blank unless you have valid measurements for a module; do not guess values.



\## Five-fold cross-validation



The model was also evaluated using five-fold cross-validation. Each module was predicted by a model that had not trained on that module. The counts below combine predictions across all five folds:



| Threshold | Defective modules found | False alarms |

|---:|---:|---:|

| 0.20 | 1,764 of 2,103 (84%) | 4,815 |

| 0.30 | 1,493 of 2,103 (71%) | 3,069 |

| 0.40 | 1,170 of 2,103 (56%) | 1,757 |

| 0.50 | 871 of 2,103 (41%) | 1,022 |



At the 0.30 threshold, precision was 0.33: about one-third of the modules flagged by the model were defective. The results are similar to the earlier single train/test split.





\## Line-localization experiment



A small experiment used two Python examples from QuixBugs, which provides buggy and corrected versions with tests.



\- For `gcd`, the coverage-based ranking placed the known faulty line first.

\- For `find\_first\_in\_sorted`, the faulty condition is `while lo <= hi` (the corrected version uses `while lo < hi`). Ochiai ranked another line higher; DStar tied the faulty line with several others.



This is an early fault-localization demonstration, not a trained machine-learning model. Two examples are not enough to claim reliable localization. JM1 remains the dataset for module-level defect prediction; QuixBugs provides small examples for exploring line-level localization.







A third example, `find\_in\_sorted`, was also ranked correctly: both Ochiai and DStar placed the faulty line 9 first. The corrected line advances the search to `mid + 1`.





The `bucketsort` example has a known defect on line 7. The locator did not isolate that line: Ochiai ranked other lines higher, and DStar tied line 7 with several others. Across these four examples, the known faulty line ranked uniquely first in two cases. This is an early demonstration, not enough evidence to claim reliable line localization.





For `quicksort`, the known faulty line is line 7, where the comparison should include values equal to the pivot. The locator could not distinguish it because the same lines ran in passing and failing tests. Across five examples, the known faulty line ranked uniquely first in two; the others were ambiguous or ranked lower.





\## Run the line-localization demo



From the main project folder, run:



```text

cd dataset\\QuixBugs-master

python localize\_gcd.py gcd







\## Machine-learning line-localization experiment



I compared a text-only line classifier with one that also used simple code-structure features. Both were evaluated with five-fold splits that kept each program together.



| Model | Top-1 | Top-3 | Top-5 |

|---|---:|---:|---:|

| Text only | 0/33 programs (0%) | 10/33 (30%) | 21/33 (64%) |

| Text plus code features | 8/33 programs (24%) | 15/33 (45%) | 23/33 (70%) |



Adding code features improved Top-1 and Top-3, but lowered Top-5. The results are mixed. The dataset contains only 34 defective-line examples, so this is an early experiment and the model is not reliable enough for real code review.




