const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const code = fs.readFileSync(path.join(__dirname, "../scripts/quiet_chrome/quiet.js"), "utf8");

function fixture() {
  const url = "chrome-extension://fake/miao-quiet.html";
  const tab = {id: 9, url};
  const host = {type:"normal", id: 1, state:"minimized", focused:false, tabs:[tab]};
  const event = { addListener() {} };
  const env = {
    inFlight: 0, state: {lastJob:0, connected:false},
    chrome: {
      storage: {session:{get:async()=>({}), set:async()=>{}, remove:async()=>{}}},
      runtime: {getURL: () => url}, alarms: {onAlarm:event},
      windows: {
        getAll: async () => env.windows,
        get: async () => host,
        create: async options => {
          assert.equal(options.state,"minimized");
          assert.equal(options.url, url);
          env.created++;
          env.windows.push(host);
          return host;
        }
      },
      tabs: {onRemoved:event, remove: async id => env.removed.push(id)}
    },
    created:0, removed:[], windows:[], sleep:async () => {}, setTimeout() {}, clearTimeout() {},
  };
  vm.runInNewContext(code, env);
  return {env, host, tab};
}

test("one window for simultaneous requests and no foreground fallback", async () => {
  const {env, host} = fixture();
  assert.deepEqual(await Promise.all([env.miaoWindowId(),env.miaoWindowId()]),[1,1]);
  assert.equal(env.created,1);
  await env.miaoCleanup();
  assert.deepEqual(env.removed,[9]);
  env.windows = [];
  host.state = "normal";
  await assert.rejects(env.miaoWindowId(),/unavailable/);
});

test("don't close a window while busy, after takeover or during navigation", async () => {
  const {env, host, tab} = fixture();
  await env.miaoWindowId();
  env.state.connected = true;
  await env.miaoCleanup();
  env.state.connected = false;
  env.inFlight = 1;
  await env.miaoCleanup();
  env.inFlight = 0;
  for (const changed of [{focused:true},{state:"normal"},{incognito:true},
        {tabs:[tab,{id:4}]},{tabs:[{...tab,pinned:true}]},{tabs:[{...tab,pendingUrl:"https://example.org/"}]},
        {tabs:[{id:7,url:"https://example.org/"}]}]) {
    env.chrome.windows.get = async () => ({...host,...changed});
    await env.miaoCleanup();
  }
  env.windows = [host];
  env.chrome.windows.get = async () => ({...host,tabs:[tab,{id:5}]});
  await env.miaoCleanup();
  assert.deepEqual(env.removed,[]);
});

test("reuse normal windows, never select incognito", async () => {
  const {env, host} = fixture();
  env.windows = [{...host,incognito:true}, {type:"normal",id:3,state:"normal",tabs:[{id:5}]}];
  assert.equal(await env.miaoWindowId(),3);
  assert.equal(env.created,0);
});
