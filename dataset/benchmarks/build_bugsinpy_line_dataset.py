"""Build a line-level BugsInPy dataset from old-side bug-fix patch locations.

Only line-level features and labels are written. Fetched source code stays in
memory for feature extraction and is never stored in the project outputs.
Patch locations are fix-associated proxies, not verified root-cause labels.
"""
import argparse
import csv
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from scipy.sparse import save_npz
from sklearn.feature_extraction.text import HashingVectorizer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
import evaluate_bugsinpy as benchmark
import website

INVENTORY = HERE / "bugsinpy_inventory.csv"
DATASET = HERE / "bugsinpy_line_dataset.csv"
TEXT_FEATURES = HERE / "bugsinpy_line_text_features.npz"
SUMMARY = HERE / "bugsinpy_line_dataset_summary.json"
FEATURES = website.BUGSPY_LINE_FEATURES
FIELDS = ["project", "bug_id", "file_case", "file", "function", "line", *FEATURES, "bug_associated"]


def vectorizer():
    return HashingVectorizer(n_features=2**14, alternate_sign=False, norm="l2",
                             ngram_range=(1, 2), token_pattern=r"(?u)\b\w+\b",
                             dtype=np.float32)


def process_bug(item, project_info):
    project, bug_id = item["project"], item["bug_id"]
    cache, rows, skipped = {}, [], Counter()
    root = f"projects/{project}"
    try:
        bug_info = benchmark.parse_info(benchmark.fetch(
            benchmark.SOURCE + root + f"/bugs/{bug_id}/bug.info", cache))
        patch = benchmark.fetch(benchmark.SOURCE + root + f"/bugs/{bug_id}/bug_patch.txt", cache)
        repo_base = benchmark.github_raw_base(project_info["github_url"])
        commit = bug_info["buggy_commit_id"]
        for path, changed_lines in benchmark.parse_patch(patch):
            try:
                source = benchmark.fetch(f"{repo_base}/{commit}/{path}", cache)
                if len(source) > 1_000_000:
                    skipped["source over 1 MB"] += 1
                    continue
                analysis = website.analyze_python(path, source)
                lines = source.splitlines()
                # If nested functions overlap, count a line for its innermost function only.
                owners = {}
                for fn in sorted(analysis["functions"], key=lambda x: x["end_line"]-x["line"]):
                    for number in range(fn["line"], fn["end_line"]+1):
                        if number not in owners:
                            owners[number] = fn
                candidates = []
                for number, fn in owners.items():
                    line = lines[number-1] if 0 < number <= len(lines) else ""
                    if not line.strip():
                        continue
                    previous = lines[number-2] if number > 1 else ""
                    following = lines[number] if number < len(lines) else ""
                    relative = (number-fn["line"])/max(fn["end_line"]-fn["line"], 1)
                    features = website.bugsinpy_line_features(line, previous, following, fn, relative)
                    context = previous + "\n" + line + "\n" + following
                    candidates.append((number, fn, features, context))
                positive = set(changed_lines).intersection(n for n, _, _, _ in candidates)
                if not positive:
                    skipped["no changed source line inside a function"] += 1
                    continue
                case = f"{project}|{bug_id}|{path}"
                for number, fn, features, context in candidates:
                    row = {
                        "project": project, "bug_id": bug_id, "file_case": case,
                        "file": path, "function": fn["name"], "line": number,
                        "bug_associated": int(number in positive), "_context": context,
                    }
                    row.update(features)
                    rows.append(row)
            except (RuntimeError, KeyError, ValueError, SyntaxError) as exc:
                skipped[f"file source/analysis unavailable: {type(exc).__name__}"] += 1
    except (RuntimeError, KeyError, ValueError) as exc:
        skipped[f"bug metadata unavailable: {type(exc).__name__}"] += 1
    return rows, skipped


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()
    if not 1 <= args.workers <= 24:
        raise SystemExit("--workers must be between 1 and 24")

    website.MODEL_PATH = Path("__disabled_quixbugs_model__")
    website.BUGSPY_MODEL_PATH = Path("__disabled_bugsinpy_model__")
    with INVENTORY.open(encoding="utf-8", newline="") as file:
        inventory = list(csv.DictReader(file))
    projects = sorted({row["project"] for row in inventory})
    project_info, skipped = {}, Counter()
    with ThreadPoolExecutor(max_workers=min(args.workers, len(projects))) as pool:
        pending = {pool.submit(benchmark.fetch, benchmark.SOURCE + f"projects/{p}/project.info", {}): p
                   for p in projects}
        for future in as_completed(pending):
            project = pending[future]
            try:
                project_info[project] = benchmark.parse_info(future.result())
            except Exception as exc:
                skipped[f"project metadata unavailable: {type(exc).__name__}"] += 1
    inventory = [row for row in inventory if row["project"] in project_info]
    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(process_bug, item, project_info[item["project"]]): item for item in inventory}
        for done, future in enumerate(as_completed(pending), 1):
            try:
                bug_rows, bug_skipped = future.result()
                rows.extend(bug_rows)
                skipped.update(bug_skipped)
            except Exception as exc:
                skipped[f"unexpected {type(exc).__name__}"] += 1
            if done % 25 == 0 or done == len(pending):
                print(f"Processed {done}/{len(pending)} bug records; line candidates: {len(rows)}", flush=True)

    if not rows:
        raise SystemExit("No line candidates were generated.")
    texts = [row.pop("_context") for row in rows]
    positives = sum(int(row["bug_associated"]) for row in rows)
    with DATASET.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    save_npz(TEXT_FEATURES, vectorizer().transform(texts).tocsr())
    summary = {
        "benchmark": "BugsInPy",
        "task": "Rank source lines touched by bug-fix patches",
        "inventory_bug_records_attempted": len(inventory),
        "projects": len({row["project"] for row in inventory}),
        "changed_file_cases": len({row["file_case"] for row in rows}),
        "line_candidates": len(rows),
        "patch_associated_lines": positives,
        "other_line_candidates": len(rows)-positives,
        "positive_fraction": round(positives/max(len(rows), 1), 6),
        "label_definition": "Nonblank source line selected by old-side unified patch location; fix-associated proxy, not verified root cause.",
        "raw_source_saved": False,
        "text_features_saved": "hashed line-context matrix; raw source text is not stored",
        "skipped": dict(skipped),
    }
    SUMMARY.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Saved {DATASET.name}, {TEXT_FEATURES.name}, and {SUMMARY.name}.")


if __name__ == "__main__":
    main()


