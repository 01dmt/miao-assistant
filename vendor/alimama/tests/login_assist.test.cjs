const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const source = require("node:fs").readFileSync(require("node:path").join(__dirname,
  "../extension/unpacked/background.js"), "utf8");
function extension(url, challenge = false) {
  const opened = [];
  const env = {
    chrome: {
      tabs: {
        async create(tab) { opened.push(tab); return { id: 42 }; },
        async get(id) { assert.equal(id, 42); return { status: "complete", url }; },
      },
      scripting: { async executeScript() { return [{result: challenge}]; } },
    },
    sleep: async () => {}, myInstance: async () => "pin", URL,
  };
  vm.runInNewContext(source.slice(source.indexOf("function visibleChallenge"),
    source.indexOf("async function handle(job)")), env);
  return { opened, assist: env.assistLogin };
}
const job = {id: "test", to: "pin", loginAssist:"qianniu"};
test("login assist only accepts a pinned fixed destination, with a cooldown", async () => {
  const {assist, opened} = extension("https://qn.taobao.com/");
  for (const bad of [{to:"other"}, {loginAssist:"constructor"}, {url:"https://example.org/"}])
    assert.equal(await assist({...job, ...bad}), "unsupported");
  assert.equal(opened.length, 0);
  assert.equal(await assist(job), "landed");
  assert.equal(await assist(job), "cooldown");
  assert.equal(opened.length, 1);
  const url = new URL(opened[0].url);
  assert.equal(url.origin, "https://login.taobao.com");
  assert.equal(url.searchParams.get("redirectURL"), "https://qn.taobao.com/");
});
test("login assist stops on verification, foreign redirects and login timeout", async () => {
  for (const [url, challenge, expected] of [
    ["https://qn.taobao.com/", true, "challenge"],
    ["https://login.taobao.com/punish", false, "challenge"],
    ["https://taobao.com.example.org/", false, "manual"],
    ["https://login.taobao.com/member/login.jhtml", false, "manual"],
  ]) {
    const {assist, opened} = extension(url, challenge);
    assert.equal(await assist(job), expected);
    assert.equal(opened.length, 1);
  }
});
