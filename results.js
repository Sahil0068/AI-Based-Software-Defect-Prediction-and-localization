function sourceIcon(ext){if(ext==='py')return `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#3776ab" d="M22 4C12 4 12 8 12 14v5h14v3H8c-5 0-7 4-7 9s2 9 7 9h6v-7c0-5 3-8 8-8h13c3 0 5-2 5-5v-6c0-6-4-10-10-10zm-4 6a2.3 2.3 0 1 1 0 4.6 2.3 2.3 0 0 1 0-4.6"/><path fill="#ffd343" d="M26 44c10 0 10-4 10-10v-5H22v-3h18c5 0 7-4 7-9s-2-9-7-9h-6v7c0 5-3 8-8 8H13c-3 0-5 2-5 5v6c0 6 4 10 10 10zm4-6a2.3 2.3 0 1 1 0-4.6 2.3 2.3 0 0 1 0 4.6"/></svg>`;if(ext==='java')return `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="none" stroke="#f89820" stroke-width="2.5" stroke-linecap="round" d="M25 5c6 5-7 7 1 12M32 7c5 4-5 6 1 9"/><path fill="#5382a1" d="M12 21h25l-2.5 17a4 4 0 0 1-4 3H18a4 4 0 0 1-4-3z"/><path fill="#f89820" d="M37 24h3a4 4 0 0 1 0 8h-5v-3h4a2 2 0 0 0 0-4h-2zM10 43h29v2H10z"/><path fill="#dceaf2" d="M16 24h17l-1.5 11h-14z" opacity=".8"/></svg>`;return `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#8da6bd" d="M12 4h16l10 10v28H12z"/><path fill="#dce8f5" d="M28 4v11h10z"/><path fill="#193047" d="M18 23h14v2H18zm0 6h14v2H18zm0 6h10v2H18z"/></svg>`}
/* Result overview and navigation share the current scan and its source viewer. */
const severityColors = {high:'#ffa1a8', medium:'#ffb273', low:'#f4d779'};
let overviewFilter = null;
let overviewPage = 0;

function issueCount(n) { return n + (n === 1 ? ' issue' : ' issues'); }

function renderResultCharts(scan) {
    const findings = scan.findings;
    const groups = Object.keys(severityColors);
    const counts = groups.map(level => findings.filter(f => f.severity === level).length);
    let angle = 0;
    const stops = counts.map((count, i) => {
        const start = angle;
        angle += 360 * count / (findings.length || 1);
        return severityColors[groups[i]] + ' ' + start + 'deg ' + angle + 'deg';
    });
    const ring = $('#severityRing');
    ring.style.background = findings.length ? 'conic-gradient(' + stops.join(',') + ')' : '#28394b';
    $('#ringTotal').textContent = findings.length;
    $('#severityKeys').innerHTML = groups.map((level,i) =>
        '<button type="button" data-level="'+level+'" '+(counts[i]?'':'disabled')+'><i style="background:'+severityColors[level]+'"></i>'+level+'<b>'+counts[i]+'</b></button>'
    ).join('');
    const categories = new Map();
    for (const item of findings) categories.set(item.category,(categories.get(item.category)||0)+1);
    const ordered = [...categories].sort((a,b)=>b[1]-a[1] || a[0].localeCompare(b[0]));
    $('#categoryBars').innerHTML = ordered.map(([category,count]) =>
        '<button type="button" data-category="'+escapeHTML(category)+'"><span>'+escapeHTML(category)+'</span><b>'+count+'</b><i><em style="width:'+100*count/ordered[0][1]+'%"></em></i></button>'
    ).join('') || '<p class="muted">No findings to group by category.</p>';
    for (const button of document.querySelectorAll('#severityKeys button,#categoryBars button')) {
        button.onclick = () => {
            const key = button.dataset.level ? 'severity' : 'category';
            const value = button.dataset.level || button.dataset.category;
            overviewFilter = overviewFilter?.value === value ? null : {key,value};
            overviewPage = 0;
            renderResultFiles();
        };
    }
}

function renderResultFiles() {
    const query = $('#resultFileSearch').value.trim().toLowerCase();
    const kind = $('#resultFileKind').value;
    const matches = item => (!overviewFilter || item[overviewFilter.key] === overviewFilter.value) &&
        (kind === 'all' || item.kind === kind);
    const ranked = report.files.map(file => {
        const issues = [...(sourceIndex.get(file.name)?.values() || [])].flat().map(i => report.findings[i]);
        return {file,issues,visible:issues.filter(matches)};
    }).filter(({file,issues,visible}) => file.name.toLowerCase().includes(query) &&
        (kind === 'clear' ? !issues.length && !overviewFilter : visible.length || kind === 'all' && !overviewFilter));
    const order = Object.keys(severityColors);
    const rank = issues => Math.min(...issues.map(i=>order.indexOf(i.severity)), order.length);
    ranked.sort((a,b)=>rank(a.visible)-rank(b.visible)||b.visible.length-a.visible.length||a.file.name.localeCompare(b.file.name));
    const pages = Math.max(1, Math.ceil(ranked.length / pageSize));
    overviewPage = Math.min(overviewPage, pages - 1);
    const start = overviewPage * pageSize;
    $('#resultFileRows').innerHTML = ranked.slice(start, start + pageSize).map(({file,issues,visible},idx) => {
        const severity = order[rank(visible)];
        return '<button type="button" data-result-row="'+idx+'"><span class="row-language">'+sourceIcon(file.language==='Java'?'java':'py')+'</span><span class="result-file-name"><strong>'+escapeHTML(file.name.split('/').pop())+'</strong><small>'+escapeHTML(file.name)+' · '+escapeHTML(file.language)+' · '+issueCount(issues.length)+'</small></span><span class="file-severity" style="color:'+(severityColors[severity]||'#a7b8c9')+'">'+(severity||'No findings')+'</span><span aria-hidden="true">›</span></button>';
    }).join('') || '<p>No files match this selection.</p>';
    $('#overviewSelection').textContent = overviewFilter ? 'Showing '+overviewFilter.value+' · Clear' : 'Clear filters';
    $('#overviewSelection').hidden = !overviewFilter && !query && kind==='all';
    document.querySelectorAll('#severityKeys button,#categoryBars button').forEach(b=>b.setAttribute('aria-pressed',String(!!overviewFilter && overviewFilter.value===(b.dataset.level||b.dataset.category))));
    for(const row of document.querySelectorAll('[data-result-row]')) row.onclick = () => {
        const {file,visible} = ranked[start + Number(row.dataset.resultRow)];
        if (visible.length) selectIssue(report.findings.indexOf(visible[0]));
        else selectFile(file.name);
        $('#resultPanel').scrollIntoView({block:'start'});
    };
    $('#resultFileNav').hidden = pages === 1;
    $('#filePageStatus').textContent = ranked.length ? 'Files '+(start+1)+'–'+Math.min(start+pageSize,ranked.length)+' of '+ranked.length : '0 files';
    $('#previousFiles').disabled = overviewPage === 0;
    $('#nextFiles').disabled = overviewPage === pages - 1;
    $('#resultFileRows').scrollTop = 0;
}

function firstFilePage() {
    overviewPage = 0;
    renderResultFiles();
}
function resetOverviewFilters() {
    overviewFilter=null;
    $('#resultFileSearch').value='';
    $('#resultFileKind').value='all';
    firstFilePage();
}
function renderResultsHome(scan) {
    renderResultCharts(scan);
    $('#resultFileSearch').oninput=firstFilePage;
    $('#resultFileKind').onchange=firstFilePage;
    $('#previousFiles').onclick=()=>{overviewPage--; renderResultFiles();};
    $('#nextFiles').onclick=()=>{overviewPage++; renderResultFiles();};
    $('#overviewSelection').onclick=resetOverviewFilters;
    resetOverviewFilters();
}

function paintPractices(file) {
    const notes = new Map((file.practices || []).map(item => [item.line,item.message]));
    for (const row of document.querySelectorAll("#source .line.good")) {
        const message = notes.get(Number(row.dataset.line));
        if (message) {
            row.title = message;
            row.setAttribute("aria-label", "Line " + row.dataset.line + ". " + message);
        }
    }
}

window.CodeGuardResults = Object.freeze({ renderResultsHome, paintPractices });
