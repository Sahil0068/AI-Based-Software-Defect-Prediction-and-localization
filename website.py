"""Local CodeGuard server. Put this beside index.html in the project root."""
from review_patterns import local_review
import ast, json, os, re, sqlite3, textwrap, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parent
MODEL_PATH=ROOT/'dataset'/'QuixBugs-master'/'line_localization_model.joblib'
BUGSPY_MODEL_PATH=ROOT/'dataset'/'benchmarks'/'bugsinpy_function_model.joblib'
DB=ROOT/'data'/'risk_history.db'
IS_CLOUD=os.environ.get('CODEGUARD_CLOUD')=='1'
_model=None
_bugspy_model=None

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
    def visit_ExceptHandler(self,n):self.cyclo+=1; self.branch(n)
    def visit_IfExp(self,n):self.cyclo+=1; self.generic_visit(n)
    def visit_BoolOp(self,n):self.cyclo+=max(len(n.values)-1,0); self.generic_visit(n)

class Checks(ast.NodeVisitor):
    def __init__(self,root=None):self.root=root; self.items=[]
    def add(self,n,msg,next_step,example=''):
        self.items.append({'line':getattr(n,'lineno',1),'message':msg,'next_step':next_step,'example':example})
    def visit_FunctionDef(self,n):
        if n is self.root:
            for default in n.args.defaults+n.args.kw_defaults:
                if isinstance(default,(ast.List,ast.Dict,ast.Set)):
                    self.add(default,'This mutable default object is reused across function calls. Changes from one call can affect later calls.','Use None as the default, then create a fresh list, dictionary or set inside the function.',f'def {n.name}(..., value=None):\n    if value is None:\n        value = []  # create a fresh object')
            for x in n.body:self.visit(x)
    visit_AsyncFunctionDef=visit_FunctionDef
    def visit_ExceptHandler(self,n):
        if n.type is None:self.add(n,'Bare except catches nearly every error, including errors this code may not be able to recover from.','Catch the specific exception types that this code expects. Check the called function or library documentation to choose them.')
        self.generic_visit(n)
    def visit_Call(self,n):
        if isinstance(n.func,ast.Name) and n.func.id in ('eval','exec'):self.add(n,'This executes text as Python code. Untrusted text can run harmful commands.','Avoid eval/exec for ordinary input. Use a data parser such as json.loads when the input is JSON.')
        self.generic_visit(n)
    def visit_Compare(self,n):
        if any(isinstance(x,(ast.Eq,ast.NotEq)) for x in n.ops) and any(isinstance(x,ast.Constant) and x.value is None for x in [n.left,*n.comparators]):self.add(n,'This compares a value to None with == or !=. Python recommends identity checks here.','Change == None to is None, or != None to is not None.')
        self.generic_visit(n)

def score(cyclo,nesting,size,params,warnings):
    parts={'Control-flow complexity':min(max(cyclo-1,0)/9,1)*25,'Nesting depth':min(nesting/4,1)*20,'Function size':min(size/80,1)*15,'Parameter count':min(params/8,1)*10,'Flagged patterns':min(warnings/3,1)*30}
    parts={k:round(v,1) for k,v in parts.items()}; return round(sum(parts.values()),1),parts

BUGSPY_FEATURES = ["nonblank_lines", "complexity", "nesting", "parameter_count", "finding_count", "branch_count", "loop_count", "call_count", "return_count", "operator_count", "avg_line_length", "comment_ratio"]

def bugsinpy_features(source, complexity, nesting, parameter_count, finding_count):
    """Build the same documented function metrics used by the BugsInPy pilot."""
    lines = source.splitlines()
    try:
        nodes = list(ast.walk(ast.parse(source or "\n")))
    except SyntaxError:
        nodes = []
    branches = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.Match) if hasattr(ast, "Match") else (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)
    loops = (ast.For, ast.AsyncFor, ast.While)
    return {
        "nonblank_lines": sum(bool(line.strip()) for line in lines),
        "complexity": complexity,
        "nesting": nesting,
        "parameter_count": parameter_count,
        "finding_count": finding_count,
        "branch_count": sum(isinstance(node, branches) for node in nodes),
        "loop_count": sum(isinstance(node, loops) for node in nodes),
        "call_count": sum(isinstance(node, ast.Call) for node in nodes),
        "return_count": sum(isinstance(node, ast.Return) for node in nodes),
        "operator_count": len(re.findall(r"[=+\-*/%<>!]", source)),
        "avg_line_length": round(sum(len(line) for line in lines) / max(len(lines), 1), 3),
        "comment_ratio": round(sum(line.lstrip().startswith("#") for line in lines) / max(len(lines), 1), 4),
    }

def bugsinpy_ml_score(features, source=""):
    """Return the pilot model's uncalibrated ranking score when its artifact exists."""
    global _bugspy_model
    if not BUGSPY_MODEL_PATH.exists():
        return None
    try:
        import joblib
        import pandas as pd
        if _bugspy_model is None:
            _bugspy_model = joblib.load(BUGSPY_MODEL_PATH)
        frame = pd.DataFrame([{name: features.get(name, 0) for name in BUGSPY_FEATURES}], columns=BUGSPY_FEATURES)
        return round(float(_bugspy_model.predict_proba(frame)[0][1]) * 100, 1)
    except Exception:
        return None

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

def ml_values(lines):
    """Return QuixBugs model scores separately from the transparent heuristic."""
    global _model
    if not MODEL_PATH.exists(): return []
    try:
        import joblib
        import pandas as pd
        if _model is None:_model=joblib.load(MODEL_PATH)
        s=pd.Series(lines,dtype="string").fillna("")
        frame=pd.DataFrame({"code":s})
        frame["line_length"]=s.str.len()
        frame["indentation"]=s.str.len()-s.str.lstrip().str.len()
        frame["operator_count"]=s.str.count(r"[=+\-*/%<>!]")
        frame["has_control_keyword"]=s.str.contains(r"\b(?:if|elif|else|for|while|try|except)\b",regex=True).astype(int)
        frame["has_return"]=s.str.contains(r"\breturn\b",regex=True).astype(int)
        return [round(float(v)*100,1) for v in _model.predict_proba(frame)[:,1]]
    except Exception:return []

def analyze_python(name,source):
    lines=source.splitlines(); funcs=[]; alerts=[]; tree=None; syntax=None; ml=ml_values(lines)
    try:tree=ast.parse(source or '\n',filename=name)
    except SyntaxError as e:syntax={'line':e.lineno or 1,'message':e.msg}; alerts.append({'line':e.lineno or 1,'message':'Python cannot parse this line: '+e.msg,'next_step':'Check the indicated line and the line immediately before it for missing colons, brackets, quotes or indentation.'})
    if tree:
        for n in ast.walk(tree):
            if not isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)):continue
            flow=Flow(n); flow.visit(n); checks=Checks(n); checks.visit(n)
            checks.items.extend(local_review(n,lines))
            start=n.lineno; end=getattr(n,'end_lineno',start); count=end-start+1
            args=n.args; params=len(args.posonlyargs+args.args+args.kwonlyargs)
            risk,factors=score(flow.cyclo,flow.maxdepth,count,params,len(checks.items))
            window=ml[start-1:end]; best=window.index(max(window))+start if window else None
            model_features=bugsinpy_features('\n'.join(lines[start-1:end]),flow.cyclo,flow.maxdepth,params,len(checks.items)); bugspy_score=bugsinpy_ml_score(model_features,'\n'.join(lines[start-1:end]))
            funcs.append({'name':n.name,'line':start,'end_line':end,'lines':count,'complexity':flow.cyclo,'nesting':flow.maxdepth,'params':params,'bugs_inpy_ml_score':bugspy_score,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','factors':factors,'findings':checks.items,'experimental_ml':max(window) if window else None,'ml_line':best})
            alerts.extend(checks.items)
        for i,line in enumerate(lines,1):
            if re.search(r'\bwhile\s+True\s*:',line):alerts.append({'line':i,'message':'This loop has no visible condition that makes it stop.','next_step':'Confirm that every relevant path reaches a break/return, or use a condition that becomes false.'})
    if funcs:
        avg=sum(f['risk']*f['lines'] for f in funcs)/sum(f['lines'] for f in funcs)
        risk=round(.65*max(f['risk'] for f in funcs)+.35*avg,1)
    else:risk=score(1,0,sum(bool(x.strip()) for x in lines),0,len(alerts))[0]
    nodes=list(ast.walk(tree)) if tree else []
    classes=sum(isinstance(n,ast.ClassDef) for n in nodes)
    imports=sorted(({a.name for n in nodes if isinstance(n,ast.Import) for a in n.names}|{n.module or '' for n in nodes if isinstance(n,ast.ImportFrom)})-{''})
    practices=[{'line':node.lineno,'message':'The with statement calls the context manager exit method when the block finishes, including on exceptions.'} for node in nodes if isinstance(node,ast.With)]
    return {'practices':practices,'name':name,'language':'Python','risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','loc':sum(bool(x.strip()) for x in lines),'functions_count':len(funcs),'classes_count':classes,'imports':imports,'functions':sorted(funcs,key=lambda x:x['risk'],reverse=True),'alerts':sorted(alerts,key=lambda x:x['line']),'syntax_error':syntax,'source_lines':lines}

def java_mask(source):
    """Blank Java comments and literals while preserving offsets and line numbers."""
    pattern=r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
    return re.sub(pattern,lambda m:re.sub(r'[^\n]',' ',m.group(0)),source)

def java_block_end(mask,open_brace):
    depth=0
    for i in range(open_brace,len(mask)):
        if mask[i]=='{':depth+=1
        elif mask[i]=='}':
            depth-=1
            if depth==0:return i
    return len(mask)-1

def analyze_java(name,source):
    lines=source.splitlines(); mask=java_mask(source); funcs=[]; alerts=[]
    # This lightweight scanner recognizes ordinary Java method declarations. It does not compile Java.
    method_re=re.compile(r'(?m)^[ \t]*(?:(?:public|protected|private|static|final|abstract|synchronized|native|strictfp|default)\s+)*(?:<[^>\n]+>\s+)?(?:[\w$?.,<>\[\]]+\s+)+([A-Za-z_$][\w$]*)\s*\(([^;{}]*)\)\s*(?:throws\s+[\w$., ]+)?\s*\{')
    class_re=re.compile(r'\b(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)')
    class_count=len(class_re.findall(mask))
    imports=sorted(set(re.findall(r'(?m)^\s*import\s+(?:static\s+)?([\w.*]+)\s*;',mask)))

    # Java string equality uses equals(), not ==. Match literal comparisons on their source line.
    for number,line in enumerate(lines,1):
        clean=re.sub(r'//.*$','',line).strip()
        if re.search(r'(?:\b[A-Za-z_$][\w$]*\s*==\s*"|"[^"\n]*"\s*==\s*[A-Za-z_$])',clean):
            alerts.append({'line':number,'message':'This appears to compare Java strings with ==, which checks whether they are the same object rather than whether their text matches.','next_step':'Use equals() for a null-safe comparison, for example expected.equals(actual), or Objects.equals(a, b) when either value may be null.','example':'if ("ready".equals(status)) { /* ... */ }'})
        if re.search(r'\bcatch\s*\(\s*(?:Exception|Throwable)\b',clean):
            alerts.append({'line':number,'message':'This catches a very broad exception type, which can hide errors the code may not be able to recover from.','next_step':'Catch the specific exception types this code can handle, and allow unexpected failures to be reported.'})
        if re.search(r'\bSystem\.(?:out|err)\.print(?:ln)?\s*\(',clean):
            alerts.append({'line':number,'message':'Direct console output may be leftover debugging or may bypass the project logging system.','next_step':'Check whether this output is intended. Use the project logger for application diagnostics.'})
        if re.search(r'\bcatch\s*\([^)]*\)\s*\{\s*\}',clean):
            alerts.append({'line':number,'message':'This catch block appears to ignore an exception. The failure may go unnoticed.','next_step':'Handle the error, add useful logging, or document why it is safe to ignore.'})

    for match in method_re.finditer(mask):
        start_pos=match.start(); open_brace=match.end()-1; end_pos=java_block_end(mask,open_brace)
        start=mask.count('\n',0,start_pos)+1; end=mask.count('\n',0,end_pos)+1
        body=mask[open_brace+1:end_pos]
        body_lines=lines[start-1:end] if lines else []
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
        funcs.append({'name':match.group(1),'line':start,'end_line':end,'lines':max(end-start+1,1),'complexity':complexity,'nesting':maximum,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','factors':factors,'findings':method_alerts,'experimental_ml':None,'ml_line':None})

    if funcs:
        avg=sum(f['risk']*f['lines'] for f in funcs)/sum(f['lines'] for f in funcs)
        risk=round(.65*max(f['risk'] for f in funcs)+.35*avg,1)
    else:risk=score(1,0,sum(bool(line.strip()) for line in lines),0,len(alerts))[0]
    return {'name':name,'language':'Java','risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','loc':sum(bool(line.strip()) for line in lines),'functions_count':len(funcs),'classes_count':class_count,'imports':imports,'functions':sorted(funcs,key=lambda x:x['risk'],reverse=True),'alerts':sorted(alerts,key=lambda x:x['line']),'syntax_error':None,'source_lines':lines}

def finding_metadata(alert, language):
    """Classify only the patterns explicitly recognized by the static checks."""
    message = alert.get('message', '')
    if 'replacement' in alert:
        return {'confidence':None,'source':'static_analysis'}
    lower = message.lower()
    if 'cannot parse this line' in lower:
        return {'title':'Python syntax error','category':'Correctness','severity':'high','kind':'potential_defect','cause':'The Python parser could not read the source at or immediately before the reported line.','condition':'This finding applies whenever Python tries to import or run this file.','consequence':'Python will not run this file until the syntax error is fixed.','benefit':'Correcting the syntax lets Python parse the file so it can run and be tested.','tradeoff':'A syntax-only correction can expose additional errors that Python could not reach before.','confidence':None,'source':'static_analysis'}
    if 'executes text as python code' in lower:
        return {'title':'Dynamic code execution','category':'Security','severity':'high','kind':'potential_defect','cause':'eval() or exec() treats a string as executable Python source.','condition':'The security risk depends on whether user-controlled or otherwise untrusted text can reach this call.','consequence':'If untrusted text reaches this call, it could execute commands as part of the program.','benefit':'Parsing input as data avoids executing it as code.','tradeoff':'Replacing dynamic execution may require a defined input format and can change how flexible inputs are handled.','confidence':None,'source':'static_analysis'}
    if 'mutable default' in lower:
        return {'title':'Mutable default argument','category':'Reliability','severity':'medium','kind':'potential_defect','cause':'Python creates a default list, dictionary or set once when the function is defined, then reuses that object.','condition':'This matters when a call omits the argument and the function or its caller mutates the shared object.','consequence':'Later calls may see data left by earlier calls, causing unexpected results.','benefit':'Creating a fresh object per call prevents state from leaking between calls.','tradeoff':'Callers that intentionally relied on shared default state must pass and manage that state explicitly.','confidence':None,'source':'static_analysis'}
    if 'compares a value to none' in lower or 'java strings with ==' in lower:
        return {'title':'Value comparison may be incorrect','category':'Correctness','severity':'medium' if language=='Java' else 'low','kind':'improvement_suggestion','cause':'This comparison operator may check identity or use a style that differs from the language-recommended value check.','condition':'The impact depends on the compared values and the behavior the author intended.','consequence':'The condition may be false or true in cases that do not match the intended value comparison.','benefit':'Using the language-appropriate comparison makes the check match its intended meaning.','tradeoff':'Confirm the desired identity-versus-value behavior before changing the operator.','confidence':None,'source':'static_analysis'}
    if 'bare except' in lower or 'broad exception' in lower or 'broad exception type' in lower:
        return {'title':'Exception handler is too broad','category':'Reliability','severity':'medium','kind':'improvement_suggestion','cause':'The handler catches a wide range of exceptions instead of naming the failures the code can recover from.','condition':'This matters when an unrelated programming or system error occurs inside the protected block.','consequence':'Unexpected failures may be caught or hidden, making a real problem harder to find.','benefit':'Handling only expected exceptions keeps unrelated failures visible.','tradeoff':'Choosing exception types requires checking what the called code can raise; a narrower handler may let new failures propagate.','confidence':None,'source':'static_analysis'}
    if 'ignore an exception' in lower or 'ignores an exception' in lower:
        return {'title':'Exception is ignored','category':'Reliability','severity':'high','kind':'potential_defect','cause':'The exception handler has no visible statement that handles or records the caught failure.','condition':'This matters when the protected operation actually fails and later code assumes it succeeded.','consequence':'The program may continue without noticing that an operation failed.','benefit':'Handling or recording the failure makes the outcome easier to understand and recover from.','tradeoff':'Logging or re-raising changes observable behavior; choose based on the caller’s recovery path.','confidence':None,'source':'static_analysis'}
    if 'loop has no visible condition' in lower:
        return {'title':'Loop has no visible stop condition','category':'Reliability','severity':'medium','kind':'potential_defect','cause':'The source uses while True, so termination is not expressed in the loop condition.','condition':'This is a concern only if every execution path can fail to reach a break or return.','consequence':'If no reachable break or return occurs, the loop may not finish.','benefit':'A clear termination condition helps the loop finish when intended.','tradeoff':'Some event loops intentionally run forever; verify their shutdown and exit paths instead of replacing them blindly.','confidence':None,'source':'static_analysis'}
    if 'direct console output' in lower:
        return {'title':'Direct console output','category':'Maintainability','severity':'low','kind':'improvement_suggestion','cause':'The code writes directly to standard output or error.','condition':'This may matter in applications that use a logging system, capture console output, or should not reveal diagnostics to end users.','consequence':'Debug output may clutter the console or bypass application logging controls.','benefit':'Using the project logger makes diagnostic output easier to manage.','tradeoff':'Console output can be intentional for command-line tools; retain it when it is part of the documented interface.','confidence':None,'source':'static_analysis'}
    return {'title':'Review pattern','category':'General review','severity':'medium','kind':'improvement_suggestion','cause':'The current lightweight rule recognized a source pattern but cannot infer the full project context.','condition':'Confirm whether this pattern is reachable and whether its behavior violates a requirement.','consequence':'The analyzer cannot determine a specific consequence; verify this pattern in context.','benefit':'Checking the case and adding a targeted test helps confirm the intended behavior.','tradeoff':'A change based only on this review signal may be unnecessary or alter intended behavior.','confidence':None,'source':'static_analysis'}


def analyze(name,source):
    return analyze_java(name,source) if Path(name).suffix.lower()=='.java' else analyze_python(name,source)

def history(project,files):
    if not files:return {'risk':None,'delta':None,'history':[],'changed':[]}
    risk=round(sum(f['risk'] for f in files)/len(files),1)
    current=[{'key':f['name']+'::'+x['name'],'risk':x['risk']} for f in files for x in f['functions']]
    DB.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(DB) as c:
        c.execute('CREATE TABLE IF NOT EXISTS scans(id INTEGER PRIMARY KEY,project TEXT,at TEXT DEFAULT CURRENT_TIMESTAMP,risk REAL,files INTEGER,summary TEXT)')
        old=c.execute('SELECT risk,summary FROM scans WHERE project=? ORDER BY id DESC LIMIT 1',(project,)).fetchone()
        c.execute('INSERT INTO scans(project,risk,files,summary) VALUES(?,?,?,?)',(project,risk,len(files),json.dumps(current)))
        rows=c.execute('SELECT at,risk,files FROM scans WHERE project=? ORDER BY id DESC LIMIT 12',(project,)).fetchall()
    before={x['key']:x['risk'] for x in json.loads(old[1])} if old else {}
    changed=sorted([{'name':x['key'],'delta':round(x['risk']-before[x['key']],1)} for x in current if x['key'] in before],key=lambda x:abs(x['delta']),reverse=True)[:8]
    return {'risk':risk,'delta':round(risk-old[0],1) if old else None,'history':[{'at':r[0],'risk':r[1],'files':r[2]} for r in reversed(rows)],'changed':changed}

class App(BaseHTTPRequestHandler):
    def sendj(self,status,obj):
        b=json.dumps(obj).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/healthz':
            b=b'ok'; self.send_response(200); self.send_header('Content-Type','text/plain; charset=utf-8')
        elif path=='/':
            b=(ROOT/'index.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-cache')
        elif path in ('/results.js','/results.css'):
            b=(ROOT/path[1:]).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type','text/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8')
            self.send_header('Cache-Control','no-cache')
        elif path in ('/manifest.webmanifest','/service-worker.js','/icon.svg'):
            types={'/manifest.webmanifest':'application/manifest+json; charset=utf-8','/service-worker.js':'application/javascript; charset=utf-8','/icon.svg':'image/svg+xml'}
            b=(ROOT/path.lstrip('/')).read_bytes(); self.send_response(200); self.send_header('Content-Type',types[path])
            if path=='/service-worker.js':self.send_header('Cache-Control','no-cache')
        else:self.send_error(404); return
        self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        if urlparse(self.path).path!='/analyze':self.send_error(404); return
        try:
            scan_started=time.perf_counter()
            length=int(self.headers.get('Content-Length','0'))
            if length>2_000_000:raise ValueError('Selected source is over 2 MB.')
            data=json.loads(self.rfile.read(length)); project=re.sub(r'[^\w .-]','_',str(data.get('project','My project'))).strip()[:80] or 'My project'
            items=data.get('files')
            if items is None:items=[{'name':'pasted_code.py','code':data.get('code','')}]
            if not isinstance(items,list) or len(items)>60:raise ValueError('Choose no more than 60 supported source files.')
            uploaded_count=max(int(data.get('uploaded_count',len(items))),len(items))
            skipped=[x for x in data.get('skipped_files',[]) if isinstance(x,dict)]
            files=[]; total=0
            for item in items:
                if not isinstance(item,dict):
                    skipped.append({'name':'Unknown file','reason':'Invalid file record.'});continue
                name=str(item.get('name','source.py')).replace('\\','/'); p=PurePosixPath(name); code=item.get('code','')
                if p.is_absolute() or '..' in p.parts or p.suffix.lower() not in ('.py','.java') or not isinstance(code,str):
                    skipped.append({'name':name,'reason':'Unsupported file type or invalid project path.'});continue
                total+=len(code.encode())
                if total>2_000_000:raise ValueError('Combined source files exceed 2 MB.')
                try:files.append(analyze(str(p),code))
                except Exception as e:skipped.append({'name':name,'reason':'Analysis could not process this file: '+str(e)[:180]})
            files.sort(key=lambda x:x['risk'],reverse=True)
            hist=({'risk':round(sum(f['risk'] for f in files)/len(files),1) if files else None,'delta':None,'history':[],'changed':[]} if IS_CLOUD else history(project,files))
            funcs=sorted([{'file':f['name'],**fn} for f in files for fn in f['functions']],key=lambda x:x['risk'],reverse=True)
            findings=[]
            for f in files:
                for a in f['alerts']:
                    fn=next((x for x in f['functions'] if x['line']<=a['line']<=x['end_line']),None)
                    findings.append({'file':f['name'],**a,**finding_metadata(a,f['language']),'function':fn['name'] if fn else None,'risk':fn['risk'] if fn else f['risk']})
            python_files=sum(f['language']=='Python' for f in files); java_files=sum(f['language']=='Java' for f in files)
            severity={level:sum(item['severity']==level for item in findings) for level in ('high','medium','low')}
            skipped_count=max(len(skipped),uploaded_count-len(files))
            uploaded_count=max(uploaded_count,len(files)+skipped_count)
            elapsed=round(time.perf_counter()-scan_started,3)
            summary={'files':len(files),'uploaded_files':uploaded_count,'analyzed_files':len(files),'skipped_files':skipped_count,'functions':len(funcs),'classes':sum(f['classes_count'] for f in files),'nonblank_lines':sum(f['loc'] for f in files),'findings':len(findings),'potential_defects':sum(item['kind']=='potential_defect' for item in findings),'improvement_suggestions':sum(item['kind']=='improvement_suggestion' for item in findings),'files_without_detected_issues':sum(not f['alerts'] for f in files),'severity_distribution':severity,'analysis_duration_seconds':elapsed,'high_priority_functions':sum(x['risk']>=60 for x in funcs),'imports':sum(len(f['imports']) for f in files),'python_files':python_files,'java_files':java_files,'languages':{'Python':python_files,'Java':java_files}}
            privacy='Hosted CodeGuard receives the submitted code for analysis; source files are not saved, and scan history is disabled.' if IS_CLOUD else 'Code is analyzed on this computer.'
            note=privacy+' Static findings are rule-based review signals, not proof of a defect. No prediction probability is available for these findings. Java checks use lightweight source structure and patterns; they do not compile Java. The BugsInPy pilot is preliminary and uses fix-associated locations as proxies.'
            self.sendj(200,{'project':project,'summary':summary,'upload_summary':{'uploaded_files':uploaded_count,'analyzed_files':len(files),'skipped_files':skipped_count},'skipped_files':skipped,'analysis_duration_seconds':elapsed,'files':files,'functions':funcs,'priority':funcs[:10],'findings':sorted(findings,key=lambda x:(-x['risk'],x['file'],x['line'])),'history_data':hist,'cloud_mode':IS_CLOUD,'note':note})
        except (ValueError,json.JSONDecodeError) as e:self.sendj(400,{'error':str(e)})
    def log_message(self,fmt,*args):print('[CodeGuard] '+fmt%args)

if __name__=='__main__':
    host='0.0.0.0' if IS_CLOUD else '127.0.0.1'
    port=int(os.environ.get('PORT','8000'))
    print(f'CodeGuard: http://{host}:{port}  (Ctrl+C stops it)')
    ThreadingHTTPServer((host,port),App).serve_forever()


