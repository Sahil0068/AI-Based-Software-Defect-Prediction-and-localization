"""Local CodeGuard server. Put this beside index.html in the project root."""
import ast, json, os, re, sqlite3, textwrap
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

def bugsinpy_ml_score(features, code):
    """Return an uncalibrated, BugsInPy-trained function-ranking score (0-100)."""
    global _bugspy_model
    if not BUGSPY_MODEL_PATH.exists():
        return None
    try:
        import joblib
        import numpy as np
        from scipy.sparse import csr_matrix, hstack
        if _bugspy_model is None:
            _bugspy_model = joblib.load(BUGSPY_MODEL_PATH)
        bundle = _bugspy_model
        vector = bundle["vectorizer"].transform([code or ""])
        numeric = np.asarray([[features[key] for key in bundle["numeric_features"]]], dtype=np.float32)
        numeric = csr_matrix(bundle["scaler"].transform(numeric))
        matrix = hstack([vector, numeric], format="csr")
        return round(float(bundle["model"].predict_proba(matrix)[0, 1]) * 100, 1)
    except Exception:
        return None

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
    return {'name':name,'language':'Python','risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','loc':sum(bool(x.strip()) for x in lines),'functions_count':len(funcs),'classes_count':classes,'imports':imports,'functions':sorted(funcs,key=lambda x:x['risk'],reverse=True),'alerts':sorted(alerts,key=lambda x:x['line']),'syntax_error':syntax,'source_lines':lines}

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

def analyze(name,source):
    return analyze_java(name,source) if Path(name).suffix.lower()=='.java' else analyze_python(name,source)

def history(project,files):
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
            b=(ROOT/'index.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8')
        elif path in ('/manifest.webmanifest','/service-worker.js','/icon.svg'):
            types={'/manifest.webmanifest':'application/manifest+json; charset=utf-8','/service-worker.js':'application/javascript; charset=utf-8','/icon.svg':'image/svg+xml'}
            b=(ROOT/path.lstrip('/')).read_bytes(); self.send_response(200); self.send_header('Content-Type',types[path])
            if path=='/service-worker.js':self.send_header('Cache-Control','no-cache')
        else:self.send_error(404); return
        self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        if urlparse(self.path).path!='/analyze':self.send_error(404); return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length>2_000_000:raise ValueError('Selected source is over 2 MB.')
            data=json.loads(self.rfile.read(length)); project=re.sub(r'[^\w .-]','_',str(data.get('project','My project'))).strip()[:80] or 'My project'
            items=data.get('files') or [{'name':'pasted_code.py','code':data.get('code','')}]
            if len(items)>60:raise ValueError('Choose no more than 60 Python or Java files.')
            files=[]; total=0
            for item in items:
                name=str(item.get('name','source.py')).replace('\\','/'); p=PurePosixPath(name); code=item.get('code','')
                if p.is_absolute() or '..' in p.parts or p.suffix.lower() not in ('.py','.java') or not isinstance(code,str):continue
                total+=len(code.encode())
                if total>2_000_000:raise ValueError('Combined source files exceed 2 MB.')
                files.append(analyze(str(p),code))
            if not files:raise ValueError('Select at least one Python (.py) or Java (.java) file.')
            files.sort(key=lambda x:x['risk'],reverse=True)
            hist=({'risk':round(sum(f['risk'] for f in files)/len(files),1),'delta':None,'history':[],'changed':[]} if IS_CLOUD else history(project,files))
            funcs=sorted([{'file':f['name'],**fn} for f in files for fn in f['functions']],key=lambda x:x['risk'],reverse=True)
            findings=[]
            for f in files:
                for a in f['alerts']:
                    fn=next((x for x in f['functions'] if x['line']<=a['line']<=x['end_line']),None)
                    findings.append({'file':f['name'],**a,'risk':fn['risk'] if fn else f['risk']})
            python_files=sum(f['language']=='Python' for f in files); java_files=sum(f['language']=='Java' for f in files)
            summary={'files':len(files),'functions':len(funcs),'classes':sum(f['classes_count'] for f in files),'nonblank_lines':sum(f['loc'] for f in files),'findings':len(findings),'high_priority_functions':sum(x['risk']>=60 for x in funcs),'imports':sum(len(f['imports']) for f in files),'python_files':python_files,'java_files':java_files,'languages':{'Python':python_files,'Java':java_files}}
            privacy='Hosted CodeGuard receives the submitted code for analysis; source files are not saved, and scan history is disabled.' if IS_CLOUD else 'Code is analyzed on this computer.'
            self.sendj(200,{'project':project,'summary':summary,'files':files,'functions':funcs,'priority':funcs[:10],'findings':sorted(findings,key=lambda x:x['risk'],reverse=True)[:25],'history_data':hist,'cloud_mode':IS_CLOUD,'note':privacy+' Scores are transparent code-structure review priorities, not calibrated defect probabilities. Java analysis uses lightweight source-pattern and structure checks, not a Java compiler or the Python-trained ML model. The BugsInPy pilot is preliminary and uses fix-associated locations as proxies.'})
        except (ValueError,json.JSONDecodeError) as e:self.sendj(400,{'error':str(e)})
    def log_message(self,fmt,*args):print('[CodeGuard] '+fmt%args)

if __name__=='__main__':
    host='0.0.0.0' if IS_CLOUD else '127.0.0.1'
    port=int(os.environ.get('PORT','8000'))
    print(f'CodeGuard: http://{host}:{port}  (Ctrl+C stops it)')
    ThreadingHTTPServer((host,port),App).serve_forever()

