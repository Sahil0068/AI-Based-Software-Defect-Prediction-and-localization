/* Result overview and navigation share the current scan and its source viewer. */
const severityColors = {critical:'#ef5968', high:'#ff905a', medium:'#f1c04d', low:'#50c396'};
let overviewFilter = null;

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
        '<button type="button" data-category="'+esc(category)+'"><span>'+esc(category)+'</span><b>'+count+'</b><i><em style="width:'+100*count/ordered[0][1]+'%"></em></i></button>'
    ).join('') || '<p class="muted">No findings to group by category.</p>';
    for (const button of document.querySelectorAll('#severityKeys button,#categoryBars button')) {
        button.onclick = () => {
            const key = button.dataset.level ? 'severity' : 'category';
            const value = button.dataset.level || button.dataset.category;
            overviewFilter = overviewFilter?.value === value ? null : {key,value};
            renderResultFiles();
        };
    }
}

function renderResultFiles() {
    const query = $('#resultFileSearch').value.trim().toLowerCase();
    const kind = $('#resultFileKind').value;
    const matches = item => (!overviewFilter || item[overviewFilter.key] === overviewFilter.value) &&
        (kind === 'all' || item.kind === kind);
    const ranked = data.files.map(file => {
        const issues = data.findings.filter(item => item.file === file.name);
        return {file,issues,visible:issues.filter(matches)};
    }).filter(({file,issues,visible}) => file.name.toLowerCase().includes(query) &&
        (kind === 'clear' ? !issues.length && !overviewFilter : visible.length || kind === 'all' && !overviewFilter));
    const order = Object.keys(severityColors);
    const rank = issues => Math.min(...issues.map(i=>order.indexOf(i.severity)), order.length);
    ranked.sort((a,b)=>rank(a.visible)-rank(b.visible)||b.visible.length-a.visible.length||a.file.name.localeCompare(b.file.name));
    $('#resultFileRows').innerHTML = ranked.map(({file,issues,visible},idx) => {
        const severity = order[rank(visible)];
        return '<button type="button" data-result-row="'+idx+'"><span class="row-language">'+sourceIcon(file.language==='Java'?'java':'py')+'</span><span class="result-file-name"><strong>'+esc(file.name.split('/').pop())+'</strong><small>'+esc(file.name)+' · '+esc(file.language)+' · '+issueCount(issues.length)+'</small></span><span class="file-severity" style="color:'+(severityColors[severity]||'#a7b8c9')+'">'+(severity||'No findings')+'</span><span aria-hidden="true">›</span></button>';
    }).join('') || '<p>No files match this selection.</p>';
    $('#overviewSelection').textContent = overviewFilter ? 'Showing '+overviewFilter.value+' · Clear' : 'Clear filters';
    $('#overviewSelection').hidden = !overviewFilter && !query && kind==='all';
    document.querySelectorAll('#severityKeys button,#categoryBars button').forEach(b=>b.setAttribute('aria-pressed',String(!!overviewFilter && overviewFilter.value===(b.dataset.level||b.dataset.category))));
    for(const row of document.querySelectorAll('[data-result-row]')) row.onclick = () => {
        const {file,visible} = ranked[Number(row.dataset.resultRow)];
        showDashboardView('reviewWorkspace');
        $('#treeSearch').value='';
        $('#severityFilter').value=overviewFilter?.key==='severity'?overviewFilter.value:'all';
        $('#categoryFilter').value=overviewFilter?.key==='category'?overviewFilter.value:'all';
        if (visible.length) {
            $('#fileFilter').value=file.name;
            renderReviewIssueList();
            selectReviewFinding(visible[0],false);
        } else selectReviewFile(file.name);
        $('#reviewEditor').scrollIntoView({block:'start'});
    };
}

function resetOverviewFilters() {
    overviewFilter=null;
    $('#resultFileSearch').value='';
    $('#resultFileKind').value='all';
    renderResultFiles();
}
function renderResultsHome(scan) {
    renderResultCharts(scan);
    $('#resultFileSearch').oninput=renderResultFiles;
    $('#resultFileKind').onchange=renderResultFiles;
    $('#overviewSelection').onclick=resetOverviewFilters;
    resetOverviewFilters();
}

function paintPractices(file) {
    for (const practice of file.practices || []) {
        const row = $('#reviewCode').querySelector('[data-source-line="'+practice.line+'"]');
        if (!row || row.classList.contains('has-finding')) continue;
        row.classList.add('practice-line');
        row.title=practice.message;
        row.querySelector('.line-marker').textContent='✓';
        row.setAttribute('aria-label','Line '+practice.line+', '+practice.message);
        row.onclick=()=>{
            reviewActiveFinding=null;
            showReviewEmpty(practice.message);
            $('#issueEmpty h3').textContent='Identified coding practice';
            $('#issuePosition').textContent='Line '+practice.line;
            renderReviewIssueList();
        };
    }
}


window.CodeGuardResults = Object.freeze({ renderResultsHome, paintPractices });
