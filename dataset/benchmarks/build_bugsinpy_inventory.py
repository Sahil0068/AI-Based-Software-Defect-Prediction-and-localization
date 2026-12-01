"""Refresh the BugsInPy bug-metadata inventory using only the Python standard library."""

import csv
import json
import re
import urllib.request
from pathlib import Path


API_URL = "https://api.github.com/repos/soarsmu/BugsInPy/git/trees/master?recursive=1"
SOURCE_URL = "https://github.com/soarsmu/BugsInPy"
OUTPUT = Path(__file__).with_name("bugsinpy_inventory.csv")


def main():
    request = urllib.request.Request(
        API_URL, headers={"User-Agent": "CodeGuard-benchmark-inventory"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        tree = json.load(response)["tree"]

    paths = sorted(
        item["path"]
        for item in tree
        if re.fullmatch(r"projects/[^/]+/bugs/[^/]+/bug.info", item["path"])
    )

    with OUTPUT.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["project", "bug_id", "metadata_path", "source_url"])
        for path in paths:
            _, project, _, bug_id, _ = path.split("/")
            writer.writerow([project, bug_id, path, SOURCE_URL])

    projects = {path.split("/")[1] for path in paths}
    print(f"Wrote {len(paths)} bug records across {len(projects)} projects to {OUTPUT}")


if __name__ == "__main__":
    main()

