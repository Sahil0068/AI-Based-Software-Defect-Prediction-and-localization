/* Run with Playwright and Chrome installed, against a hosted-mode test server. */
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");

async function main() {
  const browser = await chromium.launch({channel:"chrome", headless:true});
  const page = await browser.newPage({viewport:{width:1366,height:768}});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => { if(message.type()==="error") errors.push(message.text()); });
  const origin = process.env.CODEGUARD_TEST_URL || "http://127.0.0.1:8000";
  const sizes = [[1280,720],[1366,768],[1440,900],[1536,864],[1920,1080],[2560,1440],[768,1024],[390,844]];
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(),"codeguard-test-"));
  const tab = text => page.locator("#tabs").getByRole("button",{name:text,exact:true}).click();
  async function scan() {
    await page.locator("#consent").check();
    const response=page.waitForResponse(r=>r.url()===origin+"/analyze"&&r.request().method()==="POST");
    await page.locator("#go").click();
    assert.equal((await response).status(),200);
    await page.locator("#dash").waitFor({state:"visible"});
  }
  async function capture(name) {
    if (!process.env.CODEGUARD_SCREENSHOTS) return;
    await fs.mkdir(process.env.CODEGUARD_SCREENSHOTS,{recursive:true});
    await page.screenshot({path:path.join(process.env.CODEGUARD_SCREENSHOTS,name+".png"),animations:"disabled"});
  }
  async function checkAccessibility(label) {
    await page.addScriptTag({path:require.resolve("axe-core/axe.min.js")});
    const violations=await page.evaluate(async()=>{
      const result=await window.axe.run(document,{runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21aa"]}});
      return result.violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>({target:n.target,reason:n.failureSummary})).slice(0,4)}));
    });
    assert.deepEqual(violations,[],label+" accessibility issues: "+JSON.stringify(violations));
  }
  async function fits(label,width) {
    const actual=await page.evaluate(()=>document.documentElement.scrollWidth);
    assert.ok(actual<=width+1,label+" overflows at "+width+" by "+(actual-width)+" px");
  }
  try {
    await page.context().grantPermissions(["clipboard-read","clipboard-write"],{origin});
    await page.goto(origin);
    for(const [width,height] of sizes) {
      await page.setViewportSize({width,height});
      for(const route of ["home","projectOverview","benchmarkEvidence","projectRoadmap","folder","paste"]) {
        await page.goto(origin+"/#"+route);
        await page.locator(["folder","paste"].includes(route)?"#workflowPage":"#"+route).waitFor({state:"visible"});
        await fits(route,width);
        if(width>=1280&&route==="projectOverview"){
          assert.equal(await page.locator(".team article").evaluateAll(els=>new Set(els.map(e=>e.offsetTop)).size),1);
        }
      }
    }
    await page.setViewportSize({width:1366,height:768});await page.goto(origin+"/#home");
    await capture("01-home");
    await checkAccessibility("Home");
    await page.locator('[data-sample="java"]').click();
    assert.match(await page.locator("#sampleCode").innerText(),/class Booking/);
    await page.locator('[data-sample="py"]').click();
    await page.locator("#trySample").click();
    await page.getByRole("link",{name:"Skip to content"}).focus();
    await page.keyboard.press("Enter");
    assert.equal(await page.evaluate(()=>location.hash),"#paste");
    await page.locator("#go").click();
    await page.getByRole("alert").filter({hasText:"confirm"}).waitFor();
    await scan();
    await capture("02-scan-overview");
    await checkAccessibility("Scan overview");
    await tab("Functions");await page.locator("[data-func]").first().click();
    await page.getByText(/Experimental rankings/).waitFor();
    await tab("Findings");await page.locator("#list [data-issue]").first().click();
    await page.locator(".compare .added").waitFor();
    await page.getByText("How to test this change",{exact:true}).click();
    await page.getByText(/Call the function twice/).waitFor();
    await page.getByRole("button",{name:"Copy suggested edit"}).click();
    assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/users=None/);
    await page.getByRole("button",{name:"Copy source",exact:true}).click();
    assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),await page.locator("#code").inputValue());
    await capture("03-source-review");
    await checkAccessibility("Source review");
    const boxes=await Promise.all([".file-pane",".viewer",".inspector"].map(s=>page.locator(s).boundingBox()));
    assert.ok(boxes[0].x < boxes[1].x && boxes[1].x < boxes[2].x && Math.abs(boxes[0].y-boxes[2].y)<2,"desktop three-pane editor");
    await page.locator("#treeSearch").fill("missing");
    await page.getByText("No matching files.").waitFor();
    await page.locator("#treeSearch").fill("");
    await tab("Overview");
    await page.locator("#severityKeys button[data-level=medium]").click();
    assert.match(await page.locator("#overviewSelection").innerText(),/medium/);
    await page.locator("#overviewSelection").click();
    await page.locator("#categoryBars button").first().click();
    await page.locator("#resultFileRows button").first().click();
    await page.locator("#source .selected").waitFor();
    await tab("Overview");
    await page.locator("#overviewSelection").click();
    await tab("Details");
    await page.locator("#expand").click();await page.locator(".expanded").waitFor();
    for(const key of ["Tab","Shift+Tab"]) {
      for(let i=0;i<20;i++) {
        await page.keyboard.press(key);
        assert.ok(await page.evaluate(()=>!!document.activeElement.closest("dialog[open]")),"focus remains inside expanded viewer");
      }
    }
    await page.keyboard.press("Escape");assert.equal(await page.locator(".expanded").count(),0);
    assert.equal(await page.evaluate(()=>document.activeElement.id),"expand");
    await page.locator("#editScan").click();
    await page.locator("#returnReport").click();
    await page.locator("#editScan").click();
    await page.locator("#pasteLanguage").selectOption("java");
    await page.locator("#code").fill('class Demo {\n public void run(String s) {\n if (s == "ready") {\n }\n }\n}');
    await scan();await tab("Findings");await page.locator("#list [data-issue]").click();
    assert.match(await page.locator(".compare .added").innerText(),/\.equals\(s\)/);
    await page.goto(origin+"/#folder");
    await capture("04-upload");
    await checkAccessibility("Upload");
    const project=path.join(temporary,"project");
    await fs.mkdir(path.join(project,"nested"),{recursive:true});
    await fs.writeFile(path.join(project,"nested","example.py"),"x = 1 / 0\n".repeat(130));
    await fs.writeFile(path.join(project,"empty.py"),"");
    await fs.writeFile(path.join(project,"notes.txt"),"Unsupported");
    await page.locator("#folder").setInputFiles(project);
    await page.locator("[data-meta]").first().click();
    await page.getByRole("button",{name:/\d+ lines/}).first().waitFor();
    await page.locator("#files").setInputFiles({name:"Extra.java",mimeType:"text/plain",buffer:Buffer.from("class Extra {}")});
    await page.locator("#dropZone").evaluate(zone=>{
      const dt=new DataTransfer();dt.items.add(new File(["pass"],"drop.py"));
      zone.dispatchEvent(new DragEvent("drop",{bubbles:true,cancelable:true,dataTransfer:dt}));
    });
    await page.getByRole("button",{name:"Remove drop.py",exact:true}).click();
    await page.locator("#files").setInputFiles({name:"Extra.java",mimeType:"text/plain",buffer:Buffer.from("class Extra {}")});
    assert.match(await page.locator("#dropStatus").innerText(),/1 duplicate/);
    assert.equal(await page.locator("#sourceCount").innerText(),"3");
    assert.equal(await page.locator("#skipCount").innerText(),"1");
    await page.locator("#queueKind").selectOption("Skipped");
    assert.equal(await page.locator(".selection-row").count(),1);
    assert.match(await page.locator(".selection-row").innerText(),/notes.txt/);
    await page.locator("#queueKind").selectOption("");
    await page.locator("#queueSearch").fill("nested");
    assert.equal(await page.locator(".selection-row").count(),1);
    assert.match(await page.locator(".selection-row").innerText(),/example.py/);
    await checkAccessibility("Selected files");
    await capture("06-selected-files");
    await scan();assert.match(await page.locator("#scanSummary").innerText(),/4 selected · 3 analysed · 1 skipped/);
    await page.locator("#firstFinding").click();
    await page.locator("#jumpLine").fill("130");
    await page.locator("#jumpLine").press("Enter");
    assert.equal(await page.locator("#source .selected .ln").innerText(),"130");
    await tab("Findings");await page.locator("#search").fill("example.py");
    await page.locator('button[data-page="1"]').click();await page.locator("#list [data-issue]").first().click();
    assert.equal(await page.locator("#source .selected .ln").innerText(),"41");
    await page.getByRole("button",{name:"Next issue",exact:true}).click();
    assert.equal(await page.locator("#source .selected .ln").innerText(),"42");
    await page.getByRole("button",{name:"Previous issue",exact:true}).click();
    await page.locator('button[data-sourcepage="1"]').click();
    assert.equal(await page.locator("#source .line").first().locator(".ln").innerText(),"121");
    await tab("Hotspots");await page.locator("#search").fill("empty.py");await page.locator("[data-file]").click();
    await page.getByText("Empty file · 0 source lines").waitFor();
    const download=page.waitForEvent("download");await page.locator("#downloadReport").click();
    const csvFile=await (await download).path(),csv=await fs.readFile(csvFile,"utf8");
    assert.equal(csv.split('\r\n').filter(x=>x.startsWith('"Finding",')).length,130);
    assert.ok(csv.includes("Unsupported file type"));
    for(const [width,height] of sizes){
      await page.setViewportSize({width,height});
      for(const name of ["Overview","Hotspots","Code health","Refactoring targets","Architecture","Functions","Findings","Risk Drift","Details"]){
        await tab(name);await fits(name,width);
      }
    }
    await page.locator("#editScan").click();
    await page.locator("#clear").click();assert.equal(await page.locator(".selection-row").count(),0);
    await page.setViewportSize({width:1366,height:768});
    const manyFiles=Array.from({length:500},(_,i)=>({
      name:"module_"+String(i).padStart(3,"0")+".py",mimeType:"text/plain",buffer:Buffer.from("pass\n")
    }));
    await page.locator("#files").setInputFiles(manyFiles);
    await scan();
    const rows=page.locator("#resultFileRows button");
    assert.equal(await rows.count(),40);
    assert.equal(await page.locator("#filePageStatus").innerText(),"Files 1–40 of 500");
    for(let i=0;i<12;i++) await page.locator("#nextFiles").click();
    assert.equal(await rows.count(),20);
    assert.equal(await page.locator("#filePageStatus").innerText(),"Files 481–500 of 500");
    assert.ok(await page.locator("#nextFiles").isDisabled());
    await page.locator("#resultFileSearch").fill("module_498");
    assert.equal(await rows.count(),1);
    await rows.first().click();await page.locator("#source .line").first().waitFor();
    assert.match(await page.locator(".viewer").innerText(),/module_498/);
    await page.locator(".brand").click();
    await page.locator("#home").waitFor({state:"visible"});
    await page.locator("#newScan").click();
    await page.locator("#scanSetup").waitFor({state:"visible"});
    assert.equal(await page.evaluate(()=>document.activeElement.id),"workflowTitle");
    await page.locator("#returnReport").click();
    await page.locator("#dash").waitFor({state:"visible"});
    console.log("Verified a 500-file scan, bounded report rows, cross-page search and report restoration.");
    await page.goto(origin+"/#paste");
    await page.locator("#code").fill("result = 1 / 0");
    let release, entered;
    const waiting=new Promise(ok=>entered=ok);
    const hold=new Promise(ok=>release=ok);
    await page.route("**/analyze",async route=>{entered();await hold;await route.abort().catch(()=>{});});
    await page.locator("#consent").check(); await page.locator("#go").click(); await waiting;
    await page.locator("#cancelScan").click(); release();
    assert.ok(await page.locator("#go").isEnabled());
    assert.match(await page.locator("#status").innerText(),/Stopped waiting/);
    await page.unroute("**/analyze");
    await page.route("**/analyze",r=>r.fulfill({status:200,contentType:"text/html",body:"Server unavailable"}));
    await page.locator("#go").click();
    await page.getByRole("alert").filter({hasText:"did not return a report"}).waitFor();
    await page.unroute("**/analyze");
    await page.emulateMedia({reducedMotion:"reduce"});
    await page.setViewportSize({width:320,height:640});
    await page.goto(origin+"/#home"); await fits("narrow/zoom reflow",320);
    await capture("05-mobile");
    const degraded=await browser.newContext({serviceWorkers:"block"});
    try {
      await degraded.route("**/results.js",r=>r.fulfill({contentType:"text/javascript",body:"/* Optional charts unavailable */"}));
      const fallback=await degraded.newPage();
      await fallback.goto(origin+"/#paste");
      await fallback.locator("#code").fill("value = 5 / 0");
      await fallback.locator("#consent").check();
      await fallback.locator("#go").click();
      await fallback.locator("#overviewNotice").waitFor({state:"visible"});
      await fallback.locator("#tabs").getByRole("button",{name:"Findings",exact:true}).click();
      await fallback.locator("#list [data-issue]").first().click();
      await fallback.locator("#source .expression").waitFor();
      const exportEvent=fallback.waitForEvent("download");
      await fallback.locator("#downloadReport").click();
      const exported=await fs.readFile(await (await exportEvent).path(),"utf8");
      assert.ok(exported.includes("Division by a literal zero"));
      assert.ok(exported.includes("Exercise the calculation with zero"));
      console.log("Verified findings, localization and CSV with the optional chart module unavailable.");
    } finally { await degraded.close(); }
    assert.deepEqual(errors.filter(e=>!e.includes("ERR_ABORTED")),[]);
    console.log("Passed six routes, nine results views, eight viewport sizes plus 320px reflow, consent, paste, uploads, source navigation and CSV.");
  } finally {await browser.close();await fs.rm(temporary,{recursive:true,force:true});}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
