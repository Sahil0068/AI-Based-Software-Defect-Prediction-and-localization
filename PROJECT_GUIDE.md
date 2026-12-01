# CodeGuard — Major Project Guide

## Project summary

**CodeGuard · AI-Based Software Defect Prediction and Localization** is a Python and Java review application with an offline laptop mode and an optional hosted phone mode. It ranks files and functions for human investigation, points to selected source patterns, and explains the factors behind its review-priority index. It also presents the project's dataset experiments separately from the live Python source analyzer.

The analyzer does not prove that code contains a defect. A high score is a cue for review and testing, not a calibrated probability.

## Offline classroom demonstration

CodeGuard is a local web app. Its interface and scan endpoint run on the presenter's laptop, so the college does not need Wi-Fi or internet access. From the project folder, double-click `Start_CodeGuard_Offline.bat`; it starts the server and opens `http://127.0.0.1:8000/`. Scan the included `sample_project_to_scan` folder. Keep the separate server window open and the laptop awake for the demonstration. The Evaluation page's saved results are local; only its optional BugsInPy source hyperlink needs internet if clicked. Follow `OFFLINE_DEMO_GUIDE.md` for advance preparation and a USB backup checklist.

## Laptop and phone access

The laptop mode runs locally without internet. The hosted mode provides an HTTPS link that friends can open or install on their phones while the laptop is off; it requires internet, and submitted code is sent to the server for analysis but not saved. Hosting free plans may sleep when idle. See `CLOUD_AND_PHONE_APP.md` for deployment steps.

## Problem statement

Software teams have limited time to inspect every module equally. Defect prediction research can help prioritize review, while localization methods can direct a developer to a smaller portion of a program. The challenge is to evaluate those claims honestly: data may be imbalanced, benchmark projects may be old or written in another language, and a line changed in a bug fix is not automatically the original cause.

## Main objectives

1. Audit software defect datasets before training.
2. Compare useful machine-learning models with a simple baseline using metrics suited to class imbalance.
3. Extract Python code structure and selected review patterns.
4. Rank files and functions, show relevant lines, and explain review factors.
5. Evaluate localization against known bug-associated locations without claiming certainty beyond the labels.
6. Present results and limitations in language that developers and project reviewers can understand.

## Current implementation

### Local Python analyzer

The web app uses Python's built-in `ast` parser. It extracts functions and classes and measures nonblank lines, control-flow complexity, nesting depth, function size, and parameter count. It checks a small set of patterns such as mutable defaults, bare `except`, `eval`/`exec`, equality comparisons with `None`, and visible `while True` loops. A syntax error is shown with its line number when parsing fails.

### Transparent review-priority index

Each function receives a 0–100 heuristic score from five displayed factors:

| Factor | Maximum contribution |
|---|---:|
| Control-flow complexity | 25 |
| Nesting depth | 20 |
| Function size | 15 |
| Parameter count | 10 |
| Selected warning patterns | 30 |

These weights make the score explainable, but they are not learned or calibrated probabilities. Each file index combines the highest function score with a line-weighted average; files without functions receive a simpler structure score.

### User-facing features

- Choose individual files, select or drop a folder, or paste one Python or Java file.
- View file risk bars, ranked functions, pattern findings, and source lines.
- Search filenames and filter the hotspot list by a minimum review index.
- View counts by heuristic priority, static finding severity and source language.
- Inspect an architecture snapshot with each file's classes, functions, nonblank lines, and distinct imports.
- Select a function to see its score-factor breakdown.
- Compare repeated scans by project name using locally stored compact summaries.
- Download a CSV report containing file/function scores and findings.
- Inspect exact source lines, read proposed changes and export a complete CSV report.

## Dataset experiments and evidence

### JM1 benchmark

The project keeps JM1 as a historical C-software module benchmark. The version already used in this project has 13,204 rows, 21 metric columns, and a TRUE/FALSE defect label. It had no missing values in the initial check and 11,101 non-defective versus 2,103 defective rows. This benchmark can support experiments on JM1; it does **not** establish that the same model predicts defects in arbitrary Python projects.

The existing five-fold results at a 0.30 decision threshold were:

| Defect-class measure | Result |
|---|---:|
| Precision | 0.33 |
| Recall | 0.71 |
| True negatives | 8,032 |
| False positives | 3,069 |
| False negatives | 610 |
| True positives | 1,493 |

The evaluation is designed to make class imbalance visible: training uses `class_weight="balanced"`, folds preserve the class proportions, and threshold comparisons report defect precision and recall together with TN, FP, FN and TP. This shows both missed defective modules and false alarms, rather than relying on one overall score. A broader model comparison and JM1 duplicate/conflicting-label audit remain planned work.

### QuixBugs localization prototype

The current small line dataset contains 344 labeled lines from 33 programs: 34 defective-associated lines and 310 other lines. The grouped five-fold evaluation reported:

| Measure | Result |
|---|---:|
| Defective-line precision | 0.11 |
| Defective-line recall | 0.21 |
| Defective-line F1 | 0.14 |
| Top-1 localization | 8/33 programs (24%) |
| Top-3 localization | 15/33 programs (45%) |
| Top-5 localization | 23/33 programs (70%) |

This is preliminary evidence from a small dataset, not dependable general-purpose localization. A changed line can be related to a fix without being the original cause.

### Expanded BugsInPy line-level study

To broaden the 34-line QuixBugs experiment, a new study mapped old-side fix-patch locations to lines in the full available BugsInPy inventory. It attempted all 501 bug records across 17 projects and produced 649,615 nonblank line candidates in 552 changed-file cases, with 6,289 patch-associated lines. The raw source was used in memory and not saved.

Five-fold GroupKFold kept entire projects out of training. The model found a patch-associated line at Top-1 in 20/552 cases (3.6%), Top-3 in 36/552 (6.5%), and Top-5 in 57/552 (10.3%). Random-ranking expectations were 3.0%, 6.6%, and 9.7%; average precision was 1.03% versus 0.97% prevalence. This is near-random performance, so the model is not presented as a dependable live line predictor. A patch-touched line is also not guaranteed to be the root cause.
## Data strategy

- **JM1:** keep it for the historical module-level benchmark.
- **BugsInPy:** all 501 inventory records have now been attempted in separate full function- and line-level studies. The function model uses 34,871 candidates from 562 changed-file cases with project-held-out folds; average precision was 5.75% versus 3.41% prevalence, and Top-K remained below the transparent heuristic. The line model uses 649,615 line candidates from 552 cases; its Top-1 was 3.6%, close to the 3.0% random expectation. The earlier 82-record heuristic pilot remains a separate baseline only. Both studies use fix-patch locations as proxies, not verified root-cause labels.
- **Uploaded Python projects:** analyze their structure with the local AST-based checks. Do not apply the JM1 classifier to Python and describe it as validated Python defect prediction.

## Proposed model comparison

The next benchmark study should compare a majority-class baseline, Logistic Regression, Decision Tree, Random Forest, and Gradient Boosting. Use stratified folds for within-JM1 evaluation, report precision, recall, F1, PR-AUC, MCC and confusion matrices, and keep scaling or resampling inside each training fold. A project-held-out experiment is preferable when preparing Python examples so related files or revisions do not appear in both train and test sets.

## Limitations

- The live transparent review index is a heuristic; it is not a trained or calibrated defect probability.
- The pattern checks cover a subset of possible problems and can miss real defects or flag harmless code.
- JM1 describes older C modules. Its scores are kept separate from source-code analysis and do not validate Python or Java predictions.
- The BugsInPy Python model was evaluated with projects held out, but its average precision was 5.75% against a 3.41% positive-label rate, and its Top-K results were below the transparent heuristic. It is experimental, not dependable general-purpose detection.
- BugsInPy patch labels are proxies, not verified root causes. Some records/files could not be mapped or downloaded. The full exact-line model is near random at Top-K, so dependable line localization remains unsolved.
- QuixBugs has only 34 defective-associated line labels. The larger BugsInPy line study did not improve exact-line reliability. Java has no trained ML model; Java scanning uses lightweight structural and source-pattern rules and does not compile projects.
- Risk Drift records score summaries, not Git-based change history or verified defect history.
- More independently licensed datasets, stronger Python/Java model comparisons, calibration, SHAP explanations, and external replication remain future work.
- Developer-led workflow: CodeGuard ranks review and test targets and explains why they were prioritized; developers use tests and project context to decide changes.

## Suggested 2–3 minute demonstration

1. Explain the two distinct tracks: JM1 benchmark research and Python AST-based code review.
2. Paste a small Python example or select a project folder.
3. Review the file ranking, function ranking, line findings, and factor explanation.
4. Download the CSV report and explain that its score prioritizes review; it does not prove a defect.
5. Show JM1, QuixBugs, and both full-inventory BugsInPy studies. Explain that the function ML trails the heuristic and exact-line Top-1 is close to random; both use patch-location proxy labels.

## Team work plan

| Workstream | Suggested deliverable |
|---|---|
| Dataset and ML | JM1 audit, baseline/model comparison, reproducible metrics |
| Python analysis | AST metrics, code-quality review rules, clear finding descriptions |
| Localization | Improve exact-line ranking with verified root-cause labels and independently licensed benchmarks; current BugsInPy line Top-1 is 3.6% |
| Web app and integration | Connect modules, preserve transparent explanations, prepare a reliable demo |

Each workstream should test its own module and help integrate it; integration should not be left to one person at the end.

## Running locally

In Command Prompt, change to the project folder, activate its virtual environment, then start the server:

```bat
cd /d "C:\path\to\CodeGuardV3"
python website.py
```

Open `http://127.0.0.1:8000` in a browser and leave the server window open while using the site.


## Java source scanning

The website also accepts Java .java files alongside Python. Java results are generated by lightweight structural and source-pattern checks. They are not compiler diagnostics, and the Python-trained ML model is not applied to Java. Scores are review priorities only.



