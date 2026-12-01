"""Evaluate CodeGuard's function ranking on BugsInPy fix locations.

This tests the live transparent heuristic only; it does not train or evaluate
the separate QuixBugs machine-learning model. Changed lines are fix-associated
proxies and are not guaranteed to be the original root cause.
"""

import argparse
import csv
import itertools
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
import website  # noqa: E402

SOURCE = "https://raw.githubusercontent.com/soarsmu/BugsInPy/master/"
INVENTORY = Path(__file__).with_name("bugsinpy_inventory.csv")
OUT_CSV = Path(__file__).with_name("bugsinpy_evaluation.csv")
OUT_JSON = Path(__file__).with_name("bugsinpy_evaluation_summary.json")


def fetch(url, cache):
    if url in cache:
        return cache[url]
    last_error = None
    for attempt in range(4):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "CodeGuard-BugsInPy-Evaluation"})
            with urllib.request.urlopen(request, timeout=30) as response:
                text = response.read().decode("utf-8", errors="replace")
            cache[url] = text
            return text
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = exc
            time.sleep(1 + attempt)
    raise RuntimeError(f"Could not download {url}: {last_error}")


def parse_info(text):
    values = {}
    for line in text.splitlines():
        match = re.match(r"\s*([A-Za-z_]+)\s*=\s*[\"'](.*?)[\"']\s*$", line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def parse_patch(text):
    """Return Python paths and changed old-side line numbers from a unified diff."""
    files, path, old_line, changed = [], None, None, set()
    added_in_hunk = deleted_in_hunk = False

    def finish_hunk():
        nonlocal added_in_hunk, deleted_in_hunk
        if path and added_in_hunk and not deleted_in_hunk and old_line is not None:
            changed.add(max(1, old_line))
        added_in_hunk = deleted_in_hunk = False

    def finish_file():
        finish_hunk()
        if path and path.endswith(".py") and changed:
            files.append((path, sorted(changed)))

    for line in text.splitlines():
        if line.startswith("diff --git "):
            finish_file()
            path, old_line, changed = None, None, set()
        elif line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith("@@ "):
            finish_hunk()
            match = re.match(r"@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@", line)
            if match:
                old_line = int(match.group(1))
        elif old_line is not None and not line.startswith("\\"):
            if line.startswith("--- ") or line.startswith("+++ "):
                continue
            if line.startswith("-"):
                changed.add(old_line)
                old_line += 1
                deleted_in_hunk = True
            elif line.startswith("+"):
                added_in_hunk = True
            else:
                old_line += 1
    finish_file()
    return files


def github_raw_base(url):
    match = re.match(r"https?://github\.com/([^/]+/[^/]+?)(?:\.git)?/?$", url.strip())
    if not match:
        raise ValueError(f"Unrecognized GitHub project URL: {url}")
    return "https://raw.githubusercontent.com/" + match.group(1)


def evaluate_file(project, bug_id, path, changed_lines, source):
    analysis = website.analyze(path, source)
    functions = sorted(analysis["functions"], key=lambda fn: fn["risk"], reverse=True)
    changed_functions = {
        fn["name"] for fn in functions
        if any(fn["line"] <= line <= fn["end_line"] for line in changed_lines)
    }
    ranked_names = [fn["name"] for fn in functions]
    return {
        "project": project,
        "bug_id": bug_id,
        "file": path,
        "changed_lines": len(changed_lines),
        "function_count": len(functions),
        "changed_functions": ";".join(sorted(changed_functions)),
        "top_1": int(bool(changed_functions.intersection(ranked_names[:1]))),
        "top_3": int(bool(changed_functions.intersection(ranked_names[:3]))),
        "top_5": int(bool(changed_functions.intersection(ranked_names[:5]))),
        "evaluated": int(bool(changed_functions and functions)),
        "note": "Fix-associated location proxy; not a verified root-cause label.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0, help="maximum bug cases; 0 means all")
    parser.add_argument("--per-project", type=int, default=0, help="take up to this many cases per project; 0 means all")
    args = parser.parse_args()

    # Turn off the unrelated ML model so these scores measure the live heuristic.
    website.MODEL_PATH = Path("__disabled_for_heuristic_eval__")
    cache, rows, skipped = {}, [], defaultdict(int)
    with INVENTORY.open(encoding="utf-8", newline="") as file:
        inventory = list(csv.DictReader(file))
    inventory_total = len(inventory)
    if args.per_project:
        selected = []
        grouped = itertools.groupby(inventory, key=lambda row: row["project"])
        for _, group in grouped:
            project_cases = sorted(list(group), key=lambda row: int(row["bug_id"]))
            count = min(args.per_project, len(project_cases))
            positions = ([len(project_cases) // 2] if count == 1 else
                         [round(i * (len(project_cases) - 1) / (count - 1)) for i in range(count)])
            selected.extend(project_cases[position] for position in positions)
        inventory = selected
    if args.limit:
        inventory = inventory[:args.limit]

    for number, item in enumerate(inventory, 1):
        project, bug_id = item["project"], item["bug_id"]
        root = f"projects/{project}"
        try:
            project_info = parse_info(fetch(SOURCE + root + "/project.info", cache))
            bug_info = parse_info(fetch(SOURCE + root + f"/bugs/{bug_id}/bug.info", cache))
            patch = fetch(SOURCE + root + f"/bugs/{bug_id}/bug_patch.txt", cache)
            repo_base = github_raw_base(project_info["github_url"])
            commit = bug_info["buggy_commit_id"]
            for path, changed_lines in parse_patch(patch):
                try:
                    source = fetch(f"{repo_base}/{commit}/{path}", cache)
                    result = evaluate_file(project, bug_id, path, changed_lines, source)
                    rows.append(result)
                    if not result["evaluated"]:
                        skipped["no changed line inside a function"] += 1
                except (RuntimeError, KeyError, ValueError) as exc:
                    skipped[f"source unavailable: {type(exc).__name__}"] += 1
        except (RuntimeError, KeyError, ValueError) as exc:
            skipped[f"bug metadata unavailable: {type(exc).__name__}"] += 1
        print(f"Processed {number}/{len(inventory)} bugs; Python files evaluated: {len(rows)}", flush=True)

    eligible = [row for row in rows if row["evaluated"]]
    fields = list(rows[0]) if rows else ["project", "bug_id"]
    with OUT_CSV.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    summary = {
        "benchmark": "BugsInPy",
        "method": "CodeGuard transparent AST heuristic; no machine-learning training",
        "label_definition": "Functions containing old-side lines changed by the fix patch",
        "label_warning": "A fix-associated line may not be the original root cause.",
        "inventory_total_records": inventory_total,
        "bug_cases_processed": len(inventory),
        "sampling_method": f"Up to {args.per_project} bug cases sampled across each project's ID range." if args.per_project else "All inventory records.",
        "projects_seen": len({item["project"] for item in inventory}),
        "python_files_with_patch_locations": len(rows),
        "eligible_file_cases_with_changed_function": len(eligible),
        "top_1": round(sum(row["top_1"] for row in eligible) / len(eligible), 4) if eligible else None,
        "top_3": round(sum(row["top_3"] for row in eligible) / len(eligible), 4) if eligible else None,
        "top_5": round(sum(row["top_5"] for row in eligible) / len(eligible), 4) if eligible else None,
        "skipped": dict(skipped),
    }
    OUT_JSON.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Saved {OUT_CSV.name} and {OUT_JSON.name}")


if __name__ == "__main__":
    main()

