import copy
import importlib
import json
import math
import sys
import types
from pathlib import Path

program = sys.argv[1] if len(sys.argv) > 1 else "gcd"
test_file = Path(f"json_testcases/{program}.json")

if not test_file.exists():
    print(f"Could not find test cases for: {program}")
    raise SystemExit(1)

module = importlib.import_module(f"python_programs.{program}")
function = getattr(module, program)
source_file = str(Path(module.__file__).resolve())

passed_lines = []
failed_lines = []

with test_file.open(encoding="utf-8") as file:
    for text in file:
        inputs, expected = json.loads(text)
        if not isinstance(inputs, list):
            inputs = [inputs]

        executed = set()
        line_events = [0]

        def trace_lines(frame, event, arg):
            if event == "line" and frame.f_code.co_filename == source_file:
                line_events[0] += 1
                executed.add(frame.f_lineno)
                if line_events[0] > 10000:
                    raise TimeoutError("Test stopped: too many executed lines")
            return trace_lines

        sys.settrace(trace_lines)
        try:
            result = function(*copy.deepcopy(inputs))
            if isinstance(result, types.GeneratorType):
                result = list(result)
            passed = result == expected
        except Exception:
            passed = False
        finally:
            sys.settrace(None)

        (passed_lines if passed else failed_lines).append(executed)

print(f"Program: {program}")
print(f"Passing tests: {len(passed_lines)}")
print(f"Failing tests: {len(failed_lines)}")

if not failed_lines:
    print("No failing tests, so there are no suspicious lines to rank.")
    raise SystemExit(0)

source_lines = Path(module.__file__).read_text(encoding="utf-8").splitlines()
all_lines = set()
for lines in passed_lines + failed_lines:
    all_lines.update(lines)

scores = []
for number in all_lines:
    failed_hits = sum(number in lines for lines in failed_lines)
    passed_hits = sum(number in lines for lines in passed_lines)
    failed_misses = len(failed_lines) - failed_hits

    ochiai_denominator = math.sqrt(
        len(failed_lines) * (failed_hits + passed_hits)
    )
    ochiai = failed_hits / ochiai_denominator if ochiai_denominator else 0

    dstar_denominator = passed_hits + failed_misses
    dstar = (
        failed_hits**2 / dstar_denominator
        if dstar_denominator
        else (float("inf") if failed_hits else 0)
    )

    scores.append((number, ochiai, dstar, failed_hits, passed_hits))

print("\nOchiai ranking:")
for number, score, _, failed_hits, passed_hits in sorted(
    scores, key=lambda row: (row[1], row[0]), reverse=True
)[:10]:
    print(f"Line {number}: {score:.2f} | failed {failed_hits}, passed {passed_hits}")
    print(f"    {source_lines[number - 1].strip()}")

print("\nDStar ranking:")
for number, _, score, failed_hits, passed_hits in sorted(
    scores, key=lambda row: (row[2], row[0]), reverse=True
)[:10]:
    print(f"Line {number}: {score:.2f} | failed {failed_hits}, passed {passed_hits}")
    print(f"    {source_lines[number - 1].strip()}")
