"""Local CodeGuard server. Put this beside index.html in the project root."""
import ast, json, os, re, sqlite3, textwrap
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
from contextlib import closing
from functools import lru_cache
from time import perf_counter
from review_patterns import local_review
from review_rules import Checks, SEVERITIES, finding, java_scan
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parent
MODEL_PATH=ROOT/'dataset'/'QuixBugs-master'/'line_localization_model.joblib'
BUGSPY_MODEL_PATH=ROOT/'dataset'/'benchmarks'/'bugsinpy_function_model.joblib'
DB=ROOT/'data'/'risk_history.db'
IS_CLOUD=os.environ.get('CODEGUARD_CLOUD')=='1'
MAX_FILES = 500
MAX_SOURCE_BYTES = 2_000_000
MAX_REQUEST_BYTES = 12_500_000

class Flow(ast.NodeVisitor):
    def __init__(self,root=None): self.root=root; self.cyclo=1; self.depth=0; self.maxdepth=0
    def visit_FunctionDef(self,n):
        if n is self.root:
            for x in n.body:self.visit(x)
    visit_AsyncFunctionDef=visit_FunctionDef
    def branch(self,n):
        self.cyclo+=1; self.depth+=1; self.maxdepth=max(self.depth,self.maxdepth)
        for x in ast.iter_child_nodes(n):self.visit(x)
        self.depth-=1
    visit_If=branch; visit_For=branch; visit_AsyncFor=branch; visit_While=branch
    visit_ExceptHandler=branch
    def visit_IfExp(self,n):self.cyclo+=1; self.generic_visit(n)
    def visit_BoolOp(self,n):self.cyclo+=max(len(n.values)-1,0); self.generic_visit(n)

def score(cyclo,nesting,size,params,warnings):
    parts={'Control-flow complexity':min(max(cyclo-1,0)/9,1)*25,'Nesting depth':min(nesting/4,1)*20,'Function size':min(size/80,1)*15,'Parameter count':min(params/8,1)*10,'Flagged patterns':min(warnings/3,1)*30}
    parts={k:round(v,1) for k,v in parts.items()}; return round(sum(parts.values()),1),parts

BUGSPY_FEATURES = ["nonblank_lines", "complexity", "nesting", "parameter_count", "finding_count", "branch_count", "loop_count", "call_count", "return_count", "operator_count", "avg_line_length", "comment_ratio"]

BUGSPY_LINE_FEATURES = [
    "line_length", "indentation", "operator_count", "has_control_keyword", "has_return",
    "relative_position", "function_risk", "function_complexity", "function_nesting",
    "function_size", "function_parameter_count", "function_finding_count",
    "is_comment", "context_line_length", "neighbor_operator_count",
]

def bugsinpy_line_features(line, previous, following, fn, relative_position):
    return {
        "line_length": len(line),
        "indentation": len(line) - len(line.lstrip()),
        "operator_count": len(re.findall(r"[=+\-*/%<>!]", line)),
        "has_control_keyword": int(bool(re.search(r"\b(?:if|elif|else|for|while|try|except|raise)\b", line))),
        "has_return": int(bool(re.search(r"\breturn\b", line))),
        "relative_position": relative_position,
        "function_risk": fn.get("risk", 0),
        "function_complexity": fn.get("complexity", 1),
        "function_nesting": fn.get("nesting", 0),
        "function_size": fn.get("lines", 1),
        "function_parameter_count": fn.get("params", 0),
        "function_finding_count": len(fn.get("findings", [])),
        "is_comment": int(line.lstrip().startswith("#")),
        "context_line_length": len(previous) + len(following),
        "neighbor_operator_count": len(re.findall(r"[=+\-*/%<>!]", previous + following)),
    }

def bugsinpy_features(code, complexity, nesting, params, warnings):
    lines = (code or "").splitlines()
    try:
        tree = ast.parse(textwrap.dedent(code or "pass"))
        nodes = list(ast.walk(tree))
    except (SyntaxError, ValueError):
        nodes = []
    nonblank = [line for line in lines if line.strip()]
    return {
        "nonblank_lines": len(nonblank),
        "complexity": complexity,
        "nesting": nesting,
        "parameter_count": params,
        "finding_count": warnings,
        "branch_count": sum(isinstance(node, (ast.If, ast.IfExp, ast.BoolOp, ast.Try, ast.ExceptHandler)) for node in nodes),
        "loop_count": sum(isinstance(node, (ast.For, ast.AsyncFor, ast.While)) for node in nodes),
        "call_count": sum(isinstance(node, ast.Call) for node in nodes),
        "return_count": sum(isinstance(node, ast.Return) for node in nodes),
        "operator_count": sum(isinstance(node, (ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp)) for node in nodes),
        "avg_line_length": round(sum(len(line) for line in nonblank) / max(len(nonblank), 1), 2),
        "comment_ratio": round(sum(line.lstrip().startswith("#") for line in nonblank) / max(len(nonblank), 1), 4),
    }

@lru_cache(maxsize=2)
def load_model(path):
    if not path.is_file():
        return None
    try:
        import joblib
        return joblib.load(path)
    except (ImportError, OSError, ValueError, AttributeError, TypeError):
        return None


def _function_scores(bundle, features, snippets):
    try:
        import numpy as np
        from scipy.sparse import csr_matrix, hstack
        numeric = np.asarray([[row[k] for k in bundle["numeric_features"]] for row in features],
                             dtype=np.float32)
        matrix = hstack([bundle["vectorizer"].transform(snippets),
                         csr_matrix(bundle["scaler"].transform(numeric))], format="csr")
        return [round(float(value) * 100, 1) for value in bundle["model"].predict_proba(matrix)[:, 1]]
    except (ImportError, ValueError, TypeError, KeyError, AttributeError):
        return []


def bugsinpy_ml_score(features, source=""):
    """Single-function interface retained for existing experiment scripts."""
    bundle = load_model(BUGSPY_MODEL_PATH)
    scores = _function_scores(bundle, [features], [source]) if bundle is not None else []
    return scores[0] if scores else None


def rank_functions(functions, lines):
    """Score each file in a single sparse batch using the training feature order."""
    bundle = load_model(BUGSPY_MODEL_PATH)
    if bundle is None or not functions:
        return
    snippets = ["\n".join(lines[f["line"] - 1:f["end_line"]]) for f in functions]
    features = [bugsinpy_features(code, f["complexity"], f["nesting"], f["params"],
                                  len(f["findings"])) for code, f in zip(snippets, functions)]
    for fn, value in zip(functions, _function_scores(bundle, features, snippets)):
        fn["bugs_inpy_ml_score"] = value


def ml_values(lines):
    """Return QuixBugs model scores separately from the transparent heuristic."""
    model = load_model(MODEL_PATH)
    if model is None or not lines: return []
    try:
        import pandas as pd
        s=pd.Series(lines,dtype="string").fillna("")
        frame=pd.DataFrame({"code":s})
        frame["line_length"]=s.str.len()
        frame["indentation"]=s.str.len()-s.str.lstrip().str.len()
        frame["operator_count"]=s.str.count(r"[=+\-*/%<>!]")
        frame["has_control_keyword"]=s.str.contains(r"\b(?:if|elif|else|for|while|try|except)\b",regex=True).astype(int)
        frame["has_return"]=s.str.contains(r"\breturn\b",regex=True).astype(int)
        return [round(float(v)*100,1) for v in model.predict_proba(frame)[:,1]]
    except Exception:return []

def physical_lines(source):
    """Follow parser line numbering, including Unicode separators inside literals."""
    text = source.replace("\r\n", "\n").replace("\r", "\n")
    return text.removesuffix("\n").split("\n") if text else []


def python_scopes(tree):
    named = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    scopes = {}
    stack = [(tree, "")]
    while stack:
        node, parent = stack.pop()
        if isinstance(node, named):
            parent = f"{parent}.{node.name}" if parent else node.name
            scopes[node] = parent
        stack.extend((child, parent) for child in ast.iter_child_nodes(node))
    return scopes


def analyze_python(name,source):
    lines=physical_lines(source); funcs=[]; alerts=[]; tree=None; syntax=None
    parse_lines = lines.copy() if source.startswith('\ufeff') else lines
    if parse_lines is not lines:
        parse_lines[0] = parse_lines[0].removeprefix('\ufeff')
    try:tree=ast.parse((source.removeprefix('\ufeff') or '\n'),filename=name)
    except SyntaxError as exc:
        line = min(max(1, exc.lineno or 1), max(1, len(lines)))
        syntax = {"line": line, "message": exc.msg}
        item = finding("syntax", line)
        item["message"] += " " + exc.msg
        alerts.append(item)
    if tree:
        ml = ml_values(lines)
        module_checks = Checks(lines=parse_lines)
        module_checks.visit(tree)
        alerts.extend(module_checks.items)
        for n, scope in python_scopes(tree).items():
            if not isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):continue
            flow=Flow(n); flow.visit(n); checks=Checks(n,parse_lines); checks.visit(n)
            for item in local_review(n, parse_lines):
                item.update(display_severity="improvement" if item["severity"]=="low" else item["severity"],
                            origin="Static check", source="static_analysis", confidence=None,
                            limitation=item["tradeoff"], example="")
                checks.items.append(item)
            start=n.lineno; end=getattr(n,'end_lineno',start); count=end-start+1
            args=n.args; params=len(args.posonlyargs+args.args+args.kwonlyargs)
            risk,factors=score(flow.cyclo,flow.maxdepth,count,params,len(checks.items))
            window=ml[start-1:end]; best=window.index(max(window))+start if window else None
            funcs.append({'name':n.name,'scope':scope,'line':start,'end_line':end,'lines':count,'complexity':flow.cyclo,'nesting':flow.maxdepth,'params':params,'bugs_inpy_ml_score':None,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','factors':factors,'findings':checks.items,'experimental_ml':max(window) if window else None,'ml_line':best})
            alerts.extend(checks.items)
        rank_functions(funcs, lines)
    if funcs:
        avg=sum(f['risk']*f['lines'] for f in funcs)/sum(f['lines'] for f in funcs)
        risk=round(.65*max(f['risk'] for f in funcs)+.35*avg,1)
    else:risk=score(1,0,sum(bool(x.strip()) for x in lines),0,len(alerts))[0]
    nodes=list(ast.walk(tree)) if tree else []
    classes=sum(isinstance(n,ast.ClassDef) for n in nodes)
    imports=sorted(({a.name for n in nodes if isinstance(n,ast.Import) for a in n.names}|{n.module or '' for n in nodes if isinstance(n,ast.ImportFrom)})-{''})
    practices = [{"line": n.lineno, "title": "Context manager used",
                  "message": "The with statement calls the context manager exit method when its block finishes."}
                 for n in nodes if isinstance(n, (ast.With, ast.AsyncWith))]
    return {'name':name,'language':'Python','practices':practices,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','loc':sum(bool(x.strip()) for x in lines),'functions_count':len(funcs),'classes_count':classes,'imports':imports,'functions':sorted(funcs,key=lambda x:x['risk'],reverse=True),'alerts':sorted(alerts,key=lambda x:x['line']),'syntax_error':syntax,'source_lines':lines}

def analyze_java(name,source):
    source = source.replace('\r\n', '\n').replace('\r', '\n')
    lines = physical_lines(source)
    mask, starts, alerts = java_scan(source)
    funcs = []
    # This lightweight scanner recognizes ordinary Java method declarations. It does not compile Java.
    # Match the declaration immediately after a member boundary or line start.
    # Keep modifier and return-type matching disjoint to avoid ambiguous backtracking.
    method_re = re.compile(
        r"(?m)(?:^|(?<=[;{}]))[ \t]*(?:(?:public|protected|private|static|final|abstract|"
        r"synchronized|native|strictfp|default)\s+)*(?:<[^>\n]+>\s+)?"
        r"(?:[A-Za-z_$][\w.$]*(?:\s*<[^;{}()\n]+>)?(?:\s*\[\s*\])*\s+)?"
        r"([A-Za-z_$][\w$]*)\s*\(([^;{}()]*)\)\s*(?:throws\s+[\w$., ]+)?\s*\{")
    class_re=re.compile(r'\b(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)')
    class_names = class_re.findall(mask)
    class_count = len(class_names)
    constructors = set(class_names)
    imports=sorted(set(re.findall(r'(?m)^\s*import\s+(?:static\s+)?([\w.*]+)\s*;',mask)))

    stack, ends = [], {}
    for brace in re.finditer(r"[{}]", mask):
        if brace[0] == "{":
            stack.append(brace.start())
        elif stack:
            ends[stack.pop()] = brace.start()
    for match in method_re.finditer(mask):
        name_token = match.group(1)
        prefix = mask[match.start():match.start(1)].strip()
        if name_token in {"if", "for", "while", "switch", "catch", "synchronized", "try"}:
            continue
        if (not prefix and name_token not in constructors) or re.search(r"\b(?:new|return|throw)$", prefix):
            continue
        open_brace = match.end() - 1
        end_pos = ends.get(open_brace, len(mask) - 1)
        start = bisect_right(starts, match.start(1))
        end = bisect_right(starts, end_pos)
        body=mask[open_brace+1:end_pos]
        method_alerts=[item for item in alerts if start<=item['line']<=end]
        complexity=1+len(re.findall(r'\b(?:if|for|while|catch|case)\b|&&|\|\||\?(?!=)',body))
        depth=maximum=0
        for char in body:
            if char=='{':
                depth+=1; maximum=max(maximum,depth)
            elif char=='}':depth=max(0,depth-1)
        params=match.group(2).strip()
        parameter_count=0 if not params else len([part for part in params.split(',') if part.strip()])
        risk,factors=score(complexity,maximum,max(end-start+1,1),parameter_count,len(method_alerts))
        funcs.append({'name':match.group(1),'line':start,'end_line':end,'lines':max(end-start+1,1),'complexity':complexity,'nesting':maximum,'params':parameter_count,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','factors':factors,'findings':method_alerts,'experimental_ml':None,'ml_line':None})

    if funcs:
        avg=sum(f['risk']*f['lines'] for f in funcs)/sum(f['lines'] for f in funcs)
        risk=round(.65*max(f['risk'] for f in funcs)+.35*avg,1)
    else:risk=score(1,0,sum(bool(line.strip()) for line in lines),0,len(alerts))[0]
    return {'name':name,'language':'Java','risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','loc':sum(bool(line.strip()) for line in lines),'functions_count':len(funcs),'classes_count':class_count,'imports':imports,'functions':sorted(funcs,key=lambda x:x['risk'],reverse=True),'alerts':sorted(alerts,key=lambda x:x['line']),'syntax_error':None,'source_lines':lines}

def analyze(name,source):
    return analyze_java(name,source) if Path(name).suffix.lower()=='.java' else analyze_python(name,source)

def history(project,files):
    if not files: return {"risk":None, "delta":None, "history":[], "changed":[]}
    risk=round(sum(f['risk'] for f in files)/len(files),1)
    current=[{'key':f['name']+'::'+x['name'],'risk':x['risk']} for f in files for x in f['functions']]
    DB.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(DB)) as c, c:
        c.execute('CREATE TABLE IF NOT EXISTS scans(id INTEGER PRIMARY KEY,project TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP,risk REAL,files INTEGER,summary TEXT)')
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT risk,summary FROM scans WHERE project=? ORDER BY id DESC LIMIT 1',(project,)).fetchone()
        c.execute('INSERT INTO scans(project,risk,files,summary) VALUES(?,?,?,?)',(project,risk,len(files),json.dumps(current)))
        rows=c.execute('SELECT at,risk,files FROM scans WHERE project=? ORDER BY id DESC LIMIT 12',(project,)).fetchall()
    before={x['key']:x['risk'] for x in json.loads(old[1])} if old else {}
    changed=sorted([{'name':x['key'],'delta':round(x['risk']-before[x['key']],1)} for x in current if x['key'] in before],key=lambda x:abs(x['delta']),reverse=True)[:8]
    return {'risk':risk,'delta':round(risk-old[0],1) if old else None,'history':[{'at':r[0],'risk':r[1],'files':r[2]} for r in reversed(rows)],'changed':changed}

def scan_project(payload):
    started = perf_counter()
    if not isinstance(payload, dict):
        raise ValueError("Submit an object containing files or pasted code.")
    project = payload.get("project", "My project")
    if not isinstance(project, str):
        raise ValueError("Project name must be text.")
    project = re.sub(r"[^\w .-]", "_", project).strip()[:80] or "My project"
    items = payload.get("files")
    if items is None and isinstance(payload.get("code"), str):
        items = [{"name": "pasted_code.py", "code": payload["code"]}]
    if not isinstance(items, list) or len(items) > MAX_FILES:
        raise ValueError(f"Submit between 1 and {MAX_FILES} source files.")
    declared_skips = payload.get("skipped_files", [])
    if not isinstance(declared_skips, list) or len(declared_skips) > 10_000:
        raise ValueError("Invalid skipped file list.")
    skipped = [{"name": x["name"][:1024], "reason": x["reason"][:240]} for x in declared_skips
               if isinstance(x, dict) and isinstance(x.get("name"), str) and isinstance(x.get("reason"), str)]
    uploaded = payload.get("uploaded_count", len(items) + len(skipped))
    if type(uploaded) is not int or uploaded < 0:
        raise ValueError("Invalid uploaded file count.")
    files, seen, accepted = [], set(), []
    total_size = total_lines = 0
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            skipped.append({"name": "Unknown file", "reason": "Invalid file record"})
            continue
        name = item["name"].replace("\\", "/")
        path = PurePosixPath(name)
        code = item.get("code")
        if path.is_absolute() or ".." in path.parts or re.match(r"^[A-Za-z]:", name) or not name or len(name) > 1024 or any(ord(c) < 32 for c in name):
            reason = "Invalid relative path"
        elif path.suffix.lower() not in (".py", ".java"):
            reason = "Unsupported file type"
        elif not isinstance(code, str) or "\x00" in code:
            reason = "Expected a text source file"
        elif str(path) in seen:
            reason = "Duplicate relative path"
        else:
            total_size += len(code.encode("utf-8"))
            if total_size > MAX_SOURCE_BYTES:
                raise ValueError("Combined source exceeds 2 MB. Select a smaller group of files.")
            total_lines += len(physical_lines(code))
            if total_lines > 100_000:
                raise ValueError("Selection exceeds 100,000 physical lines. Split it into smaller scans.")
            seen.add(str(path))
            accepted.append((str(path), code))
            continue
        skipped.append({"name": name[:1024], "reason": reason})
    result_items = 0
    for name, code in accepted:
        try:
            result = analyze(name, code)
            result_items += len(result["alerts"]) + len(result["functions"])
            if result_items > 10_000:
                raise ValueError("This result exceeds 10,000 functions and findings. Scan smaller sections.")
            files.append(result)
        except (RecursionError, OverflowError):
            skipped.append({"name": name, "reason": "Source nesting exceeds the parser limit"})

    files.sort(key=lambda f: (-f["risk"], f["name"]))
    functions = sorted((dict(fn, file=f["name"]) for f in files for fn in f["functions"]),
                       key=lambda fn: -fn["risk"])
    findings = []
    for f in files:
        owners = {id(a): fn for fn in sorted(f["functions"], key=lambda fn: -fn["lines"])
                  for a in fn["findings"]}
        for alert in f["alerts"]:
            line = alert["line"]
            owner = owners.get(id(alert), {})
            findings.append(dict(alert, file=f["name"], function=owner.get("name", ""),
                                 scope=owner.get("scope", owner.get("name", "")),
                                 original="\n".join(f["source_lines"][line-1:alert.get("end_line", line)]),
                                 risk=owner.get("risk", f["risk"])))
    findings.sort(key=lambda a: (SEVERITIES.index(a["display_severity"]), -a["risk"], a["file"], a["line"]))
    languages = Counter(f["language"] for f in files)
    severity = Counter(a["display_severity"] for a in findings)
    hist = ({"risk": round(sum(f["risk"] for f in files)/len(files), 1) if files else None, "delta": None,
             "history": [], "changed": []} if IS_CLOUD else history(project, files))
    summary = dict(files=len(files), submitted=len(items), skipped=len(skipped), functions=len(functions),
                   classes=sum(f["classes_count"] for f in files), nonblank_lines=sum(f["loc"] for f in files),
                   physical_lines=sum(len(f["source_lines"]) for f in files), findings=len(findings),
                   high_priority_functions=sum(fn["risk"] >= 60 for fn in functions),
                   imports=sum(len(f["imports"]) for f in files), python_files=languages["Python"],
                   java_files=languages["Java"], languages={k: languages[k] for k in ("Python", "Java")},
                   severity={k: severity[k] for k in SEVERITIES}, duration_ms=round((perf_counter()-started)*1000))
    submitted = max(uploaded, len(files) + len(skipped))
    elapsed = summary["duration_ms"] / 1000
    upload_summary = dict(uploaded_files=submitted, analyzed_files=len(files), skipped_files=submitted-len(files))
    levels = Counter(a["severity"] for a in findings)
    summary.update(upload_summary, submitted=submitted, skipped=upload_summary["skipped_files"],
                   potential_defects=sum(a["kind"]=="potential_defect" for a in findings),
                   improvement_suggestions=sum(a["kind"]=="improvement_suggestion" for a in findings),
                   severity_distribution={k: levels[k] for k in ("high","medium","low")},
                   files_without_detected_issues=sum(not f["alerts"] for f in files),
                   analysis_duration_seconds=elapsed)
    return dict(project=project, completed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                summary=summary, upload_summary=upload_summary, skipped_files=skipped,
                analysis_duration_seconds=elapsed, files=files, functions=functions, priority=functions[:10],
                findings=findings, skipped=skipped, history_data=hist, cloud_mode=IS_CLOUD,
                note="Scores rank review effort. Python ML rankings are experimental. Java uses static checks.")


ASSETS = {"results.js":"application/javascript", "results.css":"text/css", "manifest.webmanifest": "application/manifest+json", "service-worker.js": "application/javascript",
          "icon.svg": "image/svg+xml", "app.js": "application/javascript", "app.css": "text/css"}


class App(BaseHTTPRequestHandler):
    def respond(self, status, content, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store" if mime == "application/json" else "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def sendj(self, status, obj):
        self.respond(status, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/healthz":
            self.respond(200, b"ok", "text/plain")
        elif path == "/":
            page = (ROOT/"index.html").read_bytes()
            self.respond(200, page.replace(b'__SCAN_MODE__', b'hosted' if IS_CLOUD else b'local'), "text/html")
        elif path[1:] in ASSETS:
            self.respond(200, (ROOT/path[1:]).read_bytes(), ASSETS[path[1:]])
        else:
            self.send_error(404)

    def do_POST(self):
        if urlparse(self.path).path != "/analyze":
            self.sendj(404, {"error": "Unknown endpoint."})
            return
        if self.headers.get_content_type() != "application/json":
            self.sendj(415, {"error": "Submit a JSON request."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_BYTES:
                self.sendj(413 if length > MAX_REQUEST_BYTES else 400, {"error": "Invalid request size."})
                return
            payload = json.loads(self.rfile.read(length))
            result = scan_project(payload)
        except (ValueError, RecursionError) as exc:
            # Return validation details only for our own request errors. Parser messages can include input.
            message = str(exc) if type(exc) is ValueError else "Invalid JSON or text encoding."
            self.sendj(400, {"error": message})
            return
        except Exception:
            self.sendj(500, {"error": "Analysis could not finish. Try a smaller selection or check the server setup."})
            return
        self.sendj(200, result)

    def log_message(self, fmt, *args):
        pass  # Source, names and submitted metadata stay out of request logs.


if __name__ == "__main__":
    host = "0.0.0.0" if IS_CLOUD else "127.0.0.1"
    port = int(os.environ.get("PORT", "8000"))
    print(f"CodeGuard: http://{host}:{port}  (Ctrl+C stops it)")
    ThreadingHTTPServer((host, port), App).serve_forever()
