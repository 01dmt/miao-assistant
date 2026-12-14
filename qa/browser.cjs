const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const out = process.argv[2];
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const profile = path.join(out, "chrome-profile");
const rawDownloads = path.join(out, "chrome-downloads");
fs.mkdirSync(rawDownloads);
const args = [
  "--headless=new", "--no-sandbox", "--remote-debugging-pipe",
  "--disable-gpu", "--use-mock-keychain", "--password-store=basic",
  "--disable-background-networking", "--disable-component-update",
  "--disable-domain-reliability", "--disable-sync", "--disable-extensions",
  "--disable-default-apps", "--disable-crash-reporter", "--disable-breakpad",
  "--no-first-run", "--no-default-browser-check", "--no-proxy-server",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
  "--lang=zh-CN", "--window-size=1440,1000",
  `--user-data-dir=${profile}`, "about:blank",
];
const browser = spawn(chrome, args, {stdio: ["ignore", "ignore", "inherit", "pipe", "pipe"]});
const input = browser.stdio[3];
let buffer = "";
let id = 0;
const pending = new Map();
const events = [];
browser.stdio[4].setEncoding("utf8").on("data", chunk => {
  buffer += chunk;
  let boundary;
  while ((boundary = buffer.indexOf("\0")) !== -1) {
    const message = JSON.parse(buffer.slice(0, boundary));
    buffer = buffer.slice(boundary + 1);
    if (message.id) {
      const callback = pending.get(message.id);
      pending.delete(message.id);
      if (callback) callback(message);
    } else if (message.method?.includes("download")) {
      events.push(message);
    }
  }
});
input.on("error", () => {});

function cmd(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const request = {id: ++id, method, params, sessionId};
    const timeout = setTimeout(() => {
      pending.delete(request.id);
      reject(new Error("CDP timed out at " + method));
    }, 5000);
    pending.set(request.id, reply => {
      clearTimeout(timeout);
      if (reply.error) reject(new Error(method + " " + JSON.stringify(reply.error)));
      else resolve(reply.result);
    });
    input.write(JSON.stringify(request) + "\0");
  });
}

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function until(action, label) {
  const start = Date.now();
  while (Date.now() - start < 4500) {
    const result = await action();
    if (result) return result;
    await delay(60);
  }
  throw new Error("Timed out waiting for " + label);
}

function snapshot(mode) {
  const root = document.querySelector("#viewRoot");
  const table = root.querySelector("table.hourly-main-table");
  const rows = Array.from(table?.querySelectorAll("tbody tr") || []);
  const current = mode === "daily"
    ? rows.find(row => row.innerText.includes("2026-11-26")) || rows[0]
    : rows.find(row => row.innerText.includes("10:00")) || rows.at(-1);
  const headerCells = Array.from(table?.querySelectorAll("thead tr:first-child th") || []);
  const values = Array.from(current?.cells || [], cell => cell.innerText.trim());
  const extract = (cells, values) => Object.fromEntries(cells.map((cell, idx) => {
    let key = cell.innerText.replace(/\s+/g, "").trim();
    if (key.includes("ROI")) {
      if (key.includes("直通车") || key.includes("直通")) key = "直通车ROI";
      else if (key.includes("人群")) key = "人群ROI";
      else if (key.includes("全站")) key = "全站ROI";
      else key = "ROI";
    } else if (key.includes("费比")) key = "费比";
    return [key, values[idx] || ""];
  }));
  const scopedRow = root.querySelector(mode === "daily"
    ? 'tr[data-daily-paid-date="2026-11-26"]' : 'tr[data-paid-hour="10:00"]');
  const paidHeaders = Array.from(scopedRow?.closest("table").querySelectorAll("thead tr:first-child th") || []);
  const paidValues = Array.from(scopedRow?.cells || [], cell => cell.innerText.trim());
  const headers = {...extract(headerCells, values), ...extract(paidHeaders, paidValues)};
  return {
    item: root.querySelector(".item-head .card-sub")?.innerText || "",
    text: root.innerText,
    rowSource: current?.cells?.[0]?.title || "",
    headers, headerCells: headerCells.map(c => c.innerText), cells: values,
    kpis: Object.fromEntries(Array.from(root.querySelectorAll(".paid-header-metrics .mini-kpi"), elem => [
      elem.querySelector(".mini-kpi-label")?.innerText,
      elem.querySelector(".mini-kpi-val")?.innerText,
    ])),
    export: Array.from(root.querySelectorAll("button,a"), elem => ({
      id: elem.id, text: elem.innerText.trim(), href: elem.getAttribute("href"),
    })).filter(elem => /导出|下载|export|csv/i.test(elem.text + elem.id + elem.href)),
  };
}

async function run() {
  const version = await cmd("Browser.getVersion");
  await cmd("Browser.setDownloadBehavior", {behavior: "allowAndName",
    downloadPath: rawDownloads, eventsEnabled: true});
  const outputs = {version, cases: {}};
  const scenarios = JSON.parse(fs.readFileSync(path.join(out, "browser-cases.json"), "utf8"));
  for (const {name, url} of scenarios) {
    const {targetId} = await cmd("Target.createTarget", {url: "about:blank"});
    const {sessionId} = await cmd("Target.attachToTarget", {targetId, flatten: true});
    const result = outputs.cases[name] = {};
    const send = (method, params) => cmd(method, params, sessionId);
    const evaluate = async expression => {
      const reply = await send("Runtime.evaluate", {expression, returnByValue: true});
      if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.exception?.description || expression);
      return reply.result.value;
    };
    const click = async selector => {
      if (!await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true; })()`)) {
        throw new Error("Missing button " + selector);
      }
    };
    const capture = mode => evaluate(`(${snapshot.toString()})(${JSON.stringify(mode)})`);
    async function download(mode, selector) {
      const start = events.length;
      await click(selector);
      const event = await until(() => {
        const current = events.slice(start);
        const begin = current.find(m => m.method === "Browser.downloadWillBegin");
        return begin && current.find(m => m.method === "Browser.downloadProgress" &&
          m.params.guid === begin.params.guid && m.params.state === "completed") && begin.params;
      }, mode + " download completed");
      const dest = name + "-" + mode + ".csv";
      fs.copyFileSync(path.join(rawDownloads, event.guid), path.join(out, dest));
      result[mode + "Download"] = event;
      result[mode + "File"] = dest;
    }
    try {
      await send("Page.enable");
      result.initialReady = await evaluate("document.readyState");
      await send("Page.addScriptToEvaluateOnNewDocument", {
        source: 'localStorage.setItem("miao_guide_dismissed", "1");',
      });
      result.navigation = await send("Page.navigate", {url});
      await until(() => evaluate('Boolean(document.querySelector("#hourlyModeToggle"))'), "hourly DOM");
      result.cumulative = await capture("cumulative");
      if (result.cumulative.export.length) {
        const control = result.cumulative.export.find(el => /导出|csv|export/i.test(el.text + el.id + el.href));
        if (control?.id) await download("hourly", "#" + control.id);
      }
      await click('#hourlyModeToggle button[data-mode="delta"]');
      await until(() => evaluate('Boolean(document.querySelector("#hourlyModeToggle button[data-mode=delta].active"))'), "hourly delta DOM");
      result.delta = await capture("delta");
      if (["normal", "rounding", "gap", "zero_spend"].includes(name)) {
        const image = await send("Page.captureScreenshot", {format: "png"});
        fs.writeFileSync(path.join(out, name + "-hourly.png"), Buffer.from(image.data, "base64"));
      }
      await click('.nav-item[data-tab="watched_daily"]');
      await until(() => evaluate('Boolean(document.querySelector("#dailyRangeToggle"))'), "daily DOM");
      result.daily = await capture("daily");
      if (result.daily.export.some(el => el.id === "exportDailyTableBtn")) {
        await download("daily", "#exportDailyTableBtn");
      }
      if (["normal", "rounding", "gap", "zero_spend"].includes(name)) {
        const image = await send("Page.captureScreenshot", {format: "png"});
        fs.writeFileSync(path.join(out, name + "-daily.png"), Buffer.from(image.data, "base64"));
      }
    } catch (error) {
      result.error = String(error);
      result.state = await evaluate('({ url: location.href, ready: document.readyState, root: document.body?.innerText?.slice(0, 2000) })')
        .catch(err => String(err));
      console.error(name, error);
    } finally {
      await cmd("Target.closeTarget", {targetId});
      fs.writeFileSync(path.join(out, "browser.json"), JSON.stringify(outputs, null, 2));
    }
  }
  await cmd("Browser.close").catch(() => {});
  if (Object.values(outputs.cases).some(row => row.error)) process.exitCode = 1;
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => browser.kill());
