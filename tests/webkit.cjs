/* Local-mode verification in a second browser engine. */
const assert = require("node:assert/strict");
const path = require("node:path");
const { webkit } = require("playwright");

async function main() {
  const browser = await webkit.launch();
  try {
    const page = await browser.newPage({viewport:{width:1440,height:900}});
    const errors = [];
    page.on("pageerror",error=>errors.push(error.message));
    const origin = "http://127.0.0.1:"+(process.env.PORT || 8011);
    let scans = 0;
    page.on("request",request=>{ if(request.method()==="POST" && request.url()===origin+"/analyze") scans++; });
    await page.goto(origin+"/#folder");
    assert.equal(await page.locator("#modeLabel").innerText(),"Local analysis");
    const left = await page.locator(".source-card").boundingBox();
    const right = await page.locator(".scan-ticket").boundingBox();
    assert.ok(right.x >= left.x + left.width && Math.abs(left.y-right.y)<3);
    const file = (name,buffer)=>({name,mimeType:"text/plain",buffer});
    await page.locator("#files").setInputFiles([
      file("review.py",Buffer.from("x = 1 / 0\n"+"pass\n".repeat(139))),
      file("Book.java",Buffer.from("class Book {}")),
      file("notes.txt",Buffer.from("skip"))
    ]);
    assert.equal(await page.locator("#sourceCount").innerText(),"2");
    await page.locator("#queueSearch").fill("Book");
    await page.locator("#queueSearch").press("Enter");
    await page.locator("#queueSearch").fill("");
    await page.locator("#queueKind").selectOption("Skipped");
    await page.getByRole("button",{name:"Remove notes.txt"}).click();
    assert.equal(await page.locator("#skipRow").isVisible(),false);
    await page.locator("#queueKind").selectOption("");
    await page.locator("#files").setInputFiles(file("large.py",Buffer.alloc(2000001,32)));
    assert.ok(await page.locator("#go").isDisabled());
    await page.locator("#queueSearch").fill("large");
    await page.getByRole("button",{name:"Remove large.py"}).click();
    assert.ok(await page.locator("#go").isEnabled());
    await page.locator("#go").click();
    await page.locator("#firstFinding").click();
    assert.equal(scans,1);
    await page.locator("#jumpLine").fill("139");
    await page.locator("#jumpLine").press("Enter");
    assert.equal(await page.locator("#source .selected .ln").innerText(),"139");
    assert.equal(await page.locator("#source .selected mark").count(),0);
    await page.locator("#jumpLine").fill("1");
    await page.locator("#jumpLine").press("Enter");
    assert.equal(await page.locator("#source .selected mark").innerText(),"0");
    await page.goto(origin+"/#paste");
    await page.setViewportSize({width:390,height:844});
    await page.locator("#pasteLanguage").selectOption("java");
    await page.locator("#pasteExample").click();
    assert.match(await page.locator("#code").inputValue(),/class Booking/);
    assert.ok(await page.locator("#pasteExample").isHidden());
    await page.locator("#go").click();
    await page.locator("#firstFinding").click();
    await page.locator(".inspector").getByText("String reference comparison",{exact:true}).first().waitFor();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    await page.goto(origin+"/#folder");
    await page.locator("#scanSetup").waitFor({state:"visible"});
    await page.setViewportSize({width:320,height:700});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
    if (process.env.CODEGUARD_SCREENSHOTS) await page.screenshot({path:path.join(process.env.CODEGUARD_SCREENSHOTS,"07-mobile-upload.png"),fullPage:true});
    assert.deepEqual(errors,[]);
    console.log("WebKit passed local folder and paste scans, size limits, filtered removal, marked and unmarked source jumps, and mobile reflow.");
  } finally { await browser.close(); }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
