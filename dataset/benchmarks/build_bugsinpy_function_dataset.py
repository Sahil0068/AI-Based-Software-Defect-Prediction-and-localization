"""Build numeric function features from BugsInPy bug-fix locations.

Rows are function candidates from buggy Python source. A positive label means
that a function contains an old-side patch line; this is a proxy for a bug-
related location, not a verified root cause. Source files are not written out.
"""
import argparse
import csv
import sys
import numpy as np
from scipy.sparse import save_npz
from sklearn.feature_extraction.text import HashingVectorizer
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
import evaluate_bugsinpy as benchmark  # noqa: E402
import website  # noqa: E402

INVENTORY = HERE / "bugsinpy_inventory.csv"
OUTPUT = HERE / "bugsinpy_function_dataset.csv"
FEATURES = website.BUGSPY_FEATURES
FIELDS = ["project", "bug_id", "file_case", "file", "function", "line", "end_line", "heuristic_score", *FEATURES, "bug_associated"]


def process_bug(item, project_info):
    project, bug_id = item["project"], item["bug_id"]
    project_root = f"projects/{project}"
    cache, rows, skipped = {}, [], Counter()
    try:
        bug_info = benchmark.parse_info(benchmark.fetch(benchmark.SOURCE + project_root + f"/bugs/{bug_id}/bug.info", cache))
        patch = benchmark.fetch(benchmark.SOURCE + project_root + f"/bugs/{bug_id}/bug_patch.txt", cache)
        repo_base = benchmark.github_raw_base(project_info["github_url"])
        commit = bug_info["buggy_commit_id"]
        for path, changed_lines in benchmark.parse_patch(patch):
            try:
                source = benchmark.fetch(f"{repo_base}/{commit}/{path}", cache)
                if len(source) > 1_000_000:
                    skipped["source over 1 MB"] += 1
                    continue
                analysis = website.analyze_python(path, source)
                functions = analysis["functions"]
                changed_functions = [fn for fn in functions if any(fn["line"] <= line <= fn["end_line"] for line in changed_lines)]
                if not changed_functions:
                    skipped["no patch line mapped to a function"] += 1
                    continue
                case = f"{project}|{bug_id}|{path}"
                source_lines = source.splitlines()
                positives = {fn["name"] + "|" + str(fn["line"]) for fn in changed_functions}
                for fn in functions:
                    code = "\n".join(source_lines[fn["line"] - 1:fn["end_line"]])
                    features = website.bugsinpy_features(code, fn["complexity"], fn["nesting"], fn.get("params", 0), len(fn["findings"]))
                    row = {"project": project, "bug_id": bug_id, "file_case": case, "file": path, "function": fn["name"], "line": fn["line"], "end_line": fn["end_line"], "heuristic_score": fn["risk"], "bug_associated": int(fn["name"] + "|" + str(fn["line"]) in positives)}
                    row.update(features)
                    row["_code"] = code
                    rows.append(row)
            except (RuntimeError, KeyError, ValueError, SyntaxError) as exc:
                skipped[f"file source/analysis unavailable: {type(exc).__name__}"] += 1
    except (RuntimeError, KeyError, ValueError) as exc:
        skipped[f"bug metadata unavailable: {type(exc).__name__}"] += 1
    return rows, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=12, help="parallel download workers (default: 12)")
    args = parser.parse_args()
    if args.workers < 1 or args.workers > 24:
        raise SystemExit("--workers must be between 1 and 24")
    website.MODEL_PATH = Path("__disabled_quixbugs_model__")
    website.BUGSPY_MODEL_PATH = Path("__disabled_bugsinpy_model__")
    with INVENTORY.open(encoding="utf-8", newline="") as file:
        inventory = list(csv.DictReader(file))
    project_names = sorted({row["project"] for row in inventory})
    project_info = {}
    with ThreadPoolExecutor(max_workers=min(args.workers, len(project_names))) as pool:
        pending = {pool.submit(benchmark.fetch, benchmark.SOURCE + f"projects/{project}/project.info", {}): project for project in project_names}
        for future in as_completed(pending):
            project = pending[future]
            try:
                project_info[project] = benchmark.parse_info(future.result())
            except Exception as exc:
                print(f"Skipping project {project}: {type(exc).__name__}", flush=True)
    inventory = [row for row in inventory if row["project"] in project_info]
    rows, skipped = [], Counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(process_bug, item, project_info[item["project"]]): item for item in inventory}
        for number, future in enumerate(as_completed(pending), 1):
            item = pending[future]
            try:
                bug_rows, bug_skipped = future.result()
                rows.extend(bug_rows)
                skipped.update(bug_skipped)
            except Exception as exc:
                skipped[f"unexpected {type(exc).__name__}"] += 1
            if number % 25 == 0 or number == len(pending):
                print(f"Processed {number}/{len(pending)} bugs; function candidates: {len(rows)}", flush=True)
    if not rows:
        raise SystemExit("No function candidates were prepared. Check network access and the inventory.")
    rows.sort(key=lambda row: (row["project"], int(row["bug_id"]), row["file"], row["line"]))
    vectorizer = HashingVectorizer(n_features=2**14, alternate_sign=False, norm="l2", ngram_range=(1, 2), token_pattern=r"(?u)\b\w+\b", dtype=np.float32)
    text_matrix = vectorizer.transform([row["_code"] for row in rows])
    save_npz(HERE / "bugsinpy_function_text_features.npz", text_matrix)
    for row in rows:
        del row["_code"]
    with OUTPUT.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    positives = sum(row["bug_associated"] for row in rows)
    cases = {row["file_case"] for row in rows}
    projects = {row["project"] for row in rows}
    print(f"Saved {OUTPUT.name}: {len(rows)} functions, {positives} patch-associated, {len(cases)} changed-file cases, {len(projects)} projects.")
    print("Skipped:", dict(skipped))
build_summary = {"benchmark": "BugsInPy", "inventory_bug_records_attempted": len(inventory), "projects": len(projects), "function_candidates": len(rows), "patch_associated_functions": positives, "changed_file_cases": len(cases), "skipped": dict(skipped), "raw_source_saved": False}
    (HERE / "bugsinpy_dataset_summary.json").write_text(__import__("json").dumps(build_summary, indent=2), encoding="utf-8")
    print("Only numeric features, hashed tokens, and benchmark IDs are saved; raw source code is not copied.")


if __name__ == "__main__":
    main()
