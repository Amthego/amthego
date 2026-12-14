// Drives docs/device_approve.html in Chromium with a virtual FIDO2 key
// (CDP WebAuthn), for sdk/python/test_device_browser_live.py.
// Usage: node scripts/device_browser.js <page_url>
// stdin, one JSON per line: {"cmd":"register","approver":..} | {"cmd":"press","approval_id":..,"args_sha256":..}
// stdout: one JSON per line.
const { chromium } = require("playwright");
const readline = require("readline");

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  await cdp.send("WebAuthn.addVirtualAuthenticator", { options: {
    protocol: "ctap2", transport: "usb", hasResidentKey: false, hasUserVerification: false,
    isUserVerified: false, automaticPresenceSimulation: true } });
  await page.goto(process.argv[2]);
  const rl = readline.createInterface({ input: process.stdin });
  for await (const line of rl) {
    const m = JSON.parse(line);
    let out;
    try {
      if (m.cmd === "register") {
        await page.fill("#approver", m.approver);
        out = await page.evaluate(() => register());
      } else if (m.cmd === "press") {
        await page.fill("#approval_id", m.approval_id);
        await page.fill("#args_sha256", m.args_sha256 || "");
        out = await page.evaluate(() => press());
      } else break;
    } catch (e) { out = { error: String(e) }; }
    process.stdout.write(JSON.stringify(out) + "\n");
  }
  await browser.close();
})();
