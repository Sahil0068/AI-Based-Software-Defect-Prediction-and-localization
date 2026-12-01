"use strict";

const $ = selector => document.querySelector(selector);
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, ch => ({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
})[ch]);
const fmt = number => Number(number).toLocaleString();
const bytes = n => n < 1024 ? n + " B" : (n / 1024).toFixed(1) + " KiB";
const sourceType = name => /\.py$/i.test(name) ? "Python" : /\.java$/i.test(name) ? "Java" : "";
const hosted = document.documentElement.dataset.scanMode !== "local";
const pages = ["home", "projectOverview", "benchmarkEvidence", "projectRoadmap", "folder", "paste"];
const sections = ["Overview", "Hotspots", "Code health", "Refactoring targets", "Architecture", "Functions", "Findings", "Risk Drift", "Details"];
const severityLabels = {high:"High", medium:"Medium", improvement:"Improvement"};
const pageSize = 40, sourceSize = 120;
const sourceFileLimit = 500, sourceByteLimit = 2000000;
const selected = new Map(), lineCounts = new WeakMap();
let route, selectionLimit = pageSize, duplicateCount = 0, revision = 0, busy = false;
let report = null, sourceTexts = new Map(), group, page = 0, query = "", filter = "", sort = "priority", minimum = 0;
let viewer = null, expanded = false, installEvent, lastScanRoute;
let controller = null;
let explorerQuery = "";
const uiIcon = name => '<svg class="ui-icon" aria-hidden="true"><use href="#i-'+name+'"/></svg>';
function sourceIcon(ext){if(ext==='py')return `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#3776ab" d="M22 4C12 4 12 8 12 14v5h14v3H8c-5 0-7 4-7 9s2 9 7 9h6v-7c0-5 3-8 8-8h13c3 0 5-2 5-5v-6c0-6-4-10-10-10zm-4 6a2.3 2.3 0 1 1 0 4.6 2.3 2.3 0 0 1 0-4.6"/><path fill="#ffd343" d="M26 44c10 0 10-4 10-10v-5H22v-3h18c5 0 7-4 7-9s-2-9-7-9h-6v7c0 5-3 8-8 8H13c-3 0-5 2-5 5v6c0 6 4 10 10 10zm4-6a2.3 2.3 0 1 1 0-4.6 2.3 2.3 0 0 1 0 4.6"/></svg>`;if(ext==='java')return `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="none" stroke="#f89820" stroke-width="2.5" stroke-linecap="round" d="M25 5c6 5-7 7 1 12M32 7c5 4-5 6 1 9"/><path fill="#5382a1" d="M12 21h25l-2.5 17a4 4 0 0 1-4 3H18a4 4 0 0 1-4-3z"/><path fill="#f89820" d="M37 24h3a4 4 0 0 1 0 8h-5v-3h4a2 2 0 0 0 0-4h-2zM10 43h29v2H10z"/><path fill="#dceaf2" d="M16 24h17l-1.5 11h-14z" opacity=".8"/></svg>`;return `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#8da6bd" d="M12 4h16l10 10v28H12z"/><path fill="#dce8f5" d="M28 4v11h10z"/><path fill="#193047" d="M18 23h14v2H18zm0 6h14v2H18zm0 6h10v2H18z"/></svg>`}
const sourceIndex = new Map();
const examples = {
  py: {
    file: "users.py", line: 1, title: "Shared default argument",
    note: "Calls that omit users share the same list. A later call can inherit an earlier user.",
    code: 'def register_user(name, users=[]):\n    if name == None:\n        return None\n    users.append({"name": name, "active": True})\n    return users\n'
  },
  java: {
    file: "Booking.java", line: 3, title: "String reference comparison",
    note: "Two strings with the same text can be different objects. Check whether the code needs text equality.",
    code: 'class Booking {\n    boolean isReady(String status) {\n        if (status == "ready") {\n            return true;\n        }\n        return false;\n    }\n}\n'
  }
};
let exampleLanguage = "py";
function showSample(language) {
  exampleLanguage = language;
  const example = examples[language];
  $("#sampleFile").textContent = example.file;
  $("#sampleTitle").textContent = example.title;
  $("#sampleNote").textContent = example.note;
  $("#sampleCode").innerHTML = example.code.trimEnd().split("\n").map((line,index) =>
    '<div class="demo-line '+(index+1===example.line?'marked':'')+'"><span class="ln">'+(index+1)+'</span><code>'+
      highlight(line, language==="py" ? "Python" : "Java")+'</code></div>').join("");
  document.querySelectorAll("[data-sample]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.sample===language)));
}
document.querySelectorAll("[data-sample]").forEach(b=>b.onclick=()=>showSample(b.dataset.sample));
showSample("py");

function setReportVisible(visible) {
  $("#scanSetup").hidden = visible;
  $("#dash").hidden = !visible;
  $("#returnReport").hidden = visible || !report || lastScanRoute!==route;
}
$(".skip").onclick = event => {event.preventDefault();$("#main").focus();};
$("#editScan").onclick = () => {
  setReportVisible(false);
  $("#project").focus();
};
$("#returnReport").onclick = () => {
  setReportVisible(true);
  $("#reportTitle").focus();
};
$("#newScan").onclick = event => {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (location.hash !== "#folder") history.pushState(null, "", "#folder");
  routePage();
  setReportVisible(false);
  $("#workflowTitle").focus();
};
function cancelScan(announce=true) {
  if (!controller) return;
  revision++;
  controller.abort();
  controller=null;
  busy=false;
  updateRunButton();
  if (announce) $("#status").textContent="Stopped waiting for results. A submitted scan may finish on the server.";
}
$("#cancelScan").onclick = () => cancelScan();
function routePage() {
  const next = location.hash.slice(1);
  const previous = route;
  route = pages.includes(next) ? next : "home";
  if (route === previous) return;
  const workflow = ["folder","paste"].includes(route);
  document.querySelectorAll("main > .page").forEach(el => el.hidden = el.id !== (workflow ? "workflowPage" : route));
  document.querySelectorAll(".top nav a, .input-switch a").forEach(a => {
    if (a.hash === "#" + route) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  $("#folderPane").hidden = route !== "folder";
  $("#pastePane").hidden = route !== "paste";
  $("#workflowTitle").textContent = route === "paste" ? "Review a pasted file" : "Scan files or a folder";
  setReportVisible(Boolean(workflow && report && lastScanRoute===route));
  cancelScan(false);
  revision++;
  $("#error").textContent = $("#status").textContent = "";
  $("#consent").checked = false;
  setExpanded(false);
  if (previous) { $("#main").focus({preventScroll:true}); window.scrollTo(0,0); }
  updateScanDetails();
}
function updateRunButton() {
  $("#go").disabled = busy || $(".capacity").classList.contains("over-limit");
  $("#cancelScan").hidden = !busy;
  $("#scanForm").classList.toggle("working",busy);
  $("#status").setAttribute("aria-busy", String(busy));
  $("#go").textContent = busy ? "Analyzing…" : route === "paste" ? "Analyze file" : "Analyze selection";
}
function changed() {
  revision++;
  cancelScan(false);
  setReportVisible(false);
  $("#returnReport").hidden=true;
  report = null;
  sourceIndex.clear();
  sourceTexts.clear();
  $("#consent").checked = false;
  $("#status").textContent = $("#error").textContent = "";
}
$("#modeLabel").textContent = hosted ? "Hosted analysis" : "Local analysis";
$("#formNote").textContent = hosted ? "The hosted server receives selected source for this scan. History is disabled." : "Source stays on this computer. Local history stores summary metrics.";
$("#consentLabel").hidden = !hosted;
window.addEventListener("hashchange", routePage);
$("#trySample").onclick = () => { changed(); $("#code").value = examples[exampleLanguage].code; $("#pasteLanguage").value = exampleLanguage; };
$("#project").addEventListener("input",changed);
for (const id of ["code","pasteLanguage"]) $("#"+id).addEventListener("input",()=>{
  changed();
  updateScanDetails();
});
$("#pasteExample").onclick = () => {
  if ($("#code").value) return;
  changed();
  $("#code").value = examples[$("#pasteLanguage").value].code;
  updateScanDetails();
  $("#code").focus();
};
function updateScanDetails() {
  const paste = route === "paste";
  const source = $("#code").value;
  const supported = [...selected].filter(([path]) => sourceType(path));
  const size = paste ? new Blob([source]).size : supported.reduce((sum,[,file])=>sum+file.size,0);
  const count = paste ? Number(Boolean(source.trim())) : supported.length;
  const skipped = paste ? 0 : selected.size - count;
  $("#sourceCount").textContent = fmt(count);
  $("#skipCount").textContent = fmt(skipped);
  $("#skipRow").hidden = skipped === 0;
  $("#capacityMeter").value = size;
  $("#capacityText").textContent = (size >= 1000000 ? (size/1000000).toFixed(2)+" MB" : bytes(size)) + " / 2 MB";
  const over = count > sourceFileLimit || size > sourceByteLimit;
  $(".capacity").classList.toggle("over-limit",over);
  let limitText = "Up to 500 supported files";
  if (paste) {
    const lines = source ? source.split(/\r\n?|\n/).length - Number(/(?:\r\n?|\n)$/.test(source)) : 0;
    limitText = lines ? fmt(lines)+(lines===1?" source line":" source lines") : "One pasted file per scan";
  }
  if (over) limitText = count > sourceFileLimit ? "Remove files to stay within the 500-file limit." : "Reduce the source size to 2 MB or less.";
  $("#inputLimit").textContent = limitText;
  $("#pasteExample").hidden = Boolean(source);
  updateRunButton();
}
function addFiles(entries) {
  changed();
  for (const {file,path} of entries) {
    if (selected.has(path)) duplicateCount++;
    else selected.set(path, file);
  }
  drawSelection();
}
function drawSelection() {
  const entries = [...selected];
  const search = $("#queueSearch").value.trim().toLowerCase();
  const kind = $("#queueKind").value;
  const matching = entries.filter(([path])=>path.toLowerCase().includes(search) && (!kind || (sourceType(path)||"Skipped")===kind));
  $("#selectionPanel").hidden = !entries.length;
  $("#dropStatus").textContent = (search || kind ? fmt(matching.length)+" matching · " : "") + fmt(entries.length)+" selected" +
    (duplicateCount ? " · "+fmt(duplicateCount)+" duplicate selection(s) ignored" : "");
  $("#moreFiles").hidden = matching.length <= selectionLimit;
  $("#selectedFiles").innerHTML = matching.slice(0,selectionLimit).map(([path,file])=>{
    const type=sourceType(path), name=path.split("/").pop(), folder=path.slice(0,path.length-name.length);
    const icon=sourceIcon(type==="Python"?"py":type==="Java"?"java":"other");
    const key=escapeHTML(path);
    return '<div class="selection-row"><span class="queue-name" title="'+key+'"><span class="file-icon">'+icon+'</span><span><strong>'+escapeHTML(name)+'</strong><small>'+escapeHTML(folder || type || "Skipped type")+'</small></span></span>'+
      '<span class="queue-meta"><span class="queue-bytes">'+bytes(file.size)+' · </span>'+(type?'<button type="button" data-meta="'+key+'">File details</button>':'Skipped type')+
      '</span><button type="button" title="Remove file" aria-label="Remove '+key+'" data-remove="'+key+'">×</button></div>';
  }).join("") || (entries.length ? '<p class="queue-empty">No selected files match this filter.</p>' : "");
  updateScanDetails();
}
function resetQueueView() {
  selectionLimit = pageSize;
  drawSelection();
}
$("#queueSearch").oninput = resetQueueView;
$("#queueSearch").onkeydown = event => {
  if (event.key === "Enter") event.preventDefault();
};
$("#queueKind").onchange = resetQueueView;
$("#selectedFiles").onclick = async event => {
  const btn = event.target.closest("button");
  if (!btn) return;
  const path = btn.dataset.remove ?? btn.dataset.meta;
  const file = selected.get(path);
  if (!file) return;
  if (btn.hasAttribute("data-remove")) {
    changed(); selected.delete(path);
    if (!selected.size) { $("#queueSearch").value=""; $("#queueKind").value=""; duplicateCount=0; }
    drawSelection();
    (selected.size ? $("#queueSearch") : $("#chooseFiles")).focus({preventScroll:true});
    return;
  }
  if (file.size > sourceByteLimit) { btn.textContent = "Over the scan limit"; return; }
  try {
    if (!lineCounts.has(file)) lineCounts.set(file, file.text().then(text => text ? text.split(/\r\n?|\n/).length - Number(/(?:\r\n?|\n)$/.test(text)) : 0));
    btn.textContent = fmt(await lineCounts.get(file))+" lines · "+new Date(file.lastModified).toLocaleDateString();
    btn.title = path+" · "+sourceType(path)+" · "+bytes(file.size);
  } catch { btn.textContent = "Could not read metadata"; }
};
$("#moreFiles").onclick = () => { selectionLimit += pageSize; drawSelection(); };
$("#clear").onclick = () => { changed(); selected.clear(); $("#queueSearch").value=""; $("#queueKind").value=""; duplicateCount=0; resetQueueView(); $("#chooseFiles").focus(); };
for (const [button,input] of [["chooseFiles","files"],["chooseFolder","folder"]]) {
  $("#"+button).onclick = () => $("#"+input).click();
  $("#"+input).onchange = event => {
    addFiles(Array.from(event.target.files, file => ({file,path:file.webkitRelativePath || file.name})));
    event.target.value = "";
  };
}
async function readEntry(entry, prefix, output) {
  const path = prefix + entry.name;
  if (entry.isFile) {
    const file = await new Promise((ok,fail) => entry.file(ok,fail));
    output.push({path,file});
  } else if (entry.isDirectory) {
    const reader = entry.createReader();
    while (true) {
      const batch = await new Promise((ok,fail) => reader.readEntries(ok,fail));
      if (!batch.length) return;
      for (const child of batch) await readEntry(child, path+"/", output);
    }
  }
}
const zone = $("#dropZone");
zone.ondragover = event => { event.preventDefault(); zone.classList.add("dragover"); };
zone.ondragleave = event => { if (!zone.contains(event.relatedTarget)) zone.classList.remove("dragover"); };
zone.ondrop = async event => {
  event.preventDefault(); zone.classList.remove("dragover");
  const token = ++revision;
  const transfer = event.dataTransfer;
  const entries = Array.from(transfer.items || [], item => item.webkitGetAsEntry?.()).filter(Boolean);
  const files = Array.from(transfer.files, file => ({path:file.webkitRelativePath || file.name,file}));
  try {
    if (entries.length) {
      files.length = 0;
      $("#status").textContent = "Reading folder names…";
      for (const entry of entries) await readEntry(entry,"",files);
    }
    if (token !== revision) return;
    addFiles(files);
    if (!files.length) $("#error").textContent = "No files were found in this drop.";
  } catch { if (token === revision) { $("#status").textContent=""; $("#error").textContent="Could not read that folder. Use Choose folder to try again."; } }
};
async function prepareScan(signal) {
  if (route === "paste") {
    const code = $("#code").value;
    if (!code.trim()) throw Error("Paste some Python or Java source first.");
    if (new Blob([code]).size > sourceByteLimit) throw Error("Pasted source exceeds 2 MB.");
    return {files:[{name:"pasted_code."+$("#pasteLanguage").value, code}], skipped:[]};
  }
  const supported = [], skipped = [];
  for (const [name,file] of selected) {
    if (sourceType(name)) supported.push([name,file]);
    else skipped.push({name,reason:"Unsupported file type"});
  }
  if (!supported.length) throw Error("Select at least one Python (.py) or Java (.java) file.");
  if (supported.length > sourceFileLimit || supported.reduce((sum,[,f])=>sum+f.size,0)>sourceByteLimit)
    throw Error("Select up to 500 source files with a combined size of 2 MB or less.");
  const files = [];
  for (const [name,file] of supported) {
    signal.throwIfAborted();
    try {
      const code = new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer());
      files.push({name,code});
    } catch { skipped.push({name,reason:"Could not read as UTF-8 text"}); }
  }
  if (!files.length) throw Error("The selected source files could not be read as UTF-8 text.");
  return {files,skipped};
}
$("#scanForm").onsubmit = async event => {
  event.preventDefault(); if (busy) return;
  $("#error").textContent = "";
  if (hosted && !$("#consent").checked) { $("#error").textContent="Please confirm before sending source to the hosted server."; return; }
  const token = revision;
  const scan = new AbortController();
  controller = scan;
  busy=true; updateRunButton(); $("#status").textContent="Reading source files…";
  try {
    const {files,skipped} = await prepareScan(scan.signal);
    if (token !== revision) return;
    $("#status").textContent="Analyzing "+fmt(files.length)+" file(s)…";
    const response = await fetch("/analyze",{signal:scan.signal, method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project:$("#project").value.trim() || "My code project",files})});
    let d;
    try { d = await response.json(); } catch { throw Error("The analysis server did not return a report. Check that CodeGuard is running."); }
    if (!response.ok) throw Error(d.error || "Analysis failed.");
    if (token !== revision) return;
    d.skipped = [...skipped,...d.skipped];
    d.summary.submitted += skipped.length;
    d.summary.skipped = d.skipped.length;
    d.summary.uploaded_files=d.summary.submitted; d.summary.skipped_files=d.skipped.length;
    report=d; lastScanRoute=route;
    sourceTexts=new Map(files.map(f=>[f.name,f.code]));
    sourceIndex.clear();
    for (const [i,a] of d.findings.entries()) {
      if (!sourceIndex.has(a.file)) sourceIndex.set(a.file,new Map());
      const byLine=sourceIndex.get(a.file);
      if (!byLine.has(a.line)) byLine.set(a.line,[]);
      byLine.get(a.line).push(i);
    }
    explorerQuery=""; viewer=null; showReport(); $("#reportTitle").focus({preventScroll:true}); $("#status").textContent="Analysis complete.";
    $("#dash").scrollIntoView({block:"start"});
  } catch (error) {
    if (token===revision) { $("#status").textContent=""; $("#error").textContent=error instanceof TypeError ? "Could not reach CodeGuard. Start the local server or reconnect to the hosted app." : error.message; }
  } finally { if (controller===scan) {controller=null;busy=false;updateRunButton();} }
};

function tag(value) { return '<span class="tag '+escapeHTML(value)+'">'+escapeHTML(severityLabels[value])+'</span>'; }
function showReport() {
  const d=report, s=d.summary;
  setReportVisible(true);
  $("#reportTitle").textContent=d.project;
  $("#firstFinding").hidden = !d.findings.length;
  const date = d.completed_at ? new Date(d.completed_at) : null;
  const time = date && !Number.isNaN(date.valueOf()) ? date.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"})+" · " : "";
  $("#reportMeta").textContent=time+fmt(s.duration_ms)+" ms · "+(d.cloud_mode?"Hosted scan":"Local scan");
  $("#stats").innerHTML=[[s.files,"Files analysed"],[s.nonblank_lines,"Nonblank lines"],[s.functions,"Functions / methods"],[s.classes,"Classes"],[s.findings,"Static findings"],[d.history_data.risk==null?"—":d.history_data.risk+" / 100","Heuristic review index"]].map(([n,label])=>'<div class="stat"><b>'+(typeof n==="number"?fmt(n):n)+'</b><span>'+label+'</span></div>').join("");
  const actionLabels={high:"Fix or verify first",medium:"Review next",improvement:"Optional improvements"};
  const priorities = Object.entries(actionLabels).flatMap(([level,label])=>{
    const items=d.findings.filter(a=>a.display_severity===level);
    if (!items.length) return [];
    const first=items[0];
    return ['<li><span class="priority-label"><i class="priority-dot '+level+'"></i>'+label+' <b>'+fmt(items.length)+'</b></span><button type="button" data-issue="'+d.findings.indexOf(first)+'">'+escapeHTML(first.title)+' <small>'+escapeHTML(first.file)+':'+first.line+'</small></button></li>'];
  }).join("");
  const clean=d.files.filter(f=>!f.alerts.length).length;
  const coverage='<section><h2>Scan coverage</h2><p>'+fmt(s.submitted)+' selected · '+fmt(s.files)+' analysed · '+fmt(s.skipped)+' skipped</p><p>'+fmt(s.python_files)+' Python · '+fmt(s.java_files)+' Java · '+fmt(s.physical_lines)+' total lines</p><p>'+fmt(clean)+' '+(clean===1?'file has':'files have')+' no matching static checks.</p>'+
    (s.skipped?'<details><summary>Skipped files and reasons</summary><ul class="details-list">'+d.skipped.map(x=>'<li>'+escapeHTML(x.name)+' · '+escapeHTML(x.reason)+'</li>').join("")+'</ul></details>':'')+'</section>';
  $("#scanSummary").innerHTML='<section><h2>Review priorities</h2>'+
    (priorities?'<ul class="priority-list">'+priorities+'</ul>':'<p>No selected rules matched. Run your project tests to check runtime behaviour.</p>')+'</section>'+coverage;
  openGroup("Overview");
  const visuals = $("#overviewVisuals"), notice = $("#overviewNotice");
  try {
    window.CodeGuardResults.renderResultsHome(d);
    visuals.hidden = false;
    notice.hidden = true;
  } catch (error) {
    visuals.hidden = true;
    notice.hidden = false;
    notice.textContent = "The scan completed. Charts and the overview file list are unavailable. Open Hotspots to browse files or Findings to review issues.";
    console.warn("CodeGuard could not display the optional report overview:", error.name);
  }
}
function openGroup(name) {
  group=name; page=0; query=""; filter=""; minimum=0; sort="priority";
  if (name!=="Details") setExpanded(false);
  if (!$("#tabs").childElementCount) {
    $("#tabs").innerHTML=sections.map(s=>'<button type="button" aria-controls="'+(s==="Overview"?"resultOverview":"resultPanel")+'" data-group="'+s+'">'+s+'</button>').join("");
  }
  $("#tabs").querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed", String(b.dataset.group===group)));
  $("#resultOverview").hidden = name!=="Overview";
  $("#resultPanel").hidden = name==="Overview";
  if (name!=="Overview") drawPanel();
}
function pager(total, size, current, key) {
  const pages=Math.ceil(total/size);
  if (pages<=1) return "";
  return '<div class="pager"><button data-'+key+'="-1" '+(!current?'disabled':'')+'>Previous</button><span>Page '+(current+1)+' of '+fmt(pages)+'</span><button data-'+key+'="1" '+(current>=pages-1?'disabled':'')+'>Next</button></div>';
}
function progressRow(label,value,max) {
  return '<div class="bar-row"><span>'+escapeHTML(label)+'</span><progress aria-label="'+escapeHTML(label)+'" value="'+Number(value)+'" max="'+Math.max(1,max)+'"></progress><strong>'+fmt(value)+'</strong></div>';
}
function drawPanel() {
  const panel=$("#resultPanel");
  panel.innerHTML='<h2>'+group+'</h2>';
  if (group==="Details") { drawViewer(); return; }
  if (group==="Code health") {
    const files=report.files;
    const bands=[["Lower · under 30",files.filter(f=>f.risk<30).length],["Moderate · 30 to 59",files.filter(f=>f.risk>=30&&f.risk<60).length],["Higher · 60 or more",files.filter(f=>f.risk>=60).length]];
    panel.insertAdjacentHTML("beforeend",'<h3>File review priorities</h3>'+bands.map(([l,n])=>progressRow(l,n,files.length)).join("")+'<h3>Static findings by severity</h3>'+Object.entries(report.summary.severity).map(([k,n])=>progressRow(severityLabels[k],n,report.summary.findings)).join("")+'<h3>Language distribution</h3>'+Object.entries(report.summary.languages).map(([k,n])=>progressRow(k,n,files.length)).join(""));
    return;
  }
  if (group==="Risk Drift") {
    const h=report.history_data;
    panel.insertAdjacentHTML("beforeend",report.cloud_mode?'<p>History is disabled for hosted scans.</p>':'<p>'+ (h.delta===null?'First recorded scan for this project.':'Review index change since the previous scan: '+(h.delta>0?'+':'')+h.delta+' points.')+'</p>'+h.history.map(r=>progressRow(r.at+' UTC',r.risk,100)).join("")+h.changed.map(c=>'<p>'+escapeHTML(c.name)+' · '+c.delta+' points</p>').join(""));
    return;
  }
  let filters='<label>Search<input id="search" type="search" placeholder="Filename, function or finding"></label>';
  if(group==="Findings") filters+='<label>Severity<select id="level"><option value="">All severities</option>'+Object.entries(severityLabels).map(([v,l])=>'<option value="'+v+'">'+l+'</option>').join("")+'</select></label>';
  if(group==="Hotspots") filters+='<label>Minimum review index<input id="minimum" type="number" min="0" max="100" value="0"></label>';
  filters+='<label>Sort<select id="sort"><option value="priority">Review priority</option><option value="name">File and line</option></select></label>';
  panel.insertAdjacentHTML("beforeend",'<div class="tools">'+filters+'</div><div id="list"></div>');
  $("#search").oninput=e=>{query=e.target.value.toLowerCase();page=0;drawList();};
  $("#sort").onchange=e=>{sort=e.target.value;page=0;drawList();};
  if ($("#level")) $("#level").onchange=e=>{filter=e.target.value;page=0;drawList();};
  if ($("#minimum")) $("#minimum").oninput=e=>{minimum=Number(e.target.value);page=0;drawList();};
  drawList();
}
function drawList() {
  const list=$("#list"), findings=group==="Findings", funcs=group==="Functions"||group==="Refactoring targets";
  const items=findings?report.findings:funcs?(group==="Functions"?report.functions:report.priority):report.files;
  const rows=items.map((item,i)=>({item,i})).filter(({item})=>[item.file,item.name,item.title,item.category,item.function].filter(Boolean).join(" ").toLowerCase().includes(query)&&(!filter||item.display_severity===filter)&&item.risk>=minimum);
  if(sort==="name")rows.sort((a,b)=>(a.item.file||a.item.name).localeCompare(b.item.file||b.item.name)||(a.item.line||0)-(b.item.line||0));
  const body=rows.slice(page*pageSize,(page+1)*pageSize).map(({item:x,i})=>{
    if(findings) return '<button class="issue-card" data-issue="'+i+'">'+tag(x.display_severity)+'<span><strong>'+escapeHTML(x.title)+'</strong><small>'+escapeHTML(x.file)+' · '+escapeHTML(x.scope||x.function||"File scope")+'</small></span><span class="line-ref">L'+x.line+'</span></button>';
    if(funcs) return '<button class="rowbtn" data-func="'+i+'"><strong>'+escapeHTML(x.name)+'()</strong> '+x.risk+'/100<small>'+escapeHTML(x.file)+' · lines '+x.line+'–'+x.end_line+' · complexity '+x.complexity+' · nesting '+x.nesting+'</small></button>';
    const info=group==="Architecture"?x.classes_count+' classes · '+x.functions_count+' functions / methods · Imports: '+(x.imports.join(", ")||"none"):x.alerts.length+' findings · '+fmt(x.loc)+' nonblank lines';
    const fileName=escapeHTML(x.name.split("/").pop());
    return '<button class="rowbtn file-review-row" data-file="'+i+'"><span class="file-icon">'+sourceIcon(x.language==="Java"?"java":"py")+'</span><span><strong>'+fileName+'</strong><small>'+escapeHTML(x.name)+' · '+escapeHTML(info)+'</small></span><span class="index-score" aria-label="Review index '+x.risk+' out of 100">'+x.risk+'<small>/100</small></span></button>';
  }).join("");
  list.innerHTML='<p>'+fmt(rows.length)+' matching '+(findings?'findings':funcs?'functions / methods':'files')+'</p>'+(body||'<p>No matches for this view.</p>')+pager(rows.length,pageSize,page,"page");
}

function highlight(text, language) {
  const pattern=language==="Python"
    ? /(#.*$)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(def|class|return|if|else|elif|for|in|while|try|except|with|import|from|None|True|False|is|not|and|or|raise|async|await|pass)\b|\b(\d+(?:\.\d+)?)\b/g
    : /(\/\/.*$)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(class|interface|public|private|protected|void|static|final|return|if|else|for|while|try|catch|throw|throws|new|import|package|null|int|boolean|true|false)\b|\b(\d+(?:\.\d+)?)\b/g;
  let html="", end=0;
  for(const match of text.matchAll(pattern)){
    html+=escapeHTML(text.slice(end,match.index))+'<span class="'+(match[1]?'comment':match[2]?'str':match[3]?'kw':'number')+'">'+escapeHTML(match[0])+'</span>';
    end=match.index+match[0].length;
  }
  return html+escapeHTML(text.slice(end));
}
function selectFile(name, line=1, issue=null, fn=null) {
  if(!name.toLowerCase().includes(explorerQuery.toLowerCase())) explorerQuery="";
  const file=report.files.find(f=>f.name===name);
  if (!file) return;
  viewer={file,line,issue,fn,offset:Math.floor((Math.max(line,1)-1)/sourceSize)};
  if(group==="Details") drawViewer(); else openGroup("Details");
}
function selectIssue(index) {
  const a=report.findings[index];
  if (!a) return;
  selectFile(a.file,a.line,index);
  focusSourceLine();
}
function focusSourceLine() {
  const active=$("#source .selected");
  if (!active) return;
  active.scrollIntoView({block:"nearest",inline:"nearest"});
  $("#source").focus({preventScroll:true});
}
function fileTree() {
  const root={dirs:new Map(),files:[]};
  for (const [index,file] of report.files.entries()) {
    if (!file.name.toLowerCase().includes(explorerQuery.toLowerCase())) continue;
    const parts=file.name.split("/"); let branch=root;
    for(const part of parts.slice(0,-1)){
      if(!branch.dirs.has(part))branch.dirs.set(part,{dirs:new Map(),files:[]});
      branch=branch.dirs.get(part);
    }
    branch.files.push([parts.at(-1),index]);
  }
  function tree(node,prefix="") {
    return [...node.dirs].sort(([a],[b])=>a.localeCompare(b)).map(([name,child])=>{
      const path=prefix+name+"/";
      return '<details '+((explorerQuery||viewer.file.name.startsWith(path))?'open':'')+'><summary>'+escapeHTML(name)+'</summary>'+tree(child,path)+'</details>';
    }).join("")+node.files.sort(([a],[b])=>a.localeCompare(b)).map(([name,i])=>'<button data-tree="'+i+'" title="'+escapeHTML(report.files[i].name)+'" aria-current="'+(viewer.file===report.files[i])+'">'+sourceIcon(report.files[i].language==="Python"?"py":"java")+'<span>'+escapeHTML(name)+'</span></button>').join("");
  }
  return tree(root) || '<p class="tree-empty">No matching files.</p>';
}
function snippet(text, language, line) {
  return text.split("\n").map((s,i)=>'<span class="ln">'+(line+i)+'</span> '+highlight(s,language)).join("\n");
}
function comparison(a,language) {
  const original='<div><small>Original · line '+a.line+'</small><pre class="removed">'+snippet(a.original,language,a.line)+'</pre></div>';
  const improved=a.replacement?'<div><small>Suggested edit</small><pre class="added">'+snippet(a.replacement,language,a.line)+'</pre><button data-copy="fix">Copy suggested edit</button></div>':'';
  return '<section class="comparison-block"><h3>'+uiIcon("code")+' '+(a.replacement?"Suggested code change":"Original code")+
    '</h3><div class="compare">'+original+improved+'</div></section>';
}
function showExplanation(a,language) {
  const numbers=sourceIndex.get(a.file)?.get(a.line)||[];
  const same=numbers.length>1?'<div class="tools">'+numbers.map(i=>'<button data-issue="'+i+'" aria-pressed="'+(report.findings[i]===a)+'">'+escapeHTML(report.findings[i].title)+'</button>').join("")+'</div>':"";
  return '<section class="issue-detail">'+same+tag(a.display_severity)+' <span class="muted">'+escapeHTML(a.category)+' · '+escapeHTML(a.origin)+'</span><h3>'+escapeHTML(a.title)+'</h3><p>'+escapeHTML(a.file)+' · '+escapeHTML(a.scope||a.function||"File scope")+' · '+(a.end_line&&a.end_line!==a.line?'lines '+a.line+'–'+a.end_line:'line '+a.line)+(a.column?', column '+a.column:'')+'</p><p>'+escapeHTML(a.message)+'</p>'+(a.condition?'<p><strong>When it matters</strong> · '+escapeHTML(a.condition)+'</p>':'')+'<p><strong>Suggested change</strong> · '+escapeHTML(a.next_step)+'</p>'+(a.benefit?'<p><strong>Expected benefit</strong> · '+escapeHTML(a.benefit)+'</p>':'')+'<p><strong>Behaviour to check</strong> · '+escapeHTML(a.limitation)+'</p>'+(a.verification?'<details><summary>How to test this change</summary><p>'+escapeHTML(a.verification)+'</p></details>':'')+'</section>';
}
function sourceMarkup(text, language, location) {
  if (!location?.column || !location.end_column) return highlight(text,language);
  // Python reports Unicode character positions. A JS string can use two units per character.
  const chars=Array.from(text);
  const from=location.column-1, to=location.end_column-1;
  if (from<0 || to<=from || to>chars.length) return highlight(text,language);
  return highlight(chars.slice(0,from).join(""),language)+
    '<mark class="expression">'+highlight(chars.slice(from,to).join(""),language)+'</mark>'+
    highlight(chars.slice(to).join(""),language);
}
function drawViewer() {
  if (!report.files.length) { $("#resultPanel").innerHTML="<h2>Source details</h2><p>No files were analysed. See the skipped files in the summary.</p>"; return; }
  if (!viewer) viewer={file:report.files[0],line:1,issue:null,fn:null,offset:0};
  const {file,issue,fn,offset}=viewer;
  const indices=sourceIndex.get(file.name)||new Map(), practices=new Map((file.practices||[]).map(p=>[p.line,p.message||p.title]));
  const current = issue===null ? null : report.findings[issue];
  const first=offset*sourceSize+1;
  const lines=file.source_lines.slice(first-1,first-1+sourceSize).map((s,i)=>{
    const line=first+i, hits=indices.get(line)||[];
    const inRange = current && line>=current.line && line<=(current.end_line||current.line);
    const a=hits.length?report.findings[hits[0]]:inRange?current:null;
    const target=hits.length?hits[0]:issue;
    const note=a?a.title:practices.get(line);
    const practiceLabel=note&&!a?' role="group" aria-label="Line '+line+'. '+escapeHTML(note)+'"':'';
    return '<div data-line="'+line+'" class="line '+(a?a.display_severity:note?'good':'')+(viewer.line===line&&(issue!==null||viewer.jumped)?' selected':'')+'" '+(note?'title="'+escapeHTML(note)+'"':'')+practiceLabel+'>'+(a?'<button class="ln" data-issue="'+target+'" aria-label="Review line '+line+'">'+line+'</button>':'<span class="ln">'+line+'</span>')+'<span>'+sourceMarkup(s,file.language,current?.line===line?current:null)+'</span></div>';
  }).join("");
  const factors=fn?'<div class="issue-detail"><h3>'+escapeHTML(fn.name)+'() · lines '+fn.line+'–'+fn.end_line+'</h3>'+Object.entries(fn.factors).map(([k,n])=>progressRow(k,n,30)).join("")+'<p>Heuristic review index '+fn.risk+'/100.</p>'+(file.language==="Python"?'<p>Experimental rankings · BugsInPy '+(fn.bugs_inpy_ml_score==null?'unavailable':fn.bugs_inpy_ml_score+'/100')+' · QuixBugs '+(fn.experimental_ml==null?'unavailable':fn.experimental_ml+'/100 near line '+fn.ml_line)+'. These scores rank candidates and are uncalibrated.</p>':'')+'</div>':"";
  const fileIssues=[...indices.values()].flat().sort((a,b)=>report.findings[a].line-report.findings[b].line||a-b);
  const pos=fileIssues.indexOf(issue);
  const previous=pos>0?fileIssues[pos-1]:null, next=pos<fileIssues.length-1?fileIssues[pos+1]:null;
  const title='<div class="row-head"><div><h2 class="path">'+escapeHTML(file.name)+'</h2><small>'+file.language+' · '+fmt(file.loc)+' nonblank lines · '+file.alerts.length+' static findings · review index '+file.risk+'/100</small></div></div>';
  const tools='<div class="tools"><button data-copy="source">Copy source</button><button id="expand">'+(expanded?'Close expanded view':'Expand viewer')+'</button><button '+(previous==null?'disabled':'data-issue="'+previous+'"')+'>Previous issue</button><button '+(next==null?'disabled':'data-issue="'+next+'"')+'>Next issue</button><small>'+(pos>=0?(pos+1)+' / '+fileIssues.length:'')+'</small></div>';
  const top = [...fileIssues].sort((a,b)=>a-b)[0];
  const topIssue = top===undefined ? null : report.findings[top];
  const purpose = file.functions.length ? "Declarations include "+file.functions.slice(0,3).map(f=>f.name+"()").join(", ")+". " : "";
  const fileSummary='<details><summary>File review summary</summary><p>'+escapeHTML(purpose)+
    fmt(file.classes_count)+' classes and '+fmt(file.functions_count)+' functions or methods. '+
    (topIssue?'Start with <button data-issue="'+top+'">'+escapeHTML(topIssue.title)+' · line '+topIssue.line+'</button>.':'No selected static rule matched this file.')+'</p></details>';
  const details=issue!==null?showExplanation(report.findings[issue],file.language):'';
  const good=file.practices?.length?'<p><span class="tag good">Observed practice</span> '+escapeHTML(file.practices[0].title)+' · line '+file.practices[0].line+'</p>':'';
  const explorer = '<aside class="file-pane"><h3>'+uiIcon("folder")+' Explorer <small>'+fmt(report.files.length)+'</small></h3>'+
    '<label class="tree-search">'+uiIcon("search")+'<input type="search" id="treeSearch" aria-label="Find a source file" placeholder="Find a file" value="'+escapeHTML(explorerQuery)+'"></label>'+
    '<div class="tree" id="sourceTree">'+fileTree()+'</div></aside>';
  const jump = file.source_lines.length ? '<form class="jump-form" id="jumpForm"><label for="jumpLine">Go to line</label><input id="jumpLine" type="number" required min="1" max="'+file.source_lines.length+'" inputmode="numeric" placeholder="1–'+file.source_lines.length+'"><button>Go</button></form>' : "";
  const editor = '<section class="viewer" aria-label="Original source">'+title+tools+jump+
    '<div class="source" id="source" role="region" aria-label="Numbered source code" tabindex="0">'+(lines||'<p>Empty file · 0 source lines</p>')+
    '</div>'+pager(file.source_lines.length,sourceSize,offset,"sourcepage")+'<div role="status" id="copyStatus"></div>'+fileSummary+'</section>';
  const empty = topIssue ? '<p>Select a marked line or open the first finding for this file.</p><button data-issue="'+top+'">'+escapeHTML(topIssue.title)+' · line '+topIssue.line+'</button>' :
    '<p>No static findings in this file. Its source and structural measurements are available for review.</p>';
  const inspector = '<aside class="inspector" aria-label="Finding explanation"><h3>'+uiIcon("inspect")+
    ' Inspector</h3>'+(details||factors||empty)+good+'</aside>';
  $("#resultPanel").innerHTML='<div class="explorer">'+explorer+editor+inspector+(current?comparison(current,file.language):'')+'</div>';
  if ($("#jumpForm")) $("#jumpForm").onsubmit = event => {
    event.preventDefault();
    const line=$("#jumpLine").valueAsNumber;
    if (!Number.isInteger(line) || line<1 || line>file.source_lines.length) return;
    const hit=indices.get(line)?.[0];
    if (hit!==undefined) { selectIssue(hit); return; }
    viewer.line=line; viewer.offset=Math.floor((line-1)/sourceSize);
    viewer.issue=null; viewer.fn=null; viewer.jumped=true;
    drawViewer();
    focusSourceLine();
  };
  $("#treeSearch").oninput = event => {
    explorerQuery=event.target.value;
    $("#sourceTree").innerHTML=fileTree();
  };
}
const focusDialog = document.createElement("dialog");
focusDialog.className = "focus-dialog";
focusDialog.setAttribute("aria-label","Expanded source review");
document.body.append(focusDialog);
const panelSlot = document.createComment("source review");
$("#resultPanel").before(panelSlot);
function setExpanded(value) {
  if (expanded===value) return;
  expanded=value;
  const el=$("#resultPanel");
  el.classList.toggle("expanded",value);
  if (value) {
    focusDialog.append(el);
    focusDialog.showModal();
  } else {
    focusDialog.close();
    panelSlot.after(el);
  }
  const button=$("#expand");
  if (button) {
    button.textContent=value?"Close expanded view":"Expand viewer";
    button.focus({preventScroll:true});
  }
}
focusDialog.addEventListener("cancel",event=>{event.preventDefault();setExpanded(false);});
document.addEventListener("keydown", event => {
  if (!expanded || event.key !== "Tab" || event.ctrlKey || event.altKey || event.metaKey) return;
  const targets = [...focusDialog.querySelectorAll('button:not(:disabled),input:not(:disabled),summary,[tabindex="0"]')]
    .filter(el => el.getClientRects().length && (!el.checkVisibility || el.checkVisibility()));
  if (!targets.length) return;
  const active = targets.indexOf(document.activeElement);
  const next = active < 0 ? (event.shiftKey ? targets.length - 1 : 0) :
    (active + (event.shiftKey ? -1 : 1) + targets.length) % targets.length;
  event.preventDefault();
  targets[next].focus();
});
async function copyText(which) {
  const value=which==="fix"?report.findings[viewer.issue]?.replacement:sourceTexts.get(viewer.file.name)??viewer.file.source_lines.join("\n");
  if(typeof value!=="string") return;
  try { await navigator.clipboard.writeText(value); $("#copyStatus").textContent=which==="fix"?"Suggested edit copied.":"Source copied."; }
  catch { $("#copyStatus").textContent="Clipboard access was unavailable. Select and copy the text manually."; }
}
document.addEventListener("click", event=>{
  const b=event.target.closest("button");
  if(!b||!report) return;
  const d=b.dataset;
  if(d.group)openGroup(d.group);
  else if(d.issue!==undefined)selectIssue(Number(d.issue));
  else if(d.file!==undefined||d.tree!==undefined)selectFile(report.files[Number(d.file??d.tree)].name);
  else if(d.func!==undefined){const fn=(group==="Refactoring targets"?report.priority:report.functions)[Number(d.func)];selectFile(fn.file,fn.line,null,fn);const box=$("#source");if(box)box.scrollTop=(fn.line-1-viewer.offset*sourceSize)*(box.firstElementChild?.getBoundingClientRect().height||0);}
  else if(d.page){page+=Number(d.page);drawList();}
  else if(d.sourcepage){viewer.offset+=Number(d.sourcepage);drawViewer();}
  else if(d.copy)copyText(d.copy);
  else if(b.id==="expand"){setExpanded(!expanded);b.focus();}
});
function reportCSV(d) {
  const header=["Type","Project","File","Function","Line","End line","Review index","Severity / band","Category","Finding / metric","Original code","Suggested edit","Next step","Behaviour to check","Value","Complexity","Nesting","BugsInPy ML rank /100","QuixBugs ML rank /100","Kind","When it matters","Expected benefit","Priority","Column (1-based)","End column (exclusive)","How to test this change"];
  const rows=[header];
  function row(type, fields) {
    const r=Array(header.length).fill("");r[0]=type;r[1]=d.project;
    for(const [index,value] of Object.entries(fields)) r[index]=value??"";
    rows.push(r);
  }
  if(d.completed_at) row("Summary",{9:"Completed (UTC)",14:d.completed_at});
  for(const key of ["submitted","files","skipped","physical_lines","nonblank_lines","functions","classes","findings","python_files","java_files","duration_ms"])row("Summary",{9:key,14:d.summary[key]});
  for(const [k,n] of Object.entries(d.summary.severity))row("Summary",{9:k,14:n});
  for(const f of d.files){row("File",{2:f.name,6:f.risk,7:f.level,8:f.language,9:"Static findings",14:f.alerts.length});for(const p of f.practices||[])row("Observed practice",{2:f.name,4:p.line,9:p.title});}
  for(const f of d.functions)row("Function",{2:f.file,3:f.name,4:f.line,5:f.end_line,6:f.risk,7:f.level,14:f.findings.length,15:f.complexity,16:f.nesting,17:f.bugs_inpy_ml_score,18:f.experimental_ml});
  for(const a of d.findings)row("Finding",{2:a.file,3:a.scope||a.function,4:a.line,5:a.end_line||a.line,6:a.risk,7:a.severity,8:a.category,9:a.title+" — "+a.message,10:a.original,11:a.replacement,12:a.next_step,13:a.limitation,19:a.kind,20:a.condition,21:a.benefit,22:({high:"Verify first",medium:"Review next",improvement:"Optional improvement"})[a.display_severity],23:a.column,24:a.end_column,25:a.verification});
  for(const item of d.skipped)row("Skipped",{2:item.name,9:item.reason});
  function quote(value) {
    const str=String(value);
    const safe=typeof value==="string"&&/^(?:[\t\r\n]|\s*[=+@-])/.test(str)?"'"+str:str;
    return '"'+safe.replace(/"/g,'""')+'"';
  }
  return "\uFEFF"+rows.map(r=>r.map(quote).join(",")).join("\r\n");
}
$("#downloadReport").onclick=()=>{
  if(!report)return;
  const url=URL.createObjectURL(new Blob([reportCSV(report)],{type:"text/csv;charset=utf-8"}));
  const a=document.createElement("a");a.href=url;a.download=(report.project.replace(/[^\w.-]+/g,"_")||"codeguard")+"_report.csv";
  document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
};
window.addEventListener("beforeinstallprompt",e=>{e.preventDefault();installEvent=e;$("#installApp").hidden=false;});
$("#installApp").onclick=async()=>{if(installEvent){await installEvent.prompt();await installEvent.userChoice;installEvent=null;$("#installApp").hidden=true;}};
if("serviceWorker" in navigator && location.protocol!=="file:")navigator.serviceWorker.register("/service-worker.js").catch(()=>{});
routePage();
