"""Local CodeGuard server. Put this beside index.html in the project root."""
import ast, json, re, sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parent
MODEL_PATH=ROOT/'dataset'/'QuixBugs-master'/'line_localization_model.joblib'
DB=ROOT/'data'/'risk_history.db'
_model=None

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

def ml_values(lines):
    """Return QuixBugs model scores separately from the transparent heuristic."""
    global _model
    if not MODEL_PATH.exists(): return []
    try:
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

def analyze(name,source):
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
            funcs.append({'name':n.name,'line':start,'end_line':end,'lines':count,'complexity':flow.cyclo,'nesting':flow.maxdepth,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','factors':factors,'findings':checks.items,'experimental_ml':max(window) if window else None,'ml_line':best})
            alerts.extend(checks.items)
        for i,line in enumerate(lines,1):
            if re.search(r'\bwhile\s+True\s*:',line):alerts.append({'line':i,'message':'This loop has no visible condition that makes it stop.','next_step':'Confirm that every relevant path reaches a break/return, or use a condition that becomes false.'})
    if funcs:
        avg=sum(f['risk']*f['lines'] for f in funcs)/sum(f['lines'] for f in funcs)
        risk=round(.65*max(f['risk'] for f in funcs)+.35*avg,1)
    else:risk=score(1,0,sum(bool(x.strip()) for x in lines),0,len(alerts))[0]
    return {'name':name,'risk':risk,'level':'HIGH' if risk>=60 else 'MEDIUM' if risk>=30 else 'LOW','loc':sum(bool(x.strip()) for x in lines),'functions_count':len(funcs),'functions':sorted(funcs,key=lambda x:x['risk'],reverse=True),'alerts':sorted(alerts,key=lambda x:x['line']),'syntax_error':syntax,'source_lines':lines}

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
        if urlparse(self.path).path!='/':self.send_error(404); return
        b=(ROOT/'index.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        if urlparse(self.path).path!='/analyze':self.send_error(404); return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length>2_000_000:raise ValueError('Selected source is over 2 MB.')
            data=json.loads(self.rfile.read(length)); project=re.sub(r'[^\w .-]','_',str(data.get('project','My project'))).strip()[:80] or 'My project'
            items=data.get('files') or [{'name':'pasted_code.py','code':data.get('code','')}]
            if len(items)>60:raise ValueError('Choose no more than 60 Python files.')
            files=[]; total=0
            for item in items:
                name=str(item.get('name','source.py')).replace('\\','/'); p=PurePosixPath(name); code=item.get('code','')
                if p.is_absolute() or '..' in p.parts or p.suffix.lower()!='.py' or not isinstance(code,str):continue
                total+=len(code.encode())
                if total>2_000_000:raise ValueError('Combined Python files exceed 2 MB.')
                files.append(analyze(str(p),code))
            if not files:raise ValueError('Select at least one Python (.py) file.')
            files.sort(key=lambda x:x['risk'],reverse=True); hist=history(project,files)
            funcs=sorted([{'file':f['name'],**fn} for f in files for fn in f['functions']],key=lambda x:x['risk'],reverse=True)
            findings=[]
            for f in files:
                for a in f['alerts']:
                    fn=next((x for x in f['functions'] if x['line']<=a['line']<=x['end_line']),None)
                    findings.append({'file':f['name'],**a,'risk':fn['risk'] if fn else f['risk']})
            self.sendj(200,{'project':project,'files':files,'functions':funcs,'priority':funcs[:10],'findings':sorted(findings,key=lambda x:x['risk'],reverse=True)[:25],'history_data':hist,'note':'Scores are transparent code-structure review priorities, not calibrated defect probabilities. The current QuixBugs ML model has too few labels for dependable general-purpose predictions.'})
        except (ValueError,json.JSONDecodeError) as e:self.sendj(400,{'error':str(e)})
    def log_message(self,fmt,*args):print('[CodeGuard] '+fmt%args)

if __name__=='__main__':
    print('CodeGuard: http://127.0.0.1:8000  (Ctrl+C stops it)')
    ThreadingHTTPServer(('127.0.0.1',8000),App).serve_forever()
