// 千牛评价只读桥：离线白名单判定测试（不联网、不发任何真实请求）。
// 做法和 tests/test_extension_release.py 一致：从 background.js 里原样取出「放行规则」那一段，
// 在沙箱里跑 allowed()，逐条核对放行 / 拒绝。
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const BACKGROUND = path.join(__dirname, "..", "extension", "unpacked", "background.js");
const START = "// ---- 放行规则开始";
const END = "// ---- 放行规则结束";

function loadRules() {
  const source = fs.readFileSync(BACKGROUND, "utf8");
  const from = source.indexOf(START);
  const to = source.indexOf(END);
  assert.ok(from >= 0 && to > from, "background.js 里找不到放行规则段落的开始/结束标记");
  const block = source.slice(from, to);
  const sandbox = { URL };
  vm.createContext(sandbox);
  vm.runInContext(`${block}\nthis.rules = { SITES, allowed, isPage };`, sandbox, { filename: "rules-block.js" });
  return sandbox.rules;
}

const { SITES, allowed } = loadRules();

const LAUNCH = "https://qn.taobao.com/robots.txt";
const REVIEW_HOST = "https://h5api.m.taobao.com";
const REVIEW_PATH = "/h5/mtop.rm.sellercenter.list.data.pc/1.0/";
// 真实 mtop 请求一定带查询串（jsv / appKey / t / sign / api / v / type / dataType），签名由命令行算好放进来。
const MT_QUERY = "?jsv=2.7.2&appKey=12574478&t=1700000000000&sign=deadbeef&api=mtop.rm.sellercenter.list.data.pc"
  + "&v=1.0&type=originaljson&dataType=json";
const REVIEW_URL = REVIEW_HOST + REVIEW_PATH + MT_QUERY;

function job(over) {
  return {
    id: "job-1",
    launch: LAUNCH,
    url: REVIEW_URL,
    method: "POST",
    body: "pageNo=1&pageSize=20&type=1",
    form: true,
    ...over,
  };
}

test("放行：千牛评价列表的唯一精确 POST", () => {
  assert.equal(allowed(job()), true);
  assert.equal(allowed(job({ url: REVIEW_HOST + REVIEW_PATH })), true, "不带查询串也放行");
  assert.equal(allowed(job({ form: false, body: '{"pageNo":1}' })), true, "form 只决定发法，不影响放行判定");
  assert.equal(allowed(job({ body: "x".repeat(200000) })), true, "200000 字节正好在限制内");
});

test("拒绝：错误方法（GET / PUT / DELETE / PATCH / HEAD / OPTIONS / TRACE 与缺省 method）", () => {
  for (const method of ["GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE"]) {
    assert.equal(allowed(job({ method })), false, `${method} 必须被拒绝`);
  }
  assert.equal(allowed(job({ method: undefined })), false, "没写 method 按 GET 处理，POST_ONLY 平台必须拒绝");
});

test("拒绝：错误域名（近似域名、别的接口域、http 明文）", () => {
  const hosts = [
    "https://h5api.m.taobao.com.evil.example",
    "https://h5api.m.taobao.com.cn",
    "https://evil.example.com",
    "https://h5api.m.tmall.com",
    "https://sycm.taobao.com",
    "https://qn.taobao.com.evil.example",
    "http://h5api.m.taobao.com",
  ];
  for (const host of hosts) {
    assert.equal(allowed(job({ url: host + REVIEW_PATH + MT_QUERY })), false, host);
  }
});

test("拒绝：非白名单路径（回复 / 解释 / 举报 / 投诉 / analyze.data / 版本号 / 路径穿越）", () => {
  const paths = [
    "/h5/mtop.rm.sellercenter.list.data.pc/1.0",                       // 少了结尾斜杠
    "/h5/mtop.rm.sellercenter.list.data.pc/2.0/",                      // 版本号不对
    "/h5/mtop.rm.sellercenter.list.data.pc/1.0/reply/",                // 评价回复
    "/h5/mtop.rm.sellercenter.reply/1.0/",
    "/h5/mtop.rm.sellercenter.explain/1.0/",                           // 解释
    "/h5/mtop.rm.sellercenter.report/1.0/",                            // 举报
    "/h5/mtop.rm.sellercenter.appeal/1.0/",                            // 投诉
    "/h5/mtop.rm.sellercenter.analyze.data/1.0/",                      // analyze.data
    "/h5/mtop.rm.sellercenter.list.data.pc/1.0/analyze.data/",
    "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.disputelistv2/1.0/",
    "/h5/mtop.taobao.rate.detaillist.get/1.0/",
    // URL 会把 .. 规范化掉，穿越后落在别的路径上，照样不在清单里
    "/h5/mtop.rm.sellercenter.list.data.pc/1.0/../reply/",
    "/h5/mtop.rm.sellercenter.list.data.pc/1.0/../../mtop.taobao.rate.update/1.0/",
  ];
  for (const p of paths) {
    assert.equal(allowed(job({ url: REVIEW_HOST + p + MT_QUERY })), false, p);
  }
});

test("拒绝：请求体不是字符串或过大", () => {
  assert.equal(allowed(job({ body: undefined })), false);
  assert.equal(allowed(job({ body: { pageNo: 1 } })), false);
  assert.equal(allowed(job({ body: ["pageNo"] })), false);
  assert.equal(allowed(job({ body: "x".repeat(200001) })), false, "超过 200000 字节必须拒绝");
});

test("cookie：只读三个令牌，其余一律拒绝", () => {
  for (const name of ["_m_h5_tk", "_m_h5_tk_enc", "_tb_token_"]) {
    assert.equal(allowed({ launch: LAUNCH, cookie: name }), true, name);
  }
  for (const name of ["cookie2", "sgcookie", "unb", "tracknick", "cna"]) {
    assert.equal(allowed({ launch: LAUNCH, cookie: name }), false, `${name} 不在千牛评价平台的登记里`);
  }
});

test("cookie：配了 COOKIE_URL 的只有千牛评价这一项，且指向接口本站", () => {
  assert.equal(SITES[LAUNCH].COOKIE_URL, "https://h5api.m.taobao.com/");
  const url = new URL(SITES[LAUNCH].COOKIE_URL);
  assert.equal(url.origin, REVIEW_HOST, "只能读评价接口自己所在的域名");
  assert.equal(url.pathname, "/", "只到站点根，不指向任何具体接口");
  for (const [launch, site] of Object.entries(SITES)) {
    if (launch === LAUNCH) continue;
    assert.equal(site.COOKIE_URL, undefined, `${launch} 不应该配 COOKIE_URL`);
  }
});

test("cookie：COOKIE_URL 不放宽名字白名单，HttpOnly 仍只在发射台本站读", () => {
  // COOKIE_URL 只决定「去哪个域名查」，能查哪些名字仍然由 COOKIES 决定
  assert.deepEqual([...SITES[LAUNCH].COOKIES].sort(), ["_m_h5_tk", "_m_h5_tk_enc", "_tb_token_"].sort());
  for (const name of ["cookie2", "unb", "tracknick", "sgcookie", "cna", "_tb_token_enc"]) {
    assert.equal(allowed({ launch: LAUNCH, cookie: name }), false, `${name} 不在千牛评价平台的登记里`);
  }
  // 别的平台一个都没配 COOKIE_URL：unb 这类 HttpOnly 名字的读取范围一点没变
  const item = SITES["https://item.taobao.com/robots.txt"];
  assert.ok(item.HTTPONLY.includes("unb"));
  assert.equal(item.COOKIE_URL, undefined);
  for (const site of Object.values(SITES)) {
    for (const name of site.HTTPONLY || []) {
      assert.ok(site.COOKIES.includes(name), `HTTPONLY 里的 ${name} 必须同时在 COOKIES 白名单里`);
    }
  }
});

test("拒绝：未登记的发射台", () => {
  assert.equal(allowed(job({ launch: "https://qn.taobao.com/home.htm" })), false, "只认登记的 robots.txt 发射台");
  assert.equal(allowed(job({ launch: "https://qianniu.taobao.com/robots.txt" })), false);
  assert.equal(allowed(job({ launch: "" })), false);
  assert.equal(allowed({ launch: LAUNCH, cookie: undefined, url: "not a url", method: "POST", body: "x" }), false);
});

test("已知同源行为：发射台自己域名上的同名路径仍受 POSTS 精确路径约束", () => {
  // 沿用既有规则：POST 的域名可以是发射台本身。qn.taobao.com 上并不存在这个路径（404），
  // 而路径仍然必须精确命中 POSTS，所以没有额外的写入面。
  assert.equal(allowed(job({ url: "https://qn.taobao.com" + REVIEW_PATH, form: true })), true);
  assert.equal(allowed(job({ url: "https://qn.taobao.com/h5/mtop.rm.sellercenter.reply/1.0/" })), false);
});

test("回归：既有五个平台的放行规则一条没变", () => {
  const myseller = "https://myseller.taobao.com/robots.txt";
  for (const p of [
    "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.statistic/1.0/",
    "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.indecator/1.0/",
    "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.disputelistv2/1.0/",
  ]) {
    assert.equal(allowed({ launch: myseller, url: "https://h5api.m.taobao.com" + p, method: "GET" }), true, p);
  }
  assert.equal(
    allowed({ launch: myseller, url: "https://h5api.m.taobao.com/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.agree/1.0/", method: "GET" }),
    false, "同意退款等写接口仍然拒绝");

  const one = "https://one.alimama.com/index.html";
  assert.equal(allowed({ launch: one, url: "https://one.alimama.com/report/query.json", method: "POST", body: "{}" }), true);
  assert.equal(allowed({ launch: one, url: "https://one.alimama.com/adgroup/updatePart.json", method: "POST", body: "{}" }), false, "关停广告仍然拒绝");

  const dmp = "https://dmp.taobao.com/robots.txt";
  assert.equal(allowed({ launch: dmp, url: "https://dmp.taobao.com/api_2/analysis/tag/list", method: "GET" }), true);
  assert.equal(allowed({ launch: dmp, url: "https://dmp.taobao.com/api_2/analysis/tag/create", method: "GET" }), false);

  const sycm = "https://sycm.taobao.com/robots.txt";
  assert.equal(allowed({ launch: sycm, url: "https://sycm.taobao.com/cc/item/title/word/list.json", method: "GET" }), true);
  assert.equal(allowed({ launch: sycm, url: "https://sycm.taobao.com/cc/item/title/word/delete.json", method: "GET" }), false);

  const item = "https://item.taobao.com/robots.txt";
  assert.equal(allowed({ launch: item, url: "https://h5api.m.taobao.com/h5/mtop.taobao.rate.detaillist.get/1.0/", method: "GET" }), true);
  assert.equal(allowed({ launch: item, url: "https://item.taobao.com/item.htm?id=123", method: "GET" }), true);
  assert.equal(allowed({ launch: item, url: "https://item.taobao.com/item.htm?id=abc", method: "GET" }), false);
  // 竞品评价平台没有 POSTS，所以千牛评价的 POST 在它下面依然被拒：两个平台的清单互不串门
  assert.equal(allowed({ launch: item, url: REVIEW_URL, method: "POST", body: "x" }), false);
});

test("回归：平台清单没有少也没有多", () => {
  assert.deepEqual(Object.keys(SITES).sort(), [
    "https://dmp.taobao.com/robots.txt",
    "https://item.taobao.com/robots.txt",
    "https://myseller.taobao.com/robots.txt",
    "https://one.alimama.com/index.html",
    "https://qn.taobao.com/robots.txt",
    "https://sycm.taobao.com/robots.txt",
  ]);
});
