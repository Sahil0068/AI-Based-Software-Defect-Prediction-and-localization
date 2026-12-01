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

window.CodeGuardResults = Object.freeze({ renderResultsHome });
