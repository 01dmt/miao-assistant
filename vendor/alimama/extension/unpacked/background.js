// taobao-cli 取数桥（后台）
// 一个插件服务所有本机工具：tb（生意参谋 / 万相台 / 千牛 / 达摩盘）、taobao-voc。
// 工作方式：本机的命令行临时开一个只监听 127.0.0.1 的小服务；这里去「拉任务」，
// 在对应平台的已登录页面里用页面自己的身份发只读请求，再把结果交回去。
// 安全：只放行 SITES 里登记的接口；GET 按地址前缀 + 写操作词拦截，POST 只放行逐个列出的只读查询接口（精确路径）；
//       只读各平台登记的 cookie；结果只交给本机的命令行，不发往任何别处。

const PORTS = [47831, 47832, 47833, 47834, 47835, 47836, 47837, 47838, 47839, 47840];

// ---- 放行规则开始（tests/test_extension_release.py 会原样取出这一段运行，改动时保持自包含）----
// MTOP 签名令牌和防 CSRF 参数：命令行要用它们算签名 / 带进参数。登录 cookie（cookie2 等）一概不读。
const TOKENS = ["_m_h5_tk", "_m_h5_tk_enc", "_tb_token_"];
// 每个平台一项：键 = 发请求用的「发射台」页面（平台域名下极轻的同域小文档）。
//   ALLOWED  允许的 GET 地址；WRITE = 名字像写操作的路径（拒绝）
//   POSTS    允许的 POST 接口：字符串 = 精确路径，正则 = 只为带编号的路径（域名是发射台本身或 ALLOWED 里的接口域名）；没有这一项的平台不放行任何 POST
//   POST_ONLY true = 这个平台只放行上面登记的 POST，GET 一律拒绝（如千牛评价列表，只有一个查询接口）
//   COOKIES  允许读的 cookie；HTTPONLY = 其中页面脚本读不到、要用 chrome.cookies 读的那几个
const SITES = {
  "https://dmp.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/dmp\.taobao\.com\/api_2\//, /^https:\/\/dmp\.advgateway\.taobao\.com\/api\//],
    WRITE: /(^|\/)(add|create|update|delete|del|remove|save|submit|bind|unbind|cancel|set|apply|edit|upload|push|send|sync|copy|move|rename|batch|start|stop|pay|recharge|buy|generate|subscription)(\/|$|\?)/i,
    // 达摩盘人群画像：这几个接口用 POST 传查询条件，但只读（网页「画像透视」用的就是它们）
    POSTS: ["/api_2/analysis/insight/tag/list", "/api_2/analysis/insight/feature", "/api_2/analysis/insight/coverage",
            /^\/api_2\/analysis\/tag\/\d+$/,
            // 竞争商品分析：广告网关上的 6 个只读查询
            "/api/competition/analysis/base/control/ratio", "/api/competition/analysis/base/shop/indicator",
            "/api/competition/analysis/base/indicator", "/api/competition/analysis/flow/paid_free/structural",
            "/api/competition/analysis/flow/investor/structural", "/api/competition/analysis/flow/indicator",
            "/api/dmp/insight/tag/chart"],   // 客群分析：一个人群在一个画像标签上的分布
    COOKIES: TOKENS,
  },
  "https://myseller.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/h5api\.m\.taobao\.com\/h5\//, /^https:\/\/ascp-plan-control-tower-web\.dchain-api-proxy\.taobao\.com\/data\/lg\//],
    WRITE: /(update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund)/i,
    // 退款管理的读接口：名字带 refund 会被上面误拦，逐个放行（和命令行 Platform.read_allow 一致）；同意/拒绝退款等写接口不在这里
    READS: [
      "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.statistic/1.0/",
      "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.indecator/1.0/",
      "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.disputelistv2/1.0/",
    ],
    COOKIES: TOKENS,
  },
  "https://sycm.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/sycm\.taobao\.com\//],
    WRITE: /(^|[/.])(add|create|update|delete|remove|save|submit|cancel|set|edit|upload|apply|bind|unbind)([/.]|$)/i,
    COOKIES: TOKENS,
  },
  // 万相台：读取接口全是 POST。只放行下面这些查询接口；关停广告（/adgroup/updatePart.json）等写接口不在清单里，插件永远发不出去。
  "https://one.alimama.com/index.html": {
    POSTS: [
      "/member/checkAccess.json", "/account/checkRealBalance.json", "/activity/getActivityList.json",
      "/report/query.json", "/report/chargeSum.json", "/report/campaign/findPage.json", "/report/adgroup/findPage.json",
      "/campaign/horizontal/findPage.json", "/adgroup/horizontal/findPage.json",
    ],
    REFERRER: "https://one.alimama.com/index.html",
    XSRF: "XSRF-TOKEN",   // 页面自己的请求会把这个 cookie 放进 X-XSRF-TOKEN 头，这里照做
    COOKIES: [],
  },
  // taobao-voc（买家账号看竞品）：只放行搜索、评价、问大家三个接口，和竞品商品页（读 SKU 价）。
  // 商品页 PAGES 由插件后台直接请求（天猫商品在 detail.tmall.com，从淘宝的发射台页面里请求会被同源策略挡住）。
  // unb（账号 ID）用来判断登录的是不是买家号、问大家接口要带；它是 HttpOnly，只能用 chrome.cookies 读，且只在这个平台读。
  "https://item.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/h5api\.m\.taobao\.com\/h5\/(mtop\.relationrecommend\.wirelessrecommend\.recommend|mtop\.taobao\.rate\.detaillist\.get|mtop\.taobao\.wdj\.list\.merge\.search)\/[0-9.]+\//],
    PAGES: [/^https:\/\/(item\.taobao\.com|detail\.tmall\.com)\/item\.htm\?id=\d+(?:&mi_id=[0-9A-Za-z_-]{16,128})?$/],
    WRITE: /(update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund)/i,
    COOKIES: ["_m_h5_tk", "_m_h5_tk_enc", "tracknick", "unb"],
    HTTPONLY: ["unb"],
  },
  // 千牛卖家中心「最新评价」：只放行评价列表这一个只读查询（POST，mtop 签名和上面 myseller 的 h5api 完全同一套）。
  // 域名白名单精确到这一个路径（不用 /h5/ 泛通配），且 POST_ONLY：本平台只收 POST，GET 一律拒绝。
  // 评价回复 / 解释 / 举报 / 投诉 / analyze.data 等写接口都不在清单里，插件永远发不出去。
  "https://qn.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/h5api\.m\.taobao\.com\/h5\/mtop\.rm\.sellercenter\.list\.data\.pc\/1\.0\/(\?|$)/],
    POST_ONLY: true,
    WRITE: /(update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund|reply|explain|appeal|report|analyze)/i,
    POSTS: ["/h5/mtop.rm.sellercenter.list.data.pc/1.0/"],
    COOKIES: TOKENS,
    // mtop 令牌可能挂在 .m.taobao.com 或 h5api 自己身上，发射台页面看不见：按接口域名去读（名字仍受上面 COOKIES 限制）
    COOKIE_URL: "https://h5api.m.taobao.com/",
  },
};

// 登记过的商品页（只 GET）：由插件后台直接请求，不经过发射台页面
function isPage(site, job) {
  return !job.cookie && (!job.method || job.method === "GET") && (site.PAGES || []).some((re) => re.test(job.url));
}

// 竞品只读页面：不接受任意 URL，只接受商品/店铺 id，由扩展自己拼正常页面地址。
function competitorPageId(v) {
  return typeof v === "string" && /^\d{1,20}$/.test(v);
}

function competitorPageMiId(v) {
  return typeof v === "string" && /^[0-9A-Za-z_-]{16,128}$/.test(v);
}

function competitorPageSessionId(v) {
  return typeof v === "string" && /^[0-9a-f]{32}$/.test(v);
}

function competitorDescriptionUrl(raw, itemId, allowHash = false) {
  if (typeof raw !== "string" || raw.length > 1024 || /[\s\u0000-\u001f\u007f]/.test(raw)) return null;
  let url;
  try { url = new URL(raw); } catch (_) { return null; }
  if (url.origin !== "https://market.m.taobao.com" || url.username || url.password || url.port
      || url.pathname !== "/app/detail-project/desc/index.html" || (url.hash && (!allowHash || url.hash !== "#/"))) return null;
  const params = url.searchParams;
  const keys = [...params.keys()];
  if (keys.length !== 5 || new Set(keys).size !== 5 || params.get("id") !== itemId
      || !/^\d{1,4}(?:\.\d{1,4})?$/.test(params.get("descVersion") || "")
      || !/^\d{1,2}$/.test(params.get("type") || "")
      || !/^(?:desc\/[a-zA-Z0-9_-]{1,128}|icoss![a-zA-Z0-9_-]{1,64}![a-zA-Z0-9_-]{1,64})$/.test(params.get("f") || "")
      || !/^[A-Z]{1,2}$/.test(params.get("sellerType") || "")) return null;
  params.sort();
  url.hash = "";
  return url.href;
}

function competitorPageAllowed(job) {
  if (job.launch !== "https://item.taobao.com/robots.txt") return false;
  if (Object.keys(job).some((k) => !["id", "to", "launch", "competitorPage", "expectUid"].includes(k))) return false;
  if (job.cookie || job.url || job.method || job.body || job.account || job.journal || job.loginAssist) return false;
  if (Object.hasOwn(job, "expectUid")) {
    const uid = job.expectUid;
    if (typeof uid !== "string" || !uid || uid.length > 128 || /[\s\u0000-\u001f\u007f]/.test(uid)) return false;
  }
  const p = job.competitorPage;
  if (!p || typeof p !== "object" || Array.isArray(p)) return false;
  if (p.kind === "mi_id") {
    return Object.keys(p).every((k) => k === "kind");
  }
  if (!competitorPageId(p.itemId)) return false;
  if (p.kind === "close") {
    if (Object.keys(p).some((k) => !["kind", "itemId", "sessionId"].includes(k))) return false;
    return competitorPageSessionId(p.sessionId);
  }
  if (p.kind === "html") {
    if (Object.keys(p).some((k) => !["kind", "itemId", "skuId", "host", "miId"].includes(k))) return false;
    if (!Object.hasOwn(p, "skuId") || !competitorPageId(p.skuId)) return false;
    if (!Object.hasOwn(p, "host") || (p.host !== "detail.tmall.com" && p.host !== "item.taobao.com")) return false;
    if (Object.hasOwn(p, "miId") && !competitorPageMiId(p.miId)) return false;
    return true;
  }
  if (p.kind === "desc") {
    return Object.keys(p).every(k => ["kind", "itemId", "descUrl", "sessionId"].includes(k))
      && competitorPageSessionId(p.sessionId) && Boolean(job.expectUid)
      && Boolean(competitorDescriptionUrl(p.descUrl, p.itemId));
  }
  if (p.kind === "item") {
    if (Object.keys(p).some((k) => !["kind", "itemId", "skuId", "host", "sessionId", "miId", "sweepSkus"].includes(k))) return false;
    if (Object.hasOwn(p, "skuId") && !competitorPageId(p.skuId)) return false;
    if (Object.hasOwn(p, "host") && p.host !== "detail.tmall.com" && p.host !== "item.taobao.com") return false;
    if (Object.hasOwn(p, "sessionId") && !competitorPageSessionId(p.sessionId)) return false;
    if (Object.hasOwn(p, "miId") && !competitorPageMiId(p.miId)) return false;
    if (Object.hasOwn(p, "sweepSkus") && typeof p.sweepSkus !== "boolean") return false;
    return true;
  }
  if (p.kind === "shop") {
    if (Object.keys(p).some((k) => !["kind", "itemId", "shopId", "shopUrl", "sessionId"].includes(k))) return false;
    if (Object.hasOwn(p, "sessionId") && !competitorPageSessionId(p.sessionId)) return false;
    const hasShopId = Object.hasOwn(p, "shopId");
    const hasShopUrl = Object.hasOwn(p, "shopUrl");
    if (!hasShopId && !hasShopUrl) return false;
    if (hasShopId && !competitorPageId(p.shopId)) return false;
    if (hasShopUrl) {
      const raw = p.shopUrl;
      if (typeof raw !== "string" || raw.length > 512 || /[\s\u0000-\u001f\u007f]/.test(raw)) return false;
      let u;
      try { u = new URL(raw); } catch (_) { return false; }
      if (u.protocol !== "https:" || u.username || u.password || u.port || u.hash) return false;
      const host = u.hostname;
      const numeric = /^shop(\d{1,20})\.taobao\.com$/.exec(host);
      if (!numeric
          && !/^(?!detail\.|login\.|www\.|list\.|s\.|uland\.|passport\.)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tmall\.com$/.test(host)) return false;
      if (u.pathname !== "/category.htm") return false;
      if (u.searchParams.getAll("topIds").length !== 1 || u.searchParams.get("topIds") !== p.itemId) return false;
      const names = Array.from(u.searchParams.keys());
      if (names.length !== 1 || names[0] !== "topIds") return false;
      if (numeric && hasShopId && numeric[1] !== p.shopId) return false;
    }
    return true;
  }
  return false;
}

function allowed(job) {
  const site = SITES[job.launch];
  if (!site) return false;
  if (Object.hasOwn(job, "competitorPage")) return competitorPageAllowed(job);
  if (job.cookie) return site.COOKIES.includes(job.cookie);
  let u;
  try { u = new URL(job.url); } catch (_) { return false; }
  if (job.method === "POST") {
    // 域名只能是发射台本身，或这个平台登记过的接口域名（如达摩盘的广告网关）；路径逐个登记
    const host = u.origin === new URL(job.launch).origin || (site.ALLOWED || []).some((re) => re.test(job.url));
    return !!site.POSTS && host && typeof job.body === "string" && job.body.length <= 200000
      && site.POSTS.some((p) => (typeof p === "string" ? p === u.pathname : p.test(u.pathname)));
  }
  if (job.method && job.method !== "GET") return false;
  if (site.POST_ONLY) return false;   // 只放行 POST 的平台：GET 也一律拒绝，不留任何读取口子
  if (isPage(site, job)) return true;
  if (!site.ALLOWED || !site.ALLOWED.some((re) => re.test(job.url))) return false;
  if (site.WRITE.test(u.pathname) && !(site.READS && site.READS.includes(u.pathname))) return false;
  return true;
}
// ---- 放行规则结束 ----

const DEV_AUTO_RELOAD = false;   // build.py 只在开发版里改成 true
const BUILD = "ec94531cb47e";        // build.py 写入构建号
const HEADERS = { "X-Dmp-Bridge": chrome.runtime.id };  // 身份头：服务端只认允许的插件 ID（同时让浏览器先发预检）
// 每次连命令行都报上自己的版本（放在网址参数里，不加新的请求头，免得旧命令行的预检不认）
const VERSION = chrome.runtime.getManifest().version;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let base = null;       // 当前连上的本机服务，例如 http://127.0.0.1:47831
let running = false;   // 拉任务的循环是否在跑
let idleSince = 0;     // 开始「没有命令行在等」的时间
const state = { connected: false, app: "", lastJob: 0, jobs: 0, lastError: "" };

const log = (...a) => console.log("[taobao-cli]", ...a);

// 这个插件实例的编号（装好时随机生成，存在浏览器里）。一台电脑上几个浏览器、几个 Chrome 资料都装了取数桥时，
// 它们都会来接命令行的任务；每次连接和交结果都报上编号，命令行才分得清是谁接的，一条命令被两个实例接了就作废。
let instanceId = null;
async function myInstance() {
  if (instanceId) return instanceId;
  const { instanceId: saved } = await chrome.storage.local.get("instanceId");
  instanceId = saved || Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, "0")).join("");
  if (!saved) await chrome.storage.local.set({ instanceId });
  return instanceId;
}

// 本地运行日志：每个取数任务、每次账号操作记一行（接口路径、当时登录的账号编号和昵称、发射台页面、耗时、错误；
// 没有 cookie、没有取到的数据），最多留 500 行，只存在这个浏览器里。命令行 tb log export 会连同命令行日志一起导出，发给开发者排查。
const JOURNAL_MAX = 500;
let journalChain = Promise.resolve();
function journal(entry) {   // 一条条排队写，免得同时写时互相覆盖
  journalChain = journalChain.then(async () => {
    const { journal: rows = [] } = await chrome.storage.local.get("journal");
    rows.push({ t: Date.now(), ...entry });
    await chrome.storage.local.set({ journal: rows.slice(-JOURNAL_MAX) });
  }).catch(() => log("写日志失败", "journal_write_failed"));
  return journalChain;
}
async function readJournal() {
  await journalChain;
  return (await chrome.storage.local.get("journal")).journal || [];
}

// 竞品任务的安全事件元数据：只放常量/布尔值，绝不把 sessionId、uid、URL、商品/SKU 或异常写进日志。
const competitorJobMeta = new WeakMap();
function competitorNote(job, patch) {
  if (!job || typeof job !== "object") return;
  const cur = competitorJobMeta.get(job) || {};
  Object.assign(cur, patch || {});
  competitorJobMeta.set(job, cur);
}
function journalCompetitorClose(removed, reason) {
  journal({
    kind: "competitor", event: "page_close", op: "page_close",
    removed: !!removed, result: removed ? "removed" : "not_removed", reason: reason || "idle",
  });
}

importScripts("accounts.js");   // 账号切换（handleAccount 等）

async function findBridge() {
  for (const p of PORTS) {
    try {
      const r = await fetch(`http://127.0.0.1:${p}/hello?v=${VERSION}&i=${await myInstance()}`, { headers: HEADERS, signal: AbortSignal.timeout(800) });
      if (r.ok) {
        const hello = await r.json();
        if (/^[a-z]+-cli$/.test(hello.app || "")) {
          if (DEV_AUTO_RELOAD && hello.extension_build && hello.extension_build !== BUILD) {
            // 同一个新构建只重载一次：插件文件夹没换成新文件时，重载完还是旧的，反复重载会被 Chrome 停用
            const { triedBuild } = await chrome.storage.local.get("triedBuild");
            if (triedBuild !== hello.extension_build) {
              await chrome.storage.local.set({ triedBuild: hello.extension_build });
              log("开发版：发现新构建，重载自己"); chrome.runtime.reload(); return null;
            }
            log("开发版：重载过一次还是旧构建，插件文件夹没更新，不再重载");
          }
          log("找到本机服务，端口", p, hello.app);
          state.app = hello.app;
          return `http://127.0.0.1:${p}`;
        }
      }
      log("端口", p, "有服务但被拒绝或不是本机取数工具，状态", r.status);
    } catch (_) { /* 这个端口没有服务 */ }
  }
  return null;
}

// 取数的「发射台」：平台域名下的一个页面，请求从这里发出（身份、cookie 和用户在网页里点的完全一样）。
// 平台整个页面很重、网络慢时要加载很久，所以不依赖用户已经打开的那个页面，而是自己开一个极轻的同域小文档
// （robots.txt，只有几十字节），用完自动关掉。
// 有的平台（万相台）打开任何页面都会先经过淘宝统一登录中转，回来时网址多一个参数，所以按前缀找、按域名验。
let helperTimer = null;
let inFlight = 0;   // 正在进行的请求数：有请求在跑时，发射台绝不能被关掉

class NotLanded extends Error {}
class PageNotOpened extends Error {}   // 辅助页面没打开（没加载完、空白页、错误页）：可能是一时的，重试一次

// 淘宝系的统一登录页：停在这些地址上才说明没登录
const LOGIN_HOSTS = ["login.taobao.com", "login.tmall.com", "login.m.taobao.com",
  "havanalogin.taobao.com", "passport.alibaba.com", "passport.taobao.com"];

function hostOf(url) {
  try { return new URL(url).host; } catch (_) { return ""; }
}

function isLoginPage(url) {
  try {
    const u = new URL(url);
    return LOGIN_HOSTS.includes(u.host) || /login/i.test(u.pathname);
  } catch (_) { return false; }
}

// ---- 自有标签页：只有插件自己 chrome.tabs.create 出来的发射台才允许被自动关闭 ----
// helpers：发射台 -> 当前正在用的标签页（可能是用户自己开的页面，也可能是我们新建的）。
// owned  ：helpers 里真正由插件新建的那几个，只有它们会在空闲后被关掉。
//          用户自己打开的页面（比如他自己开的万相台）永远不进 owned，永远不会被插件关掉。
const owned = {};
const ownedAt = {};                 // 标签页 ID -> 插件新建它的时间（区分「插件刚开的前台页」与「用户自己切过去看」）
const OWNED_KEY = "ownedTabs";      // chrome.storage.session 里的副本：service worker 休眠重启后仍认得自己建过哪些页

function sessionArea() {            // 旧浏览器 / 测试替身可能没有 chrome.storage.session
  try { return (chrome.storage && chrome.storage.session) || null; } catch (_) { return null; }
}

async function ownedLoad() {
  const area = sessionArea();
  if (!area) return;
  try {
    const saved = (await area.get(OWNED_KEY))[OWNED_KEY];
    if (saved && typeof saved === "object") {
      for (const [launchUrl, tabId] of Object.entries(saved)) {
        if (typeof tabId === "number" && !(launchUrl in owned)) owned[launchUrl] = tabId;
      }
    }
  } catch (_) { /* 读不到就当没有：宁可少关一个页，也不多关用户的页 */ }
}

async function ownedSave() {
  const area = sessionArea();
  if (!area) return;
  for (let attempt = 0; attempt < 2; attempt++) {
    const snapshot = { ...owned };
    try { await area.set({ [OWNED_KEY]: snapshot }); } catch (_) { /* 存不下也没关系：内存里的记录仍然有效 */ return; }
    // await 期间可能发生用户接管/标签页关闭：如果内存状态已变，再补写一次最新快照。
    const keys = Object.keys(owned);
    const same = keys.length === Object.keys(snapshot).length && keys.every((k) => snapshot[k] === owned[k]);
    if (same) return;
  }
}

const ownedReady = ownedLoad();
// 同步接管标志：onActivated/onRemoved/onReplaced 在第一个 await 前就更新这些集合，
// 任何释放/导航路径在 await 之后都必须重新核对，不能只信旧的 tab.active 快照。
const ownedRevokedTabs = new Set();
const ownedRevokedKeys = new Map();
const pendingOwnedTabs = new Set();
let competitorCreateDepth = 0;
const competitorActivatedDuringCreate = new Set();

// ---- 竞品页面会话：同一 sessionId 复用同一个自有隐藏标签页 ----
// sessionId 由客户端生成（32 位小写十六进制），绑定 itemId 与买家 uid；只在
// chrome.storage.session 里保存带 owned 证明的会话记录，service worker 重启
// 后没有证明的标签页绝不接管。会话记录本身也不进日志。
const competitorSessions = {};
const COMPETITOR_SESSIONS_KEY = "competitorSessions";
const COMPETITOR_SESSION_OWNED_PREFIX = "competitor-page-session:";
const COMPETITOR_SESSION_LEASE_MS = 10 * 60 * 1000;
const COMPETITOR_STOP_CODES = new Set(["login", "risk", "permission_denied"]);

function competitorSessionOwnedKey(sessionId) {
  return COMPETITOR_SESSION_OWNED_PREFIX + sessionId;
}

function competitorSessionStoreRecord(rec) {
  return {
    sessionId: rec.sessionId,
    itemId: rec.itemId,
    uid: typeof rec.uid === "string" ? rec.uid : "",
    tabId: typeof rec.tabId === "number" ? rec.tabId : null,
    ownedKey: typeof rec.ownedKey === "string" ? rec.ownedKey : "",
    state: rec.state,
    endReason: typeof rec.endReason === "string" ? rec.endReason : "",
    createdAt: Number(rec.createdAt) || Date.now(),
    lastAt: Number(rec.lastAt) || Date.now(),
    leaseUntil: Number(rec.leaseUntil) || 0,
  };
}

async function competitorSessionsSave() {
  const area = sessionArea();
  if (!area) return;
  for (let attempt = 0; attempt < 2; attempt++) {
    const out = {};
    for (const rec of Object.values(competitorSessions)) out[rec.sessionId] = competitorSessionStoreRecord(rec);
    const snapshot = JSON.stringify(out);
    try {
      await area.set({ [COMPETITOR_SESSIONS_KEY]: out });
    } catch (_) { /* 存不下也不影响内存里的自有页证明 */ return; }
    // await 期间可能被 onActivated/onRemoved 改写：确认持久层最终是当前内存状态。
    const latest = {};
    for (const rec of Object.values(competitorSessions)) latest[rec.sessionId] = competitorSessionStoreRecord(rec);
    if (JSON.stringify(latest) === snapshot) return;
  }
}

async function competitorSessionsLoad() {
  const area = sessionArea();
  if (!area) return;
  let saved;
  try { saved = (await area.get(COMPETITOR_SESSIONS_KEY))[COMPETITOR_SESSIONS_KEY]; }
  catch (_) { return; }
  if (!saved || typeof saved !== "object" || Array.isArray(saved)) return;
  let changed = false;
  for (const [sid, raw] of Object.entries(saved)) {
    if (!competitorPageSessionId(sid) || !raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    if (!competitorPageId(raw.itemId)) continue;
    if (!["active", "closed", "taken_over", "lost", "expired"].includes(raw.state)) continue;
    const rec = {
      sessionId: sid,
      itemId: raw.itemId,
      uid: typeof raw.uid === "string" ? raw.uid.slice(0, 128) : "",
      tabId: typeof raw.tabId === "number" ? raw.tabId : null,
      ownedKey: typeof raw.ownedKey === "string" ? raw.ownedKey : "",
      state: raw.state,
      endReason: typeof raw.endReason === "string" ? raw.endReason : "",
      createdAt: Number(raw.createdAt) || Date.now(),
      lastAt: Number(raw.lastAt) || Date.now(),
      leaseUntil: Number(raw.leaseUntil) || 0,
    };
    if (rec.state === "active") {
      // 只接受同时存在 owned 记录且 tabId 对得上的证明；否则只留墓碑，绝不接管。
      if (!rec.ownedKey || rec.tabId === null || !Object.hasOwn(owned, rec.ownedKey)
          || typeof owned[rec.ownedKey] !== "number"
          || followReplacedTab(owned[rec.ownedKey]) !== followReplacedTab(rec.tabId)) {
        rec.state = "lost";
        rec.endReason = "page_unavailable";
        rec.tabId = null;
        rec.ownedKey = "";
        rec.leaseUntil = 0;
        changed = true;
      } else {
        const id = followReplacedTab(rec.tabId);
        if (id !== rec.tabId) { rec.tabId = id; changed = true; }
      }
    }
    competitorSessions[sid] = rec;
  }
  if (changed) await competitorSessionsSave();
}

const competitorSessionsReady = ownedReady.then(() => competitorSessionsLoad());

// Service Worker 重启后旧的空闲计时器已经丢失：从 session storage 恢复会话时，
// 按最早到期时间重新武装一个有界定时器（最多 10 分钟），并让现有 Chrome 闹钟兜底。
let restoredCleanupTimer = null;

function competitorRestoredCleanupDelay() {
  const now = Date.now();
  let earliest = Infinity;
  const activeKeys = new Set();
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state !== "active" || rec.tabId === null || !rec.ownedKey) continue;
    if (!competitorSessionLive(rec, rec.tabId, rec.ownedKey)) continue;
    activeKeys.add(rec.ownedKey);
    const at = rec.leaseUntil > 0 ? rec.leaseUntil : now + 60000;
    earliest = Math.min(earliest, at);
  }
  for (const ownedKey of Object.keys(owned)) {
    if (!activeKeys.has(ownedKey)
        && (ownedKey.startsWith(COMPETITOR_PAGE_OWNED_PREFIX) || ownedKey.startsWith(COMPETITOR_SESSION_OWNED_PREFIX))) {
      earliest = Math.min(earliest, now + 60000);
    }
  }
  if (!isFinite(earliest)) return null;
  const remaining = earliest - now;
  return Math.max(60000, Math.min(remaining > 0 ? remaining : 60000, COMPETITOR_SESSION_LEASE_MS));
}

async function cleanupExpiredCompetitorSessions(reason) {
  if (inFlight > 0) return false;
  await competitorSessionsReady;
  await ownedReady;
  let changed = false;
  const activeKeys = new Set();
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state !== "active") continue;
    if (rec.ownedKey) activeKeys.add(rec.ownedKey);
    if (inFlight > 0) break;
    if (rec.leaseUntil && Date.now() <= rec.leaseUntil) continue; // 未过期：正在处理的会话不能动
    const out = await competitorReleaseOwnedTab(rec.ownedKey, {
      rec, state: "expired", endReason: "page_unavailable", requireExpired: true, requireIdle: true, reason: reason || "expired",
    });
    if (out.removed || out.removeFailed) journalCompetitorClose(out.removed, reason || "expired");
    if (out.removed || out.released) changed = true;
  }
  for (const ownedKey of Object.keys(owned)) {
    if (activeKeys.has(ownedKey)) continue;
    if (!ownedKey.startsWith(COMPETITOR_PAGE_OWNED_PREFIX) && !ownedKey.startsWith(COMPETITOR_SESSION_OWNED_PREFIX)) continue;
    if (inFlight > 0) break;
    const out = await competitorReleaseOwnedTab(ownedKey, {
      rec: null, state: "closed", endReason: "page_unavailable", reason: reason || "idle", requireIdle: true,
    });
    if (out.removed || out.removeFailed) journalCompetitorClose(out.removed, reason || "idle");
    if (out.removed || out.released) changed = true;
  }
  return changed;
}

async function scheduleRestoredCompetitorCleanup() {
  await competitorSessionsReady;
  if (restoredCleanupTimer) clearTimeout(restoredCleanupTimer);
  restoredCleanupTimer = null;
  const delay = competitorRestoredCleanupDelay();
  if (delay === null) return;
  restoredCleanupTimer = setTimeout(async () => {
    restoredCleanupTimer = null;
    const firedAt = Date.now();
    await cleanupExpiredCompetitorSessions("expired");
    if (Date.now() > firedAt && competitorRestoredCleanupDelay() !== null) scheduleRestoredCompetitorCleanup();
  }, delay);
}
competitorSessionsReady.then(() => { scheduleRestoredCompetitorCleanup(); }).catch(() => {});

function competitorSessionInvalidateTab(tabId, state) {
  let changed = false;
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state !== "active") continue;
    if (rec.tabId === tabId || (rec.tabId !== null && followReplacedTab(rec.tabId) === tabId)) {
      rec.state = state || "taken_over";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      changed = true;
    }
  }
  if (changed) competitorSessionsSave();
  return changed;
}

function competitorSessionInvalidateOwnedKey(ownedKey, state) {
  let changed = false;
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state !== "active" || rec.ownedKey !== ownedKey) continue;
    rec.state = state || "closed";
    rec.endReason = "page_unavailable";
    rec.tabId = null;
    rec.ownedKey = "";
    rec.lastAt = Date.now();
    rec.leaseUntil = 0;
    changed = true;
  }
  return changed;
}

function ownedProofLive(ownedKey, tabId) {
  if (!ownedKey || typeof tabId !== "number") return false;
  const current = followReplacedTab(tabId);
  if (ownedRevokedTabs.has(tabId) || ownedRevokedTabs.has(current)) return false;
  if (ownedRevokedKeys.has(ownedKey)) {
    const revokedId = ownedRevokedKeys.get(ownedKey);
    if (typeof revokedId === "number" && followReplacedTab(revokedId) === current) return false;
  }
  if (!Object.hasOwn(owned, ownedKey)) return false;
  const ownedId = owned[ownedKey];
  return typeof ownedId === "number" && followReplacedTab(ownedId) === current;
}

function competitorSessionLive(rec, tabId, ownedKey) {
  if (!rec || typeof rec.sessionId !== "string" || competitorSessions[rec.sessionId] !== rec) return false;
  if (rec.state !== "active" || rec.tabId === null || !rec.ownedKey || rec.ownedKey !== ownedKey) return false;
  if (followReplacedTab(rec.tabId) !== followReplacedTab(tabId)) return false;
  return Object.hasOwn(owned, ownedKey)
    && followReplacedTab(owned[rec.ownedKey]) === followReplacedTab(rec.tabId)
    && ownedProofLive(ownedKey, tabId);
}

function competitorSessionReadLive(rec) {
  if (!rec || typeof rec.sessionId !== "string" || competitorSessions[rec.sessionId] !== rec) return false;
  if (rec.state !== "active" || rec.tabId === null || !rec.ownedKey) return false;
  return competitorSessionLive(rec, rec.tabId, rec.ownedKey);
}

function competitorActiveSessionByOwnedKey(ownedKey) {
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state === "active" && rec.ownedKey === ownedKey) return rec;
  }
  return null;
}

function markOwnedTabRevoked(tabId, state) {
  if (typeof tabId !== "number") return Promise.resolve();
  const current = followReplacedTab(tabId);
  let tracked = pendingOwnedTabs.has(tabId) || pendingOwnedTabs.has(current);
  let ownedChanged = false;
  let sessionChanged = false;
  for (const key of Object.keys(owned)) {
    const id = owned[key];
    if (typeof id === "number" && (id === tabId || followReplacedTab(id) === current)) {
      tracked = true;
      ownedRevokedKeys.set(key, id);
      delete owned[key];
      delete ownedAt[id];
      ownedChanged = true;
    }
  }
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state !== "active") continue;
    const tabHit = rec.tabId !== null && (rec.tabId === tabId || followReplacedTab(rec.tabId) === current);
    const keyHit = !!(rec.ownedKey && ownedRevokedKeys.has(rec.ownedKey));
    if (tabHit || keyHit) {
      tracked = true;
      rec.state = state || "taken_over";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      sessionChanged = true;
    }
  }
  if (tracked) {
    ownedRevokedTabs.add(tabId);
    ownedRevokedTabs.add(current);
  }
  const p1 = ownedChanged ? ownedSave() : Promise.resolve();
  const p2 = sessionChanged ? competitorSessionsSave() : Promise.resolve();
  return Promise.all([p1, p2]);
}

async function ownedAdd(launchUrl, tabId) {
  await ownedReady;
  const revokedId = ownedRevokedKeys.get(launchUrl);
  if (ownedRevokedTabs.has(tabId)
      || (typeof revokedId === "number" && followReplacedTab(revokedId) === followReplacedTab(tabId))) return false;
  owned[launchUrl] = tabId;
  ownedAt[tabId] = Date.now();
  await ownedSave();
  return true;
}

async function ownedDrop(launchUrl) {
  await ownedReady;
  if (launchUrl in owned) { delete owned[launchUrl]; await ownedSave(); }
}

// 用户接管（自己切到这个标签页看/操作）或标签页已经没了：从自有集合里删掉，之后永不再自动关它
async function ownedForget(tabId) {
  await ownedReady;
  let changed = false;
  for (const [launchUrl, id] of Object.entries(owned)) {
    if (id === tabId) { delete owned[launchUrl]; changed = true; }
  }
  delete ownedAt[tabId];
  if (changed) await ownedSave();
  return changed;
}

// 打开页面途中经过登录中转时，Chrome 可能把整个标签页换成新的（编号变了）：记下来，跟着换
const replacedBy = {};
chrome.tabs.onReplaced.addListener((added, removed) => {
  if (Array.isArray(added) && removed === undefined) { removed = added[1]; added = added[0]; }
  const wasRevoked = ownedRevokedTabs.has(removed) || ownedRevokedTabs.has(followReplacedTab(removed));
  replacedBy[removed] = added;
  let changed = false;
  for (const map of [helpers, owned]) {
    for (const key of Object.keys(map)) if (map[key] === removed) { map[key] = added; changed = true; }
  }
  if (wasRevoked) ownedRevokedTabs.add(added);
  for (const key of Object.keys(owned)) {
    if (!ownedRevokedKeys.has(key)) continue;
    const revokedId = ownedRevokedKeys.get(key);
    if (typeof revokedId === "number" && followReplacedTab(revokedId) === followReplacedTab(added)) {
      delete owned[key]; changed = true;
    }
  }
  if (ownedAt[removed]) {
    if (!wasRevoked) ownedAt[added] = ownedAt[removed];
    delete ownedAt[removed];
  }
  let sessionChanged = false;
  for (const rec of Object.values(competitorSessions)) {
    if (rec.state !== "active" || rec.tabId !== removed) continue;
    if (wasRevoked || (rec.ownedKey && ownedRevokedKeys.has(rec.ownedKey))) {
      rec.state = "taken_over";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
    } else {
      rec.tabId = added;
    }
    sessionChanged = true;
  }
  const p1 = changed ? ownedSave() : Promise.resolve();
  const p2 = sessionChanged ? competitorSessionsSave() : Promise.resolve();
  return Promise.all([p1, p2]);
});

// 用户主动切到某个标签页 = 接管它：立刻从自有集合移除，永不再自动关闭
chrome.tabs.onActivated.addListener(({ tabId }) => { ownedForget(tabId); });
// 先同步从内存移除，避免用户接管后马上切走时 finally 抢先看到旧 owned
chrome.tabs.onActivated.addListener(({ tabId }) => {
  if (competitorCreateDepth > 0) competitorActivatedDuringCreate.add(tabId);
  const done = markOwnedTabRevoked(tabId, "taken_over");
  competitorSessionInvalidateTab(tabId, "taken_over");
  return done;
});
// 标签页已经关掉了：把记录也清掉，免得编号被浏览器复用后误认
chrome.tabs.onRemoved.addListener((tabId) => { delete replacedBy[tabId]; ownedForget(tabId); });
chrome.tabs.onRemoved.addListener((tabId) => {
  const done = markOwnedTabRevoked(tabId, "closed");
  competitorSessionInvalidateTab(tabId, "closed");
  return done;
});

const helpers = {};   // 发射台 -> 当前用的标签页 ID（登录中转后网址可能变了，按地址找不到，所以记下来）

async function launchTab(launchUrl) {
  const origin = new URL(launchUrl).origin;
  if (helpers[launchUrl]) {
    try {
      const t = await chrome.tabs.get(helpers[launchUrl]);
      if (!t.discarded && t.status === "complete" && t.url && t.url.startsWith(origin + "/")) return t;
    } catch (_) { /* 被用户关掉了 */ }
    delete helpers[launchUrl];
    await ownedDrop(launchUrl);   // 记录失效了：自有集合里也别留着
  }
  // 内存里的记录可能丢（Chrome 会回收空闲的 service worker）：按地址在所有标签页里找，能接管之前遗留的。
  // 这里找到的既可能是用户自己开着的页面，也可能是上次遗留的发射台：一律按「复用」处理，绝不记入 owned、绝不自动关闭。
  const found = (await chrome.tabs.query({ url: launchUrl + "*" })).find((t) => !t.discarded && t.status === "complete");
  if (found) { helpers[launchUrl] = found.id; return found; }
  let t;
  try {
    t = await chrome.tabs.create({ url: launchUrl, active: false });
  } catch (e) {
    // 有的浏览器（如 Codex 内置浏览器 Owl）不许插件开后台标签页：改开在前台
    log("后台标签页开不了，改在前台打开", "tab_create_failed");
    t = await chrome.tabs.create({ url: launchUrl, active: true });
  }
  const tab = await waitLanded(t.id, origin);
  if (!tab || !tab.url || new URL(tab.url).origin !== origin) {
    // 没打开成功的页面是本次刚新建的，只关它自己
    try { await chrome.tabs.remove(tab ? tab.id : t.id); } catch (_) {}
    const where = tab && tab.url ? hostOf(tab.url) : "";
    // 只有真的停在登录页才算没登录；没加载完、空白页、错误页都可能是一时的，交给上层重试
    if (where && isLoginPage(tab.url)) {
      throw new NotLanded(`打开 ${origin} 时被带去了登录页（${where}）：这个浏览器里没有登录这个平台。`);
    }
    const blocked = where === "error.taobao.com" ? (new URL(tab.url).searchParams.get("error") || "未知原因") : "";
    const state = !tab ? "标签页不见了" : blocked ? `被淘宝拦到了错误页，原因：${blocked}` : where ? "停在了 " + where
      : tab.status === "complete" ? "25 秒内没有回到平台页面，多半停在淘宝登录页：在 Chrome 里打开它看看要不要登录" : "25 秒内没加载完";
    throw new PageNotOpened(`辅助页面 ${origin} 没有打开（${state}）`);
  }
  helpers[launchUrl] = tab.id;
  await ownedAdd(launchUrl, tab.id);   // 只有插件亲自 tabs.create 出来的页才算自有，空闲后才允许被关掉
  return tab;
}

// 等发射台加载完并停在平台自己的域名上（中途经过登录中转也算），最多 25 秒
// 停在别的网站上不动了（加载完 4 秒还没跳回来）就不再等：多半是登录页、错误页，不是登录中转。
// 插件没有读所有网址的权限，停在没登记的网站（如 login.taobao.com）时网址是空的：这种情况等满时限。
function waitLanded(tabId, origin, ms = 25000, settle = 4000) {
  return new Promise((resolve) => {
    const t0 = Date.now();
    let away = null;   // 加载完停在别处的那个网址，和从什么时候开始停着
    const tick = async () => {
      while (replacedBy[tabId]) tabId = replacedBy[tabId];
      let tab; try { tab = await chrome.tabs.get(tabId); } catch (_) {
        if (replacedBy[tabId]) return tick();
        await sleep(300);   // 替换事件可能晚一点到
        if (replacedBy[tabId]) return tick();
        return resolve(null);
      }
      const home = tab.url && tab.url.startsWith(origin + "/");
      if ((tab.status === "complete" && home) || Date.now() - t0 > ms) return resolve(tab);
      // 网址看不到（停在没登记的网站上，多半是淘宝登录中转）：不提前放弃，等满时限让它跳回来
      if (tab.status === "complete" && !home && tab.url) {
        if (!away || away.url !== tab.url) away = { url: tab.url, since: Date.now() };
        else if (Date.now() - away.since > settle) return resolve(tab);
      } else away = null;
      setTimeout(tick, 200);
    };
    tick();
  });
}

// 空闲 60 秒后只关「插件自己新建的」发射台，绝不去关用户自己打开的页面。
// 只认 owned 里的 tabId：不按地址批量查、不按地址批量关（用户自己开的万相台等页面永远不在名单里）。
function scheduleClose() {
  clearTimeout(helperTimer);
  helperTimer = setTimeout(async () => {
    if (inFlight > 0) return scheduleClose();
    await ownedReady;
    await competitorSessionsReady;
    for (const launchUrl of Object.keys(owned)) {
      if (inFlight > 0) break;
      const rec = competitorActiveSessionByOwnedKey(launchUrl);
      const out = await competitorReleaseOwnedTab(launchUrl, { rec, state: "closed", endReason: "page_unavailable", requireIdle: true, reason: "idle" });
      if (out.removed || out.removeFailed) journalCompetitorClose(out.removed, "idle");
    }
  }, 60000);
}

// 统一的释放路径：显式 close、风险释放、空闲清理、重启过期清理都走这里。
// 每次 await 之后重新核对当前会话对象、owned 证明和同步接管标志；
// 最后一次核对与 chrome.tabs.remove 之间没有 await。
async function competitorReleaseOwnedTab(ownedKey, opts = {}) {
  const state = opts.state || "closed";
  const endReason = opts.endReason || "";
  let rec = opts.rec || null;
  let sessionChanged = false;
  const isCurrent = () => !rec || (competitorSessions[rec.sessionId] === rec && rec.state === "active");
  const proofOk = (id) => {
    if (!ownedKey || typeof id !== "number") return false;
    if (rec) {
      if (!isCurrent() || !rec.ownedKey || rec.ownedKey !== ownedKey || rec.tabId === null) return false;
      if (followReplacedTab(rec.tabId) !== followReplacedTab(id)) return false;
    }
    return ownedProofLive(ownedKey, id);
  };
  const liveId = () => {
    if (rec) {
      if (!isCurrent() || !rec.ownedKey || rec.ownedKey !== ownedKey || rec.tabId === null) return null;
      return followReplacedTab(rec.tabId);
    }
    if (!Object.hasOwn(owned, ownedKey)) return null;
    const ownedId = owned[ownedKey];
    return typeof ownedId === "number" ? followReplacedTab(ownedId) : null;
  };
  const closeRec = async (nextState, end) => {
    if (!rec) return;
    if (competitorSessions[rec.sessionId] === rec && rec.state === "active") {
      rec.state = nextState;
      rec.endReason = end || "";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      sessionChanged = true;
      await competitorSessionsSave();
    }
  };
  const dropProof = async (id) => {
    if (!Object.hasOwn(owned, ownedKey)) return false;
    const cur = owned[ownedKey];
    if (typeof cur === "number" && typeof id === "number" && followReplacedTab(cur) !== followReplacedTab(id)) return false;
    delete owned[ownedKey];
    if (typeof cur === "number") delete ownedAt[cur];
    if (typeof id === "number") delete ownedAt[id];
    await ownedSave();
    return true;
  };
  await ownedReady;
  if (opts.requireIdle && inFlight > 0) return { removed: false, released: false, sessionChanged, skipped: true, idleBusy: true };
  if (rec && !isCurrent()) return { removed: false, released: false, sessionChanged, already: true };
  let id = liveId();
  if (id === null) {
    if (rec && isCurrent()) await closeRec("lost", "page_unavailable");
    return { removed: false, released: false, sessionChanged, missingProof: true };
  }
  if (!proofOk(id)) return { removed: false, released: false, sessionChanged };
  if (opts.requireExpired) {
    if (!rec || (rec.leaseUntil && Date.now() <= rec.leaseUntil)) {
      return { removed: false, released: false, sessionChanged, skipped: true };
    }
  }
  let tab = null;
  try { tab = await chrome.tabs.get(id); } catch (_) { tab = null; }
  if (opts.requireIdle && inFlight > 0) return { removed: false, released: false, sessionChanged, skipped: true, idleBusy: true };
  if (rec && !isCurrent()) return { removed: false, released: false, sessionChanged, already: true, takenOver: true };
  if (!proofOk(id)) return { removed: false, released: false, sessionChanged };
  const movedId = liveId();
  if (movedId === null) return { removed: false, released: false, sessionChanged };
  if (movedId !== id) {
    id = movedId;
    if (!proofOk(id)) return { removed: false, released: false, sessionChanged };
    try { tab = await chrome.tabs.get(id); } catch (_) { tab = null; }
    if (rec && !isCurrent()) return { removed: false, released: false, sessionChanged, already: true, takenOver: true };
    if (!proofOk(id) || liveId() !== id) return { removed: false, released: false, sessionChanged };
  }
  if (!proofOk(id)) return { removed: false, released: false, sessionChanged };
  if (!tab) {
    await dropProof(id);
    if (rec && isCurrent()) await closeRec(state, endReason);
    return { removed: false, released: true, sessionChanged, missingTab: true };
  }
  if (tab.active === true) {
    await markOwnedTabRevoked(id, "taken_over");
    if (rec && isCurrent()) {
      rec.state = "taken_over";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      sessionChanged = true;
      await competitorSessionsSave();
    }
    return { removed: false, released: false, sessionChanged, takenOver: true };
  }
  // 最后一次同步核对与 chrome.tabs.remove 调用之间没有任何 await。
  if (opts.requireIdle && inFlight > 0) return { removed: false, released: false, sessionChanged, skipped: true, idleBusy: true };
  if (!proofOk(id)) return { removed: false, released: false, sessionChanged };
  if (rec && !isCurrent()) return { removed: false, released: false, sessionChanged, already: true, takenOver: true };
  let removed = false;
  try { await chrome.tabs.remove(id); removed = true; } catch (_) { removed = false; }
  if (removed) {
    await dropProof(id);
    if (rec && competitorSessions[rec.sessionId] === rec
        && rec.state !== "taken_over" && rec.state !== "lost") {
      // onRemoved 会在 tabs.remove 返回前把记录改成 closed；这里补回调用方要求的终止原因。
      rec.state = state;
      rec.endReason = endReason || "";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      sessionChanged = true;
      await competitorSessionsSave();
    }
    return { removed: true, released: true, sessionChanged };
  }
  if (rec && isCurrent()) {
    // 保持旧契约：移除失败时会话墓碑关闭，但 owned 证明留作空闲清理兜底。
    await closeRec(state, endReason);
  }
  return { removed: false, released: false, sessionChanged, removeFailed: true };
}

async function runInPage(job, uidHint) {
  inFlight += 1;
  clearTimeout(helperTimer);
  try { return await runInPageInner(job, uidHint); }
  finally { inFlight -= 1; scheduleClose(); }
}

// 在发射台页面里执行的函数（运行在页面里，不能引用外面的变量）
function pageReadCookie(name) {
  const hit = document.cookie.split("; ").find((c) => c.startsWith(name + "="));
  return { value: hit ? hit.slice(name.length + 1) : "" };
}

// 商品页只读提取（在页面里执行，不能引用外面的变量）。
// 只返回价格/标签/SKU id/店铺 id 等最小字段，不返回 HTML、URL、页面文本或异常。
async function pageExtractItem(itemId, requestedSkuId, host, waitMs, sweepSkus = false) {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const clean = (v) => (v == null ? "" : String(v)).replace(/\s+/g, " ").trim();
  const digits = (v) => { const s = clean(v); return /^\d{1,20}$/.test(s) ? s : null; };
  const pageQuery = () => {
    try {
      let s = location.search || "";
      if (!s && location.href) s = new URL(location.href).search || "";
      return new URLSearchParams(s);
    } catch (_) { return new URLSearchParams(""); }
  };
  const visible = (el) => {
    if (!el) return false;
    try {
      let cur = el;
      while (cur) {
        if (cur.visible === false) return false;
        try {
          if (typeof cur.getAttribute === "function") {
            if (cur.getAttribute("hidden") != null) return false;
            if (String(cur.getAttribute("aria-hidden") || "").toLowerCase() === "true") return false;
            const st = String(cur.getAttribute("style") || "").toLowerCase();
            if (/display\s*:\s*none|visibility\s*:\s*hidden/.test(st)) return false;
          }
        } catch (_) {}
        try {
          const cs = typeof getComputedStyle === "function" ? getComputedStyle(cur) : null;
          if (cs && (cs.visibility === "hidden" || cs.display === "none")) return false;
        } catch (_) {}
        cur = cur.parentElement || cur.parentNode || null;
      }
    } catch (_) { return false; }
    try { if (typeof el.getClientRects === "function" && !el.getClientRects().length) return false; } catch (_) { return false; }
    return true;
  };
  const permissionText = (text) => /(?:没有|无|暂无|缺少|不足).{0,6}(?:权限|访问权限)|权限不足|无权(?:访问|查看|浏览|使用)|禁止访问|拒绝访问|访问被拒绝|无法访问|不能访问|无法查看|不能查看|无权查看|没有权限(?:访问|查看)?|不能查看(?:其他店铺|该店铺|此店铺)|无法查看(?:其他店铺|该店铺)|商家账号.{0,12}(?:不能|无法|无权|不支持|禁止).{0,12}(?:查看|访问|浏览|其他店铺|该店铺)|卖家账号.{0,12}(?:不能|无法|无权|不支持|禁止)|仅(?:支持|限).{0,8}买家|请使用.{0,8}买家账号|当前账号.{0,12}(?:没有权限|无权|不能查看)/.test(text);
  const isDescEl = (el) => {
    try {
      const meta = String(el.className || "") + " " + String(el.getAttribute && el.getAttribute("id") || "");
      return /(?:^|[-_\s])(?:desc|description|detail|intro|sku|spec|attr|product)(?:[-_\s]|$)/i.test(meta);
    } catch (_) { return false; }
  };
  const hasProductData = (el) => {
    try {
      return !!(el.querySelector && el.querySelector('[class*="Price" i],[class*="price" i],[data-vid],[data-sku-id],[data-item-id],[class*="sku" i]'));
    } catch (_) { return false; }
  };
  const visibleCaptchaForm = () => {
    try {
      const words = /验证码|安全验证|请完成验证|请输入验证码|短信验证码|图形验证码|滑块验证|人机验证/;
      for (const form of Array.from(document.querySelectorAll("form"))) {
        if (!visible(form)) continue;
        const controls = Array.from(form.querySelectorAll("input,button,textarea,select,[role='button']")).filter(visible);
        const inputs = controls.filter((el) => {
          const tag = String(el.tagName || "").toLowerCase();
          return tag === "input" || tag === "textarea";
        });
        if (!inputs.length) continue;
        const buttons = controls.filter((el) => {
          const tag = String(el.tagName || "").toLowerCase();
          if (tag === "button") return true;
          if (tag === "input") {
            const type = String(el.getAttribute && el.getAttribute("type") || "").toLowerCase();
            return type === "submit" || type === "button";
          }
          return String(el.getAttribute && el.getAttribute("role") || "").toLowerCase() === "button";
        });
        if (!buttons.length) continue;
        let hasLabel = false;
        const labels = Array.from(form.querySelectorAll("label,legend,span,div,p,h1,h2,h3,h4,h5,h6,[class*='label' i],[class*='title' i],[class*='tip' i]"));
        for (const el of labels) {
          if (!visible(el)) continue;
          const t = clean(el.textContent);
          if (t && t.length <= 80 && words.test(t)) { hasLabel = true; break; }
        }
        if (!hasLabel) {
          for (const el of controls) {
            const t = clean(el.getAttribute && (el.getAttribute("placeholder") || el.getAttribute("aria-label") || el.getAttribute("title")));
            if (t && t.length <= 80 && words.test(t)) { hasLabel = true; break; }
          }
        }
        if (hasLabel) return true;
      }
    } catch (_) {}
    return false;
  };
  const challenge = () => {
    try {
      const title = clean(document.title);
      if (title && permissionText(title)) return "permission_denied";
      const candidates = Array.from(document.querySelectorAll('[role="alert"],[role="dialog"],[role="status"],[class*="permission" i],[id*="permission" i],[class*="denied" i],[id*="denied" i],[class*="forbidden" i],[id*="forbidden" i],[class*="error" i],[id*="error" i],[class*="alert" i],[id*="alert" i],[class*="message" i],[id*="message" i],[class*="notice" i],[id*="notice" i],[class*="tip" i],[id*="tip" i],h1,h2,h3,h4,h5,h6,p,div,span,[data-error],[data-permission]'));
      for (const el of candidates) {
        if (!visible(el) || isDescEl(el) || hasProductData(el)) continue;
        const t = clean(el.textContent);
        if (!t || t.length > 160) continue;
        if (permissionText(t)) return "permission_denied";
      }
    } catch (_) {}
    try {
      const sel = '[id*="captcha" i],[class*="captcha" i],[id*="qrcode" i],[class*="qr-code" i],.nc-container,.nc_scale,.baxia-dialog,[id*="baxia" i],[class*="baxia" i],[id*="challenge" i],[class*="challenge" i],[id*="slider" i],iframe[src*="punish"],iframe[src*="captcha"],form[action*="punish" i],form[action*="captcha" i],form[action*="verify" i],form[action*="challenge" i],form[action*="security" i],form[id*="captcha" i],form[class*="captcha" i],form[name*="captcha" i],form[name*="verify" i],form[id*="verify" i],form[class*="verify" i],input[name*="captcha" i],input[id*="captcha" i],[data-captcha],[data-challenge]';
      if (Array.from(document.querySelectorAll(sel)).some(visible)) return "risk";
    } catch (_) {}
    if (visibleCaptchaForm()) return "risk";
    try {
      let host = String(location.hostname || ""), path = String(location.pathname || "");
      if ((!host || !path) && location.href) { try { const u = new URL(location.href); host = host || u.hostname; path = path || u.pathname; } catch (_) {} }
      const hp = host + "/" + path;
      if (/(captcha|punish|verify|challenge|security|safecenter|_____tmd_____)/i.test(hp)) return "risk";
      if (/(denied|forbidden)/i.test(hp)) return "permission_denied";
      if (/login|passport/i.test(hp)) return "login";
    } catch (_) {}
    try {
      const title = clean(document.title);
      if (title && /请登录|扫码登录/.test(title)) return "login";
      if (title && /安全验证|验证码|访问受限|请求过于频繁|操作过于频繁|拒绝访问|请完成验证/.test(title)) return "risk";
      const bodyText = clean((document.body && document.body.innerText) || "").slice(0, 1500);
      if (bodyText && /访问异常提示|系统检测到当前访问存在异常/.test(bodyText)) return "risk";
    } catch (_) {}
    return null;
  };
  const normalizeLabel = (label, fallbackKind) => {
    const s = clean(label);
    const sale = /(券后|活动价|到手价|优惠价|折后价|补贴价)/.exec(s);
    if (sale) return { kind: "sale", label: sale[1] };
    const price = /(优惠前|原价|日常价|划线价|售价|价格)/.exec(s);
    if (price) return { kind: "price", label: price[1] };
    if (fallbackKind === "sale") return { kind: "sale", label: "券后" };
    if (fallbackKind === "price") return { kind: "price", label: "优惠前" };
    return { kind: null, label: s.slice(0, 8) };
  };
  const nfkc = (v) => {
    const s = clean(v);
    try { return s.normalize ? s.normalize("NFKC") : s; } catch (_) { return s; }
  };
  const FOREIGN_CURRENCY = /[$€£₤₩₽₹฿₫₱₺₴₦₪¢₮₸₼₾₿]|JP¥|(?:^|[^A-Za-z])(?:USDT|USD|EURO|EUR|JPY|GBP|HKD|TWD|AUD|CAD|SGD|NZD|KRW|RUB|INR|THB|VND|PHP|TRY|UAH|IDR|MYR|CHF|SEK|NOK|DKK|PLN|MXN|BRL|ZAR|AED|SAR|ILS|CZK|HUF|RON|BGN|HRK|ISK|KZT|NGN|EGP|PKR|BDT|LKR|ARS|CLP|COP|PEN|QAR|KWD|BHD|OMR|JOD|TND|MAD|DZD|KES|GHS|ETB|TZS|UGX|ZMW|BWP|MUR|NAD|MZN|AOA|XOF|XAF|MMK|KHR|LAK|MNT|NPR|AFN|IQD|IRR|SYP|YER|SDG|LBP|JMD|TTD|DOP|GTQ|HNL|NIO|CRC|PAB|BOB|PYG|VES|UYU|XCD|BBD|BSD|BZD|GYD|SRD|HTG|CUP|BMD|KYD|FJD|PGK|WST|TOP|VUV|SBD|MOP|BND|AZN|GEL|AMD|BYN|UZS|KGS|TJS|TMT|MDL|RSD|BAM|MKD|ALL)(?![A-Za-z])/i;
  const FOREIGN_WORDS = /美元|美金|欧元|英镑|日元|日圆|港币|港元|新台币|台币|韩元|韩币|卢布|卢比|泰铢|越南盾|菲律宾比索|比索|印尼盾|林吉特|澳元|加元|新加坡元|瑞士法郎|法郎|里拉|兰特|迪拉姆|里亚尔|谢克尔|兹罗提|克朗|福林|列伊|雷亚尔|坚戈|第纳尔|円/;
  const hasForeignCurrency = (s) => {
    const t = nfkc(s);
    return FOREIGN_CURRENCY.test(t) || FOREIGN_WORDS.test(t);
  };
  const RANGE_SEP = "[-‐‑‒–—―−﹣－﹘⁃⸺⸻~～〜∼至到]";
  const CNY_UNIT = /^(?:[¥￥]|元|RMB|CNY|人民币)$/i;
  const unitAllowed = (u) => {
    if (u == null) return true;
    const s = nfkc(u);
    return !s || CNY_UNIT.test(s);
  };
  const currencyTokenState = (v) => {
    if (v == null) return 0;
    if (typeof v === "number") return -1;
    if (typeof v !== "string") return -1;
    const s = nfkc(v);
    if (!s) return 0;
    return CNY_UNIT.test(s) ? 1 : -1;
  };
  const currencyValueState = (v, depth) => {
    if (v == null) return 0;
    if (typeof v === "string" || typeof v === "number") return currencyTokenState(v);
    if (Array.isArray(v)) {
      if (!v.length || depth > 2) return -1;
      let st = 0;
      for (const x of v) {
        const one = currencyValueState(x, depth + 1);
        if (one < 0) return -1;
        if (one > 0) st = 1;
      }
      return st > 0 ? 1 : -1;
    }
    if (typeof v !== "object" || depth > 2) return -1;
    const keys = /^(?:currency|currencyCode|currencySymbol|currencyName|currencyUnit|currencyIso|code|symbol|name|unit|iso|currency_code|currency_symbol|currency_name|currency_unit|currency_iso)$/i;
    let st = 0, saw = false;
    for (const k of Object.keys(v)) {
      const key = String(k);
      if (!keys.test(key)) continue;
      saw = true;
      const one = currencyValueState(v[k], depth + 1);
      if (one < 0) return -1;
      if (one > 0) st = 1;
    }
    return saw && st > 0 ? 1 : -1;
  };
  const currencyFieldsState = (obj) => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return 0;
    let st = 0;
    for (const k of Object.keys(obj)) {
      const key = String(k);
      if (!/(?:currency|unit$)/i.test(key)) continue;
      const one = currencyValueState(obj[k], 0);
      if (one < 0) return -1;
      if (one > 0) st = 1;
    }
    return st;
  };
  const parseAmount = (raw) => {
    let s = nfkc(raw);
    if (!s) return null;
    const prefix = /^(?:人民币|RMB|CNY|元|[¥￥])\s*/i.exec(s);
    if (prefix) s = s.slice(prefix[0].length);
    const suffix = /\s*(?:人民币|RMB|CNY|元)$/i.exec(s);
    if (suffix) s = s.slice(0, -suffix[0].length);
    s = s.trim();
    // 千分位只能是严格的 3 位分组；29,90 / 29，90 不能当 2990 或 29。
    if (/^\d{1,9}(?:\.\d{1,2})?$/.test(s)) return s;
    if (/^\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?$/.test(s)) return s.replace(/,/g, "");
    return null;
  };
  const moneyMatches = (money, value) => {
    const m = nfkc(money);
    if (!/^\d{1,12}$/.test(m)) return false;
    const v = /^(\d{1,9})(?:\.(\d{1,2}))?$/.exec(value);
    if (!v) return false;
    const cents = Number(v[1]) * 100 + Number((v[2] || "").padEnd(2, "0"));
    return Number.isSafeInteger(cents) && Number(m) === cents;
  };
  const AMOUNT_TEXT = "(?:(?:人民币|RMB|CNY|元|[¥￥])\\s*)?(?:\\d{1,3}(?:,\\d{3})+(?:\\.\\d{1,2})?|\\d{1,9}(?:\\.\\d{1,2})?)(?:\\s*(?:人民币|RMB|CNY|元))?";
  const RANGE_SEP_TEXT = "(?:" + RANGE_SEP + "|\\s*to\\s*)";
  const parsePriceText = (raw, rawUnit) => {
    const s = nfkc(raw);
    if (!s || !unitAllowed(rawUnit) || hasForeignCurrency(s)) return null;
    const range = new RegExp("^\\s*(?:(?:from|从)\\s*)?(" + AMOUNT_TEXT + ")\\s*" + RANGE_SEP_TEXT + "\\s*(" + AMOUNT_TEXT + ")\\s*(?:起(?:\\s*(?:售|价))?)?\\s*$", "i").exec(s);
    if (range) {
      const a = parseAmount(range[1]), b = parseAmount(range[2]);
      if (a && b && Number(a) <= Number(b)) return { value: a, range: true };
      return null;
    }
    const openFrom = new RegExp("^\\s*(?:from\\s*|starting\\s+from\\s*|starts?\\s+at\\s*|从\\s*)(" + AMOUNT_TEXT + ")(?:\\s*起(?:\\s*(?:售|价))?)?\\s*$", "i").exec(s);
    if (openFrom) {
      const a = parseAmount(openFrom[1]);
      return a ? { value: a, range: true } : null;
    }
    const openSuffix = new RegExp("^\\s*(" + AMOUNT_TEXT + ")\\s*起(?:\\s*(?:售|价))?\\s*$", "i").exec(s);
    if (openSuffix) {
      const a = parseAmount(openSuffix[1]);
      return a ? { value: a, range: true } : null;
    }
    if (hasRangeMarker(s)) return null;
    const one = parseAmount(s);
    return one ? { value: one, range: false } : null;
  };
  const RANGE_WORD = /(?:^|[^A-Za-z])(?:from|starting(?:\s+from)?|starts?\s+at|to)(?![A-Za-z])/i;
  const hasRangeMarker = (s) => {
    const t = nfkc(s);
    if (!t) return false;
    if (RANGE_WORD.test(t)) return true;
    if (/(?:^|[^A-Za-z])起(?:售|价)?(?![A-Za-z])/.test(t)) return true;
    return new RegExp("\\d\\s*(?:人民币|RMB|CNY|元)?\\s*" + RANGE_SEP + "\\s*(?:人民币|RMB|CNY|元|[¥￥])?\\s*\\d", "i").test(t);
  };
  const META_FALSE_TOKENS = new Set([
    "", "0", "false", "no", "off", "n", "否", "null", "undefined", "none", "n/a", "na", "{}", "[]", "-", "--",
  ]);
  const metadataValueInexact = (v, depth = 0) => {
    if (v == null) return false;
    if (typeof v === "boolean") return v;
    if (typeof v === "number") return Number.isFinite(v) && v !== 0;
    if (typeof v === "string") {
      const s = nfkc(v).trim().toLowerCase();
      if (!s || META_FALSE_TOKENS.has(s)) return false;
      if (/^0+(?:\.0+)?$/.test(s)) return false;
      return true;
    }
    if (Array.isArray(v)) {
      if (depth > 3) return v.length > 0;
      return v.some((x) => metadataValueInexact(x, depth + 1));
    }
    if (typeof v === "object") {
      if (depth > 3) return Object.keys(v).length > 0;
      return Object.keys(v).some((k) => metadataValueInexact(v[k], depth + 1));
    }
    return false;
  };
  const metaKeyCategory = (key, attr = false) => {
    // 覆盖 data-price-range/data-is-range/data-start-price/data-min-price/data-max-price 及驼峰/连字符/下划线别名。
    let s = String(key || "");
    if (attr) s = s.replace(/^data[-_]?/i, "");
    const k = s.replace(/[^A-Za-z0-9]/g, "").toLowerCase();
    if (!k) return null;
    if (/^(?:is|has|with)?(?:price|amount)?range(?:flag|enabled|indicator|value)?$/.test(k)) return "range";
    if (/^(?:price|amount)?(?:is|has|with)range(?:flag|enabled|indicator|value)?$/.test(k)) return "range";
    if (/^(?:price|amount)?range(?:price|amount|text|min|max|low|high|start|end|from|to|value)?$/.test(k)) return "range";
    if (/^(?:price|amount)?(?:min|max|low|high|lowest|highest|lower|upper)(?:price|amount)?(?:value|text)?$/.test(k)) return "range";
    if (/^(?:price|amount)?(?:start|starting|begin|from)(?:price|amount)?(?:value|text)?$/.test(k)) return "range";
    if (/^(?:price|amount)?(?:end|to)(?:price|amount)?(?:value|text)?$/.test(k)) return "range";
    return null;
  };
  const metadataState = (obj, attr = false) => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return false;
    for (const k of Object.keys(obj)) {
      if (!metaKeyCategory(k, attr)) continue;
      if (metadataValueInexact(obj[k], 0)) return true;
    }
    return false;
  };
  const objectMetadataState = (obj) => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return false;
    if (metadataState(obj, false)) return true;
    for (const k of Object.keys(obj)) {
      const norm = String(k).replace(/[^A-Za-z0-9]/g, "").toLowerCase();
      if (!["amount", "priceinfo", "pricemeta", "pricemetadata"].includes(norm)) continue;
      const v = obj[k];
      if (v && typeof v === "object" && !Array.isArray(v) && metadataState(v, false)) return true;
    }
    return false;
  };
  const textCandidates = (obj, keys) => {
    const out = [];
    for (const key of keys) {
      if (!Object.hasOwn(obj, key)) continue;
      const v = obj[key];
      if (v == null || typeof v === "object") continue;
      const s = clean(v);
      if (s) out.push(s);
    }
    return out;
  };
  const textEvidence = (obj) => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      return { foreign: false, range: false, firstTitle: "", firstText: "" };
    }
    const titles = textCandidates(obj, ["priceTitle", "title", "label", "priceLabel", "priceTitleText"]);
    const descs = textCandidates(obj, ["priceDesc", "desc", "description", "priceDescription", "priceNote", "note"]);
    const texts = textCandidates(obj, ["priceText", "text", "price", "priceValue"]);
    let foreign = false, range = false;
    for (const s of [...titles, ...descs, ...texts]) {
      if (hasForeignCurrency(s)) foreign = true;
      if (hasRangeMarker(s)) range = true;
    }
    const placeholder = (s) => {
      const t = nfkc(s).trim().toLowerCase();
      return !t || ["false", "null", "undefined", "none", "n/a", "na", "no", "off", "n", "否", "-", "--", "{}", "[]"].includes(t);
    };
    return {
      foreign, range,
      firstTitle: titles.find((s) => !placeholder(s)) || "",
      firstText: texts.find((s) => !placeholder(s)) || "",
    };
  };
  const rawMetadataState = (raw) => objectMetadataState(raw);
  const childTextOf = (node) => {
    const parts = [];
    const walk = (n) => {
      if (!n) return;
      let own = "";
      try { if (Object.hasOwn(n, "_text")) own = clean(n._text); } catch (_) {}
      let kids = [];
      try { kids = n.children && n.children.length ? Array.from(n.children) : []; } catch (_) {}
      if (kids.length) {
        if (own) parts.push(own);
        for (const child of kids) walk(child);
        return;
      }
      const t = own || clean(n.textContent);
      if (t) parts.push(t);
    };
    try {
      const kids = node.children && node.children.length ? Array.from(node.children) : [];
      for (const child of kids) walk(child);
    } catch (_) {}
    return clean(parts.join(""));
  };
  const scanDomMeta = (root) => {
    let currency = 0, foreign = false, range = false;
    const walk = (node, depth) => {
      if (!node || depth > 6) return;
      let names = [];
      try {
        if (node.attrs && typeof node.attrs === "object") names = Object.keys(node.attrs);
        else if (node.getAttributeNames) names = node.getAttributeNames();
      } catch (_) {}
      for (const name of names) {
        const key = String(name);
        let val = "";
        try { val = node.getAttribute ? clean(node.getAttribute(key)) : clean(node.attrs ? node.attrs[key] : ""); } catch (_) {}
        if (!val) continue;
        if (/currency|unit/i.test(key)) {
          const st = currencyValueState(val, 0);
          if (st < 0) currency = -1;
          else if (st > 0 && currency >= 0) currency = 1;
        }
        if (metaKeyCategory(key, true) && metadataValueInexact(val, 0)) range = true;
        if (/title|desc|label|aria-label|alt|note|text/i.test(key)) {
          if (hasForeignCurrency(val)) foreign = true;
          if (hasRangeMarker(val)) range = true;
        }
      }
      try {
        for (const child of Array.from(node.children || [])) walk(child, depth + 1);
      } catch (_) {}
    };
    walk(root, 0);
    return { currency, foreign, range };
  };
  const readRowsFromEl = (el, fallbackKind) => {
    if (!visible(el)) return [];
    const meta = scanDomMeta(el);
    if (meta.foreign || meta.currency < 0) return [];
    let text = "";
    try {
      if (Object.hasOwn(el, "_text")) {
        const direct = clean(el._text);
        const childText = childTextOf(el);
        if (direct && childText) {
          const dn = nfkc(direct), cn = nfkc(childText);
          if (dn.includes(cn)) text = direct;
          else if (cn.includes(dn)) text = childText;
          else {
            const directFirst = /^(?:from|starting|starts?\s+at|券后|活动价|到手价|优惠前|原价|日常价|优惠价|售价|价格|[¥￥]|人民币|RMB|CNY|元)/i.test(direct);
            text = clean(directFirst ? direct + childText : childText + direct);
          }
        } else {
          text = direct || childText;
        }
      } else {
        text = clean(el.textContent);
      }
    } catch (_) { text = clean(el.textContent); }
    const full = nfkc(text);
    if (!full || full.length > 160) return [];
    // 明确外币不能被“只取数字节点”洗成人民币；整个组件一起判定。
    if (hasForeignCurrency(full)) return [];
    let labelText = "";
    try {
      const t = el.querySelector && el.querySelector('[class*="title"]');
      if (t) labelText = clean(t.textContent);
    } catch (_) {}
    if (!labelText) {
      const m = /(券后|活动价|到手价|优惠价|优惠前|原价|日常价|售价|价格)/.exec(full);
      labelText = m ? m[1] : "";
    }
    const mapped = normalizeLabel(labelText, fallbackKind);
    if (!mapped.kind) return [];
    let cleaned = full;
    if (labelText) cleaned = cleaned.replace(nfkc(labelText), " ");
    if (mapped.label) cleaned = cleaned.replace(nfkc(mapped.label), " ");
    cleaned = clean(cleaned);
    if (!cleaned || hasForeignCurrency(cleaned)) return [];
    const parsed = parsePriceText(cleaned, null);
    if (!parsed) return [];
    const range = parsed.range || meta.range || hasRangeMarker(full) || hasRangeMarker(cleaned);
    return [{ kind: mapped.kind, label: mapped.label, value: parsed.value, range, source: "dom" }];
  };
  const domRows = () => {
    let scope = null;
    try {
      scope = document.querySelector("#SkuPanel_tbpcDetail_ssr2025, #right-content-area, #tbpcDetail_SkuPanelRightWrap") || document;
    } catch (_) { scope = document; }
    const els = [];
    const seen = new Set();
    const selectors = ['[class*="highlightPrice"]', '[class*="subPrice"]', '[class*="priceWrap"]', '[class*="normalPrice"]', '[class*="price--"]'];
    for (const sel of selectors) {
      try {
        for (const el of Array.from(scope.querySelectorAll(sel))) {
          if (!el || seen.has(el)) continue;
          let nested = null;
          try { nested = el.querySelector && el.querySelector('[class*="highlightPrice"],[class*="subPrice"]'); } catch (_) {}
          if (nested && nested !== el) continue;
          seen.add(el);
          els.push(el);
        }
      } catch (_) {}
    }
    const rows = [];
    for (const el of els) {
      let cls = "";
      try { cls = String(el.className || ""); } catch (_) {}
      const fallback = /highlightPrice/i.test(cls) ? "sale" : /subPrice/i.test(cls) ? "price" : null;
      rows.push(...readRowsFromEl(el, fallback));
    }
    return rows;
  };
  const findRes = () => {
    let ctx;
    try { ctx = window.__ICE_APP_CONTEXT__; } catch (_) { return null; }
    if (!ctx || typeof ctx !== "object") return null;
    const stack = [[ctx, 0]];
    let seen = 0;
    while (stack.length && seen < 3000) {
      const pair = stack.pop();
      const o = pair[0], d = pair[1];
      if (!o || typeof o !== "object" || Array.isArray(o) || d > 7) continue;
      seen++;
      if (o.skuBase && o.item && (o.seller || o.skuCore)) return o;
      if (d >= 7) continue;
      let keys;
      try { keys = Object.keys(o); } catch (_) { continue; }
      if (keys.length > 80) continue;
      for (let i = keys.length - 1; i >= 0; i--) {
        const k = keys[i];
        if (k === "skuBase" || k === "skuCore" || k === "componentsVO") continue;
        const v = o[k];
        if (v && typeof v === "object" && !Array.isArray(v)) stack.push([v, d + 1]);
      }
    }
    return null;
  };
  const parseRawPrice = (raw, fallbackKind, forceRange = false) => {
    if (raw == null) return null;
    if (typeof raw === "string" || typeof raw === "number") {
      const p = parsePriceText(raw, null);
      if (!p) return null;
      const mapped = normalizeLabel("", fallbackKind);
      return { kind: mapped.kind, label: mapped.label, value: p.value, range: p.range || forceRange };
    }
    if (typeof raw !== "object") return null;
    if (currencyFieldsState(raw) < 0) return null;
    const metaRange = forceRange || rawMetadataState(raw);
    const ev = textEvidence(raw);
    if (ev.foreign) return null;
    const mapped = normalizeLabel(ev.firstTitle, fallbackKind);
    if (!mapped.kind) return null;
    const text = ev.firstText;
    if (!text) return null;
    const p = parsePriceText(text, null);
    if (!p) return null;
    const range = p.range || metaRange || ev.range;
    if (!range && raw.priceMoney != null && clean(raw.priceMoney) !== "" && !moneyMatches(raw.priceMoney, p.value)) return null;
    return { kind: mapped.kind, label: mapped.label, value: p.value,
      range };
  };
  const readData = () => {
    const res = findRes();
    if (!res) return null;
    const itemObj = res.item || {};
    const aliases = [];
    const addAlias = (v) => { if (v != null) { const s = clean(v); if (s) aliases.push(s); } };
    for (const v of [itemObj.itemId, itemObj.id, itemObj.item_id, itemObj.itemID, itemObj.itemIdStr,
      itemObj.idStr, itemObj.item_id_str, res.itemId, res.item_id, res.itemID, res.itemIdStr,
      res.itemIDStr, res.item_id_str]) addAlias(v);
    let itemIdVal = null;
    let aliasConflict = false;
    for (const a of aliases) {
      const d = digits(a);
      if (!d) { aliasConflict = true; break; }
      if (itemIdVal === null) itemIdVal = d;
      else if (itemIdVal !== d) { aliasConflict = true; break; }
    }
    const seller = res.seller || {};
    const shopId = digits(seller.shopId);
    const skuBase = res.skuBase || {};
    const skus = Array.isArray(skuBase.skus) ? skuBase.skus : [];
    const props = Array.isArray(skuBase.props) ? skuBase.props : [];
    const namesByVid = {};
    for (const prop of props) {
      if (!prop || !Array.isArray(prop.values)) continue;
      for (const val of prop.values) {
        if (val && val.vid != null && val.name != null) namesByVid[String(val.vid)] = clean(val.name).slice(0, 200);
      }
    }
    const skuIds = [];
    const skuNames = {};
    const skuPaths = {};
    for (const s of skus) {
      if (!s) continue;
      const id = digits(s.skuId);
      if (!id || skuIds.includes(id)) continue;
      skuIds.push(id);
      const path = clean(s.propPath);
      skuPaths[id] = path;
      const names = path.split(":").map((part) => namesByVid[part.trim()]).filter(Boolean);
      skuNames[id] = names.join(" / ").slice(0, 200);
    }
    const pickSelected = (obj) => {
      if (!obj || typeof obj !== "object") return null;
      for (const key of ["selectedSkuId", "selectedSkuID", "selected_sku_id", "selectedSku"]) {
        const d = digits(obj[key]);
        if (d) return d;
      }
      return null;
    };
    let dataSelected = pickSelected(skuBase);
    for (const s of skus) {
      if (!s || typeof s !== "object") continue;
      if (s.selected === true || s.isSelected === true || s.selected === "true" || s.isSelected === "true") {
        const d = digits(s.skuId);
        if (d) dataSelected = d;
      }
    }
    const skuCore = res.skuCore || {};
    if (!dataSelected) dataSelected = pickSelected(skuCore);
    if (!dataSelected) dataSelected = pickSelected(res);
    const coreCurrency = currencyFieldsState(skuCore);
    const coreText = textEvidence(skuCore);
    const coreMetaRange = objectMetadataState(skuCore) || coreText.range;
    const coreBad = coreCurrency < 0 || coreText.foreign;
    const sku2info = skuCore.sku2info && typeof skuCore.sku2info === "object" ? skuCore.sku2info : {};
    const allPrices = [];
    const idsForAll = skuIds.slice();
    for (const k of Object.keys(sku2info)) {
      if (digits(k) && k !== "0" && !idsForAll.includes(k)) idsForAll.push(k);
    }
    for (const id of idsForAll.slice(0, 100)) {
      if (coreBad) break;
      const entry = sku2info[id];
      if (!entry || typeof entry !== "object") continue;
      if (currencyFieldsState(entry) < 0) continue;
      const entryText = textEvidence(entry);
      if (entryText.foreign) continue;
      const entryMetaRange = objectMetadataState(entry) || entryText.range;
      const forceRange = coreMetaRange || entryMetaRange;
      const p1 = parseRawPrice(entry.price, "price", forceRange);
      const p2 = parseRawPrice(entry.subPrice, "sale", forceRange);
      let priceRow = null, saleRow = null;
      for (const r of [p1, p2]) {
        if (!r) continue;
        if (r.kind === "price" && !priceRow) priceRow = r;
        if (r.kind === "sale" && !saleRow) saleRow = r;
      }
      if (!priceRow || !saleRow || priceRow.range || saleRow.range) continue;
      allPrices.push({
        sku_id: id, name: skuNames[id] || "",
        price: priceRow.value, price_label: priceRow.label || "优惠前",
        sale_price: saleRow.value, sale_price_label: saleRow.label || "券后",
        source: "page_data",
      });
    }
    const priceVO = res.componentsVO && res.componentsVO.priceVO;
    const dataRows = [];
    const priceVOText = priceVO && typeof priceVO === "object" ? textEvidence(priceVO) : { foreign: false, range: false };
    const priceVOMeta = priceVO && typeof priceVO === "object" && (objectMetadataState(priceVO) || priceVOText.range);
    if (priceVO && typeof priceVO === "object" && !coreBad && !priceVOText.foreign && currencyFieldsState(priceVO) >= 0) {
      const p = parseRawPrice(priceVO.price, "price", coreMetaRange || priceVOMeta);
      const s = parseRawPrice(priceVO.extraPrice, "sale", coreMetaRange || priceVOMeta);
      if (p) dataRows.push({ ...p, source: "price_vo" });
      if (s) dataRows.push({ ...s, source: "price_vo" });
    }
    return { itemIdVal, aliasConflict, shopId, skuIds, skuNames, skuPaths, allPrices, dataRows, dataSelected };
  };
  const vidsOfPath = (path) => clean(path).split(";").map((seg) => {
    const idx = seg.indexOf(":");
    return (idx >= 0 ? seg.slice(idx + 1) : seg).trim();
  }).filter(Boolean);
  const isElSelected = (el) => {
    if (!el || !el.getAttribute) return false;
    let cls = "";
    try { cls = String(el.className || ""); } catch (_) {}
    if (cls.split(/\s+/).some((tok) => {
      if (!tok || /unselected|not[-_]?selected/i.test(tok)) return false;
      if (/selected/i.test(tok)) return true;
      return /(^|[-_])(?:is[-_]?|has[-_]?)?(?:active|checked)([-_]|$)/i.test(tok);
    })) return true;
    for (const attr of ["aria-selected", "aria-checked", "aria-current", "data-selected", "data-active", "data-checked", "data-is-selected", "data-state", "data-status"]) {
      let val = "";
      try { val = String(el.getAttribute(attr) || "").toLowerCase(); } catch (_) {}
      if (["true", "1", "selected", "checked", "active", "yes"].includes(val)) return true;
    }
    return false;
  };
  const isElDisabled = (el) => {
    if (!el || !el.getAttribute) return true;
    if (el.disabled === true) return true;
    try {
      if (String(el.getAttribute("aria-disabled") || "").toLowerCase() === "true") return true;
      const cls = String(el.className || "");
      if (cls.split(/\s+/).some((tok) => /(?:^|[-_])(?:is[-_]?)?(?:disabled|sold[-_]?out|out[-_]?of[-_]?stock|unclickable)(?:$|[-_])/i.test(tok))) {
        return true;
      }
    } catch (_) {}
    return false;
  };
  const findVidButton = (vid) => {
    let scope = null;
    try {
      scope = document.querySelector("#skuOptionsArea, [class*='skuOptionsArea'], #SkuPanel_tbpcDetail_ssr2025") || document;
    } catch (_) { scope = document; }
    let fallback = null;
    try {
      for (const el of Array.from(scope.querySelectorAll("[data-vid]"))) {
        if (!el || !el.getAttribute || el.getAttribute("data-vid") !== vid) continue;
        if (!visible(el)) continue;
        let cls = "";
        try { cls = String(el.className || ""); } catch (_) {}
        if (/valueItem(?!Img)/i.test(cls)) return el;
        if (!fallback) fallback = el;
      }
    } catch (_) {}
    return fallback;
  };
  const selectedMarkerSku = (skuIds, skuPaths) => {
    const vids = [];
    const markedSkus = [];
    try {
      for (const el of Array.from(document.querySelectorAll("[data-vid],[data-sku-id],[data-skuid],[data-sku]"))) {
        if (!isElSelected(el)) continue;
        const vid = el.getAttribute("data-vid");
        if (vid && !vids.includes(vid)) vids.push(vid);
        for (const attr of ["data-sku-id", "data-skuid", "data-sku"]) {
          const d = digits(el.getAttribute(attr));
          if (d) markedSkus.push(d);
        }
      }
    } catch (_) {}
    const unique = new Set(markedSkus.filter((id) => !skuIds.length || skuIds.includes(id)));
    if (vids.length) {
      const matches = [];
      for (const id of skuIds) {
        const pathVids = vidsOfPath(skuPaths[id]);
        if (pathVids.length && pathVids.length === vids.length && pathVids.every((v) => vids.includes(v))) {
          matches.push(id);
        }
      }
      if (matches.length !== 1) {
        matches.length = 0;
        for (const id of skuIds) {
          const tokens = (skuPaths[id] || "").split(/[:;]/).map((x) => x.trim());
          if (vids.every((vid) => tokens.includes(vid))) matches.push(id);
        }
      }
      if (matches.length === 1) unique.add(matches[0]);
    }
    if (unique.size === 1) return Array.from(unique)[0];
    if (unique.size > 1) {
      // 多个结构化标记互相矛盾时不猜选中 SKU
      return null;
    }
    return null;
  };
  const readSpecs = (skuIds, skuPaths) => {
    const out = [];
    try {
      const root = document.querySelector("#skuOptionsArea, [class*='skuOptionsArea']") || document;
      const seenVids = new Set();
      for (const el of Array.from(root.querySelectorAll("[data-vid]"))) {
        if (!visible(el)) continue;
        let cls = "";
        try { cls = String(el.className || ""); } catch (_) {}
        if (!/valueItem(?!Img)/i.test(cls)) continue;
        const vid = el.getAttribute ? el.getAttribute("data-vid") : null;
        if (!vid || seenVids.has(vid)) continue;
        seenVids.add(vid);
        const txt = nfkc(el.textContent);
        if (!txt || txt.length > 200) continue;
        const meta = scanDomMeta(el);
        if (meta.foreign || meta.currency < 0 || hasForeignCurrency(txt)) continue;
        if (!/[¥￥]\s*\d|\d+\s*元|(券后|优惠前|活动价|到手价|原价)\s*[¥￥]?\s*\d/.test(txt)) continue;
        const rows = readRowsFromEl(el, null);
        let priceRow = rows.find((r) => r.kind === "price") || null;
        let saleRow = rows.find((r) => r.kind === "sale") || null;
        const labeledPrice = (re) => {
          const m = re.exec(txt);
          if (!m) return null;
          const after = txt.slice(m.index + m[0].length);
          const next = /(券后|活动价|到手价|优惠价|优惠前|原价|日常价|售价|价格)/.exec(after);
          const segment = (next ? after.slice(0, next.index) : after).trim();
          const p = parsePriceText(segment, null);
          return p ? { value: p.value, label: m[1], range: p.range } : null;
        };
        if (!priceRow && !meta.range) {
          priceRow = labeledPrice(/(优惠前|原价|日常价|售价)/);
        }
        if (!saleRow && !meta.range) {
          saleRow = labeledPrice(/(券后|活动价|到手价|优惠价)/);
        }
        if (!priceRow && !saleRow) continue;
        let mappedSku = null;
        const matches = [];
        for (const id of skuIds) {
          const tokens = (skuPaths[id] || "").split(":").map((x) => x.trim());
          if (tokens.length && tokens.includes(vid)) matches.push(id);
        }
        if (matches.length === 1) mappedSku = matches[0];
        let name = txt;
        try {
          const titleEl = el.querySelector && el.querySelector("[title]");
          if (titleEl && titleEl.getAttribute) name = titleEl.getAttribute("title") || txt;
        } catch (_) {}
        name = clean(name).replace(/[¥￥]\s*\d+(?:\.\d+)?/g, "").slice(0, 120);
        const item = { vid, sku_id: mappedSku, name };
        if (priceRow && priceRow.value && !priceRow.range) { item.price = priceRow.value; item.price_label = priceRow.label || "优惠前"; }
        if (saleRow && saleRow.value && !saleRow.range) { item.sale_price = saleRow.value; item.sale_price_label = saleRow.label || "券后"; }
        if (item.price || item.sale_price) out.push(item);
        if (out.length >= 50) break;
      }
    } catch (_) {}
    return out;
  };
  const pickRows = (rows) => {
    if (!rows || !rows.length) return null;
    const exact = rows.filter((r) => r && r.value && !r.range);
    if (exact.length) {
      const rank = (r) => (r.label === "券后" || r.label === "优惠前") ? 0 : (r.label === "活动价" || r.label === "原价") ? 1 : 2;
      exact.sort((a, b) => rank(a) - rank(b));
      const first = exact[0];
      const sameAmount = (a, b) => {
        const na = Number(a), nb = Number(b);
        return Number.isFinite(na) && Number.isFinite(nb) ? na === nb : a === b;
      };
      const conflict = exact.some((r) => !sameAmount(r.value, first.value));
      return { value: first.value, label: first.label, range: false, conflict };
    }
    const range = rows.find((r) => r && r.value) || null;
    if (!range) return null;
    return { value: range.value, label: range.label, range: true, conflict: false };
  };
  const extractOnce = () => {
    const data = readData();
    if (data && data.aliasConflict) return { error: "not_found" };
    if (data && data.itemIdVal && data.itemIdVal !== itemId) return { error: "not_found" };
    const q = pageQuery();
    const urlIds = typeof q.getAll === "function" ? q.getAll("id") : [q.get("id")].filter((x) => x != null);
    const urlId = urlIds.length ? urlIds[0] : null;
    if ((data || urlIds.length > 1) && urlIds.some((x) => x !== itemId)) return { error: "not_found" };
    const recognized = (data && data.itemIdVal === itemId) || (!data && urlId === itemId);
    if (!recognized) return { pending: true };
    const skuIds = data ? data.skuIds : [];
    const skuPaths = data ? data.skuPaths : {};
    const allPrices = data ? data.allPrices : [];
    const dataRows = data ? data.dataRows : [];
    const dRows = domRows();
    const specs = readSpecs(skuIds, skuPaths);
    const markerSelected = selectedMarkerSku(skuIds, skuPaths) || (data && data.dataSelected) || null;
    let selected = null;
    if (requestedSkuId) {
      if (skuIds.length && !skuIds.includes(requestedSkuId)) return { error: "not_found" };
      if (markerSelected && (!skuIds.length || skuIds.includes(markerSelected))) selected = markerSelected;
      else if (skuIds.length === 1 && skuIds[0] === requestedSkuId) selected = requestedSkuId;
      else if (allPrices.some((x) => x.sku_id === requestedSkuId)) selected = requestedSkuId;
    } else {
      if (markerSelected && (!skuIds.length || skuIds.includes(markerSelected))) selected = markerSelected;
      else if (skuIds.length === 1) selected = skuIds[0];
    }
    const domPick = (kind) => pickRows(dRows.filter((r) => r.kind === kind));
    const dataPick = (kind) => pickRows(dataRows.filter((r) => r.kind === kind));
    const domPricePick = domPick("price");
    const domSalePick = domPick("sale");
    const dataPricePick = dataPick("price");
    const dataSalePick = dataPick("sale");
    const pickDisplay = (dom, dat) => {
      if (dom && !dom.range) return dom;
      if (dat && !dat.range) return dat;
      return dom || dat;
    };
    const pricePick = pickDisplay(domPricePick, dataPricePick);
    const salePick = pickDisplay(domSalePick, dataSalePick);
    const display = (pricePick || salePick) ? {
      price: pricePick ? pricePick.value : null,
      price_label: pricePick ? (pricePick.label || "优惠前") : null,
      sale_price: salePick ? salePick.value : null,
      sale_price_label: salePick ? (salePick.label || "券后") : null,
      range: !!(pricePick && pricePick.range) || !!(salePick && salePick.range),
    } : null;
    let exactPair = null;
    if (selected) {
      const selectedByMarker = !!(markerSelected && selected === markerSelected);
      const unambiguous = selectedByMarker || (!markerSelected && skuIds.length === 1 && selected === skuIds[0]);
      const hit = allPrices.find((x) => x.sku_id === selected);
      const domExact = (domPricePick && !domPricePick.range && !domPricePick.conflict &&
        domSalePick && !domSalePick.range && !domSalePick.conflict) ? {
        price: domPricePick.value, price_label: domPricePick.label || "优惠前",
        sale_price: domSalePick.value, sale_price_label: domSalePick.label || "券后",
      } : null;
      if (unambiguous && domExact) {
        exactPair = domExact;
      } else if (hit && hit.price && hit.sale_price) {
        exactPair = {
          price: hit.price, price_label: hit.price_label || "优惠前",
          sale_price: hit.sale_price, sale_price_label: hit.sale_price_label || "券后",
        };
      }
    }
    const page = {
      kind: "item",
      item_id: itemId,
      host,
      selected_sku_id: selected,
      price: exactPair ? exactPair.price : null,
      price_label: exactPair ? exactPair.price_label : null,
      sale_price: exactPair ? exactPair.sale_price : null,
      sale_price_label: exactPair ? exactPair.sale_price_label : null,
      price_scope: exactPair ? "sku" : ((display && display.range) ? "aggregate" : "missing"),
      display,
      sku_ids: skuIds,
      sku_count: skuIds.length,
      all_prices: allPrices,
      visible_spec_prices: specs,
      shop_id: data ? data.shopId : null,
    };
    if (requestedSkuId && !exactPair) return { pending: true, page };
    return { ready: true, page };
  };
  const readCurrentDomPrice = () => {
    const rows = domRows();
    const pPick = pickRows(rows.filter((r) => r.kind === "price"));
    const sPick = pickRows(rows.filter((r) => r.kind === "sale"));
    const price = (pPick && !pPick.range && !pPick.conflict) ? pPick.value : null;
    const sale = (sPick && !sPick.range && !sPick.conflict) ? sPick.value : null;
    return {
      price,
      price_label: price ? (pPick.label || "优惠前") : null,
      sale_price: sale,
      sale_price_label: sale ? (sPick.label || "券后") : null,
      sig: `${price || ""}|${sale || ""}`,
    };
  };
  const sweepRemainingSkus = async (page) => {
    if (!sweepSkus || !page || !Array.isArray(page.sku_ids) || page.sku_ids.length <= 1) return { page };
    const data = readData();
    if (!data || !Array.isArray(data.skuIds) || data.skuIds.length <= 1) return { page };
    const skuIds = data.skuIds;
    const skuPaths = data.skuPaths || {};
    const skuNames = data.skuNames || {};
    const collected = new Map();
    for (const row of (page.all_prices || [])) {
      if (row && row.sku_id) collected.set(row.sku_id, { ...row });
    }
    if (page.selected_sku_id && (page.price || page.sale_price)) {
      const cur = collected.get(page.selected_sku_id);
      if (!cur || (!cur.price && page.price) || (!cur.sale_price && page.sale_price)) {
        collected.set(page.selected_sku_id, {
          sku_id: page.selected_sku_id,
          name: (cur && cur.name) || skuNames[page.selected_sku_id] || "",
          price: (cur && cur.price) || page.price || null,
          price_label: (cur && cur.price_label) || page.price_label || "优惠前",
          sale_price: (cur && cur.sale_price) || page.sale_price || null,
          sale_price_label: (cur && cur.sale_price_label) || page.sale_price_label || "券后",
          source: "page_data",
        });
      }
    }
    const needAny = skuIds.some((id) => {
      const c = collected.get(id);
      return !c || (!c.price && !c.sale_price);
    });
    if (!needAny) return { page };
    const sweepDeadline = Date.now() + 55000;
    for (const targetSku of skuIds.slice(0, 40)) {
      if (Date.now() >= sweepDeadline) break;
      const ch = challenge();
      if (ch) return { challenge: ch };
      const existing = collected.get(targetSku);
      if (existing && existing.price && existing.sale_price) continue;
      const targetVids = vidsOfPath(skuPaths[targetSku]);
      if (!targetVids.length) continue;
      const btns = targetVids.map((vid) => findVidButton(vid));
      if (btns.some((btn) => !btn || isElDisabled(btn))) continue;
      const prevDom = readCurrentDomPrice();
      let clicked = false;
      for (const btn of btns) {
        if (!isElSelected(btn)) {
          try { btn.click(); clicked = true; } catch (_) {}
        }
      }
      if (!clicked && selectedMarkerSku(skuIds, skuPaths) !== targetSku) continue;
      const clickAt = Date.now();
      const skuDeadline = Math.min(sweepDeadline, clickAt + 1300);
      let settled = null;
      while (Date.now() < skuDeadline) {
        await wait(65);
        const ch2 = challenge();
        if (ch2) return { challenge: ch2 };
        if (selectedMarkerSku(skuIds, skuPaths) !== targetSku) continue;
        const curDom = readCurrentDomPrice();
        if (!curDom.price && !curDom.sale_price) continue;
        const changed = curDom.sig !== prevDom.sig;
        const waitedEnough = (Date.now() - clickAt) >= 380;
        if (!changed && !waitedEnough) continue;
        await wait(90);
        const ch3 = challenge();
        if (ch3) return { challenge: ch3 };
        if (selectedMarkerSku(skuIds, skuPaths) !== targetSku) continue;
        const confirmDom = readCurrentDomPrice();
        if (confirmDom.sig === curDom.sig && (confirmDom.price || confirmDom.sale_price)) {
          settled = confirmDom;
          break;
        }
      }
      if (settled && (settled.price || settled.sale_price)) {
        collected.set(targetSku, {
          sku_id: targetSku,
          name: skuNames[targetSku] || "",
          price: settled.price || null,
          price_label: settled.price ? (settled.price_label || "优惠前") : null,
          sale_price: settled.sale_price || null,
          sale_price_label: settled.sale_price ? (settled.sale_price_label || "券后") : null,
          source: "page_data",
        });
      }
      // 拟人随机抖动（900~1600ms），避免高频连续点选触发淘宝风控
      await wait(900 + Math.floor(Math.random() * 700));
    }
    page.all_prices = Array.from(collected.values());
    return { page };
  };
  const readInPageDescription = async (page) => {
    const footer = "O1CN01XU1Y2d1Sk7fIMOkeU_!!6000000002284-2-tps-1125-1446.png";
    const imageHost = /^(?:img\d*|gd\d*|gw\d*|cbu01)\.alicdn\.com$/i;
    const productPath = /^\/imgextra\/i\d+\/\d+\/[A-Za-z0-9_!.-]+\.(?:jpe?g|png|gif|webp|avif)$/i;
    const optSuffix = /(\.(?:jpe?g|png|gif|webp))(?:_(?:(?:sum|m|b|\d+x\d+)(?:xz|xc)?|c[xy]\d+i\d+|co0|[qQ]\d+|g|s\d+)+(?:\.jpg)?(?:_\.webp)?|_\.webp)$/i;
    const descSelectors = [
      "#imageTextInfo",
      '[id*="imageText"]',
      ".descV8-container",
      '[class*="descV8-container"]',
      '[class*="descV8"]',
      '[class*="detailDesc"]',
      "#description",
      '[data-spm="description"]',
    ];
    const findContainer = () => {
      for (const sel of descSelectors) {
        try {
          const el = document.querySelector(sel);
          if (el) return el;
        } catch (_) {}
      }
      return null;
    };
    const scanContainer = (root) => {
      if (!root) return [];
      const seen = new Set();
      const out = [];
      let nodes = [];
      try { nodes = [...root.querySelectorAll('img[data-name="singleImage"]')]; } catch (_) {}
      if (!nodes.length) {
        try { nodes = [...root.querySelectorAll("img")]; } catch (_) {}
      }
      for (const img of nodes) {
        const raw = img.getAttribute("data-src") || img.getAttribute("data-lazy-src")
          || img.getAttribute("data-ks-lazyload") || img.getAttribute("data-original") || img.getAttribute("src") || "";
        if (!raw) continue;
        let u;
        try { u = new URL(raw, location.href); } catch (_) { continue; }
        if (u.protocol !== "https:" || u.username || u.password || u.port) continue;
        if (!imageHost.test(u.hostname)) continue;
        let pathname = u.pathname;
        if (pathname.endsWith("/" + footer)) continue;
        const stripped = pathname.replace(optSuffix, "$1");
        if (productPath.test(stripped)) pathname = stripped;
        else if (!productPath.test(pathname)) continue;
        if (img.naturalWidth && img.naturalWidth < 100 && img.naturalHeight && img.naturalHeight < 100) continue;
        const cleanUrl = u.origin + pathname;
        if (seen.has(cleanUrl)) continue;
        seen.add(cleanUrl);
        out.push(cleanUrl);
        if (out.length >= 80) break;
      }
      return out;
    };
    try {
      const target = findContainer();
      if (target && typeof target.scrollIntoView === "function") {
        target.scrollIntoView({ behavior: "instant", block: "start" });
      } else {
        window.scrollTo(0, 1400);
        await wait(350);
        window.scrollTo(0, 2800);
      }
    } catch (_) {}
    let prior = "";
    const descEnd = Date.now() + 3200;
    let best = [];
    while (Date.now() < descEnd) {
      await wait(320);
      const ch = challenge();
      if (ch) return { challenge: ch };
      const container = findContainer();
      const imgs = scanContainer(container);
      if (imgs.length > best.length) best = imgs;
      if (imgs.length) {
        const key = JSON.stringify(imgs);
        if (key === prior) {
          page.desc_images = imgs;
          return { page };
        }
        prior = key;
        try {
          if (container) window.scrollBy(0, 900);
        } catch (_) {}
      }
    }
    if (best.length) page.desc_images = best;
    return { page };
  };
  const deadline = Date.now() + Math.max(0, Number(waitMs) || 0);
  let pendingPage = null;
  let readyPage = null;
  while (true) {
    const ch = challenge();
    if (ch) return { challenge: ch };
    const got = extractOnce();
    if (got.error) return { ready: false, error: got.error };
    if (got.ready) { readyPage = got.page; break; }
    if (got.page) pendingPage = got.page;
    if (Date.now() >= deadline) break;
    await wait(250);
  }
  const finalPage = readyPage || pendingPage;
  if (!finalPage) return { ready: false, error: "timeout" };
  if (sweepSkus) {
    const swept = await sweepRemainingSkus(finalPage);
    if (swept.challenge) return { challenge: swept.challenge };
    const withDesc = await readInPageDescription(swept.page);
    if (withDesc.challenge) return { challenge: withDesc.challenge };
    return { ready: true, page: withDesc.page };
  }
  return { ready: true, page: finalPage };
}

// 店铺分类页只读提取（在页面里执行）：按 data-item-id 取卡，按店铺页自身优化规则还原原图。
async function pageExtractShop(itemId, shopId, waitMs) {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const clean = (v) => (v == null ? "" : String(v)).replace(/\s+/g, " ").trim();
  const digits = (v) => { const s = clean(v); return /^\d{1,20}$/.test(s) ? s : null; };
  const visible = (el) => {
    if (!el) return false;
    try {
      let cur = el;
      while (cur) {
        if (cur.visible === false) return false;
        try {
          if (typeof cur.getAttribute === "function") {
            if (cur.getAttribute("hidden") != null) return false;
            if (String(cur.getAttribute("aria-hidden") || "").toLowerCase() === "true") return false;
            const st = String(cur.getAttribute("style") || "").toLowerCase();
            if (/display\s*:\s*none|visibility\s*:\s*hidden/.test(st)) return false;
          }
        } catch (_) {}
        try {
          const cs = typeof getComputedStyle === "function" ? getComputedStyle(cur) : null;
          if (cs && (cs.visibility === "hidden" || cs.display === "none")) return false;
        } catch (_) {}
        cur = cur.parentElement || cur.parentNode || null;
      }
    } catch (_) { return false; }
    try { if (typeof el.getClientRects === "function" && !el.getClientRects().length) return false; } catch (_) { return false; }
    return true;
  };
  const permissionText = (text) => /(?:没有|无|暂无|缺少|不足).{0,6}(?:权限|访问权限)|权限不足|无权(?:访问|查看|浏览|使用)|禁止访问|拒绝访问|访问被拒绝|无法访问|不能访问|无法查看|不能查看|无权查看|没有权限(?:访问|查看)?|不能查看(?:其他店铺|该店铺|此店铺)|无法查看(?:其他店铺|该店铺)|商家账号.{0,12}(?:不能|无法|无权|不支持|禁止).{0,12}(?:查看|访问|浏览|其他店铺|该店铺)|卖家账号.{0,12}(?:不能|无法|无权|不支持|禁止)|仅(?:支持|限).{0,8}买家|请使用.{0,8}买家账号|当前账号.{0,12}(?:没有权限|无权|不能查看)/.test(text);
  const isDescEl = (el) => {
    try {
      const meta = String(el.className || "") + " " + String(el.getAttribute && el.getAttribute("id") || "");
      return /(?:^|[-_\s])(?:desc|description|detail|intro|sku|spec|attr|product)(?:[-_\s]|$)/i.test(meta);
    } catch (_) { return false; }
  };
  const hasProductData = (el) => {
    try {
      return !!(el.querySelector && el.querySelector('[class*="Price" i],[class*="price" i],[data-vid],[data-sku-id],[data-item-id],[class*="sku" i]'));
    } catch (_) { return false; }
  };
  const visibleCaptchaForm = () => {
    try {
      const words = /验证码|安全验证|请完成验证|请输入验证码|短信验证码|图形验证码|滑块验证|人机验证/;
      for (const form of Array.from(document.querySelectorAll("form"))) {
        if (!visible(form)) continue;
        const controls = Array.from(form.querySelectorAll("input,button,textarea,select,[role='button']")).filter(visible);
        const inputs = controls.filter((el) => {
          const tag = String(el.tagName || "").toLowerCase();
          return tag === "input" || tag === "textarea";
        });
        if (!inputs.length) continue;
        const buttons = controls.filter((el) => {
          const tag = String(el.tagName || "").toLowerCase();
          if (tag === "button") return true;
          if (tag === "input") {
            const type = String(el.getAttribute && el.getAttribute("type") || "").toLowerCase();
            return type === "submit" || type === "button";
          }
          return String(el.getAttribute && el.getAttribute("role") || "").toLowerCase() === "button";
        });
        if (!buttons.length) continue;
        let hasLabel = false;
        const labels = Array.from(form.querySelectorAll("label,legend,span,div,p,h1,h2,h3,h4,h5,h6,[class*='label' i],[class*='title' i],[class*='tip' i]"));
        for (const el of labels) {
          if (!visible(el)) continue;
          const t = clean(el.textContent);
          if (t && t.length <= 80 && words.test(t)) { hasLabel = true; break; }
        }
        if (!hasLabel) {
          for (const el of controls) {
            const t = clean(el.getAttribute && (el.getAttribute("placeholder") || el.getAttribute("aria-label") || el.getAttribute("title")));
            if (t && t.length <= 80 && words.test(t)) { hasLabel = true; break; }
          }
        }
        if (hasLabel) return true;
      }
    } catch (_) {}
    return false;
  };
  const challenge = () => {
    try {
      const title = clean(document.title);
      if (title && permissionText(title)) return "permission_denied";
      const candidates = Array.from(document.querySelectorAll('[role="alert"],[role="dialog"],[role="status"],[class*="permission" i],[id*="permission" i],[class*="denied" i],[id*="denied" i],[class*="forbidden" i],[id*="forbidden" i],[class*="error" i],[id*="error" i],[class*="alert" i],[id*="alert" i],[class*="message" i],[id*="message" i],[class*="notice" i],[id*="notice" i],[class*="tip" i],[id*="tip" i],h1,h2,h3,h4,h5,h6,p,div,span,[data-error],[data-permission]'));
      for (const el of candidates) {
        if (!visible(el) || isDescEl(el) || hasProductData(el)) continue;
        const t = clean(el.textContent);
        if (!t || t.length > 160) continue;
        if (permissionText(t)) return "permission_denied";
      }
    } catch (_) {}
    try {
      const sel = '[id*="captcha" i],[class*="captcha" i],[id*="qrcode" i],[class*="qr-code" i],.nc-container,.nc_scale,.baxia-dialog,[id*="baxia" i],[class*="baxia" i],[id*="challenge" i],[class*="challenge" i],[id*="slider" i],iframe[src*="punish"],iframe[src*="captcha"],form[action*="punish" i],form[action*="captcha" i],form[action*="verify" i],form[action*="challenge" i],form[action*="security" i],form[id*="captcha" i],form[class*="captcha" i],form[name*="captcha" i],form[name*="verify" i],form[id*="verify" i],form[class*="verify" i],input[name*="captcha" i],input[id*="captcha" i],[data-captcha],[data-challenge]';
      if (Array.from(document.querySelectorAll(sel)).some(visible)) return "risk";
    } catch (_) {}
    if (visibleCaptchaForm()) return "risk";
    try {
      let host = String(location.hostname || ""), path = String(location.pathname || "");
      if ((!host || !path) && location.href) { try { const u = new URL(location.href); host = host || u.hostname; path = path || u.pathname; } catch (_) {} }
      const hp = host + "/" + path;
      if (/(captcha|punish|verify|challenge|security|safecenter|_____tmd_____)/i.test(hp)) return "risk";
      if (/(denied|forbidden)/i.test(hp)) return "permission_denied";
      if (/login|passport/i.test(hp)) return "login";
    } catch (_) {}
    try {
      const title = clean(document.title);
      if (title && /请登录|扫码登录/.test(title)) return "login";
      if (title && /安全验证|验证码|访问受限|请求过于频繁|操作过于频繁|拒绝访问|请完成验证/.test(title)) return "risk";
      const bodyText = clean((document.body && document.body.innerText) || "").slice(0, 1500);
      if (bodyText && /访问异常提示|系统检测到当前访问存在异常/.test(bodyText)) return "risk";
    } catch (_) {}
    return null;
  };
  const allowedHost = /^(?:img\d*|gd\d*|gw\d*|cbu01)\.alicdn\.com$/i;
  const readAnchor = () => {
    const found = [];
    const add = (v) => { const d = digits(v); if (d) found.push(d); };
    try {
      const roots = [window.__ICE_APP_CONTEXT__, window.__INIT_DATA__, window.__PRELOADED_STATE__,
        window.__NEXT_DATA__, window.__APP_DATA__, window.__SHOP_DATA__];
      for (const ctx of roots) {
        if (!ctx || typeof ctx !== "object") continue;
        const stack = [[ctx, 0]], seen = new Set();
        let count = 0;
        while (stack.length && count < 3000) {
          const pair = stack.pop();
          const o = pair[0], d = pair[1];
          if (!o || typeof o !== "object" || d > 7 || seen.has(o)) continue;
          seen.add(o); count++;
          let keys;
          try { keys = Object.keys(o); } catch (_) { continue; }
          if (keys.length > 80) continue;
          for (const k of keys) {
            const v = o[k];
            if (/^(?:shopId|shop_id|shopID|sellerShopId|shopid)$/i.test(k)) add(v);
            if (v && typeof v === "object" && !Array.isArray(v) && d < 7) stack.push([v, d + 1]);
          }
        }
      }
    } catch (_) {}
    try {
      for (const el of Array.from(document.querySelectorAll('[data-shop-id],[data-shopid],[data-shop_id],[data-seller-shop-id],meta[name="shopId" i],meta[name="shopid" i],meta[name="shop_id" i],meta[name="sellerShopId" i],meta[property="shopId" i],meta[property="shop_id" i],input[name="shopId" i],input[name="shopid" i],input[name="shop_id" i],input[name="sellerShopId" i]'))) {
        if (!el) continue;
        if (String(el.tagName || "").toLowerCase() === "meta") add(el.getAttribute && (el.getAttribute("content") || el.getAttribute("value")));
        else add(el.getAttribute && (el.getAttribute("data-shop-id") || el.getAttribute("data-shopid") || el.getAttribute("data-shop_id") || el.getAttribute("data-seller-shop-id") || el.getAttribute("value")));
      }
    } catch (_) {}
    try {
      if (window.shopId != null) add(window.shopId);
      if (window.__SHOP_ID__ != null) add(window.__SHOP_ID__);
      if (window.__shopId != null) add(window.__shopId);
    } catch (_) {}
    const uniq = Array.from(new Set(found));
    if (uniq.length > 1) return { id: null, conflict: true };
    return { id: uniq[0] || null, conflict: false };
  };
  const optSuffix = /(\.(?:jpe?g|png|gif|webp))(?:_(?:(?:sum|m|b|\d+x\d+)(?:xz|xc)?|c[xy]\d+i\d+|co0|[qQ]\d+|g|s\d+)+(?:\.jpg)?(?:_\.webp)?|_\.webp)$/i;
  const restore = (raw) => {
    if (typeof raw !== "string") return null;
    let s = raw.trim();
    if (!s || s.length > 2048 || /\s/.test(s)) return null;
    if (s.startsWith("//")) s = "https:" + s;
    else if (s.startsWith("http://")) s = "https://" + s.slice(7);
    let u;
    try { u = new URL(s); } catch (_) { return null; }
    if (u.protocol !== "https:" || u.username || u.password || u.port || u.hash) return null;
    if (!allowedHost.test(u.hostname)) return null;
    let pathname = u.pathname;
    if (!pathname || pathname.length > 1024) return null;
    if (/tps-2-2\./i.test(pathname) || /placeholder/i.test(pathname)) return null;
    let stripped = pathname;
    for (let i = 0; i < 3; i++) {
      const next = stripped.replace(optSuffix, "$1");
      if (next === stripped) break;
      stripped = next;
    }
    if (!/\.(?:jpe?g|png|gif|webp)$/i.test(stripped)) return null;
    if (!/^\/[A-Za-z0-9._~!$&'()*+,;=:@%\/-]+$/.test(stripped)) return null;
    const source = stripped === pathname ? "dom_direct" : "dom_optimized_stripped";
    const search = source === "dom_direct" && u.search && u.search.length <= 256 && !/[\s\u0000-\u001f]/.test(u.search) ? u.search : "";
    return { url: "https://" + u.hostname + stripped + search, source };
  };
  const extractOnce = () => {
    let cards = [];
    try { cards = Array.from(document.querySelectorAll('[data-item-id="' + itemId + '"]')); } catch (_) {}
    if (!cards.length) return { pending: true };
    const card = cards.find(visible) || cards[0];
    if (!card || (card.getAttribute && card.getAttribute("data-item-id") !== itemId)) return { pending: true };
    let imgs = [];
    try {
      imgs = String(card.tagName || "").toUpperCase() === "IMG" ? [card] : Array.from(card.querySelectorAll("img"));
    } catch (_) {}
    const candidates = [];
    for (const img of imgs) {
      if (!img) continue;
      const raws = [];
      try { if (img.currentSrc) raws.push(img.currentSrc); } catch (_) {}
      try { const s = img.getAttribute("src"); if (s) raws.push(s); } catch (_) {}
      try { if (img.src) raws.push(img.src); } catch (_) {}
      try { const s = img.getAttribute("data-src"); if (s) raws.push(s); } catch (_) {}
      try {
        const ss = img.getAttribute("srcset") || "";
        if (ss) raws.push(ss.split(",")[0].trim().split(/\s+/)[0]);
      } catch (_) {}
      const seenRaw = new Set();
      for (const raw of raws) {
        if (!raw || seenRaw.has(raw)) continue;
        seenRaw.add(raw);
        const restored = restore(raw);
        if (!restored) continue;
        let score = 0;
        try {
          const path = new URL(restored.url).pathname;
          if (/\/imgextra\//i.test(path)) score += 3;
          if (/\/bao\/uploaded\//i.test(path)) score += 1;
          if (/\/O1CN/i.test(path)) score += 2;
          if (/tps-\d+-\d+/.test(path)) score -= 5;
        } catch (_) {}
        candidates.push({ ...restored, score });
      }
    }
    if (!candidates.length) return { pending: true, cardFound: true };
    candidates.sort((a, b) => b.score - a.score);
    const best = candidates[0];
    const anchor = readAnchor();
    return { ready: true, page: {
      kind: "shop", item_id: itemId, shop_id: anchor.conflict ? null : (anchor.id || shopId || null),
      anchored_shop_id: anchor.id || null, anchored_shop_conflict: anchor.conflict === true,
      card_item_id: itemId, image_url: best.url, image_url_source: best.source,
    } };
  };
  const deadline = Date.now() + Math.max(0, Number(waitMs) || 0);
  let cardFound = false;
  while (true) {
    const ch = challenge();
    if (ch) return { challenge: ch };
    const got = extractOnce();
    if (got.ready) return { ready: true, page: got.page };
    if (got.cardFound) cardFound = true;
    if (Date.now() >= deadline) break;
    await wait(250);
  }
  return { ready: false, error: cardFound ? "parse_failed" : "timeout" };
}

async function pageFetch(u, method, body, referrer, xsrf, form) {
  try {
    const init = { credentials: "include" };
    if (method === "POST") {
      // form：跨域网关用表单发（不触发预检，2026-11-19 起达摩盘广告网关不放行 JSON 的预检）；只带 Content-Type，不加别的头
      const headers = form ? { "Content-Type": "application/x-www-form-urlencoded" }
        : { "Content-Type": "application/json", "Accept": "application/json, text/plain, */*", "X-Requested-With": "XMLHttpRequest" };
      const hit = !form && xsrf && document.cookie.split("; ").find((c) => c.startsWith(xsrf + "="));
      if (hit) headers["X-XSRF-TOKEN"] = decodeURIComponent(hit.slice(xsrf.length + 1));
      Object.assign(init, { method: "POST", headers, body: body || "{}" });
      if (referrer) init.referrer = referrer;
    }
    const r = await fetch(u, init);
    let text;
    // 生意参谋搜索词导出是二进制 XLS，response.text() 会损坏原始字节。
    const exportUrl = new URL(u);
    if (r.ok && !r.redirected && exportUrl.origin === "https://sycm.taobao.com"
        && exportUrl.pathname === "/cc/item/title/word/excel.json") {
      const bytes = new Uint8Array(await r.arrayBuffer());
      const xlsSignature = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1];
      if (xlsSignature.every((byte, index) => bytes[index] === byte)
          || /attachment/i.test(r.headers.get("Content-Disposition") || "")) {
        let binary = "";
        for (let i = 0; i < bytes.length; i += 0x8000) {
          binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        }
        text = "sycm-title-export;base64," + btoa(binary);
      } else {
        text = new TextDecoder().decode(bytes);
      }
    } else {
      text = await r.text();
    }
    const out = { status: r.status, text };
    if (r.redirected) out.landed = r.url;   // 平台把请求转去了别的地址（登录页、排队页）
    return out;
  } catch (e) {
    // 跟着跳转失败（比如被转去 http 的排队页，被浏览器拦下）：不跟跳转再问一次，确认是不是被转走了。
    // 探针只用不带请求体的 GET：转不转走只跟地址和 cookie 有关，绝不再发一遍请求体（防止重复提交）。
    try {
      const r2 = await fetch(u, { credentials: "include", redirect: "manual" });
      if (r2.type === "opaqueredirect") return { status: 0, text: "", redirectedAway: true };
    } catch (_) { /* 真的是网络问题 */ }
    return { error: String(e), network: true };
  }
}

// 后台直接请求一个商品页：带浏览器的登录，跟着跳转；被转去没有权限的地址（风控页）时报 redirectedAway
async function fetchPage(u) {
  try {
    const r = await fetch(u, { credentials: "include" });
    const out = { status: r.status, text: await r.text(), attempts: 1, tab: { id: 0, url: "插件后台" } };
    if (r.redirected) out.landed = r.url;
    return out;
  } catch (e) {
    try {
      const r2 = await fetch(u, { credentials: "include", redirect: "manual" });
      if (r2.type === "opaqueredirect") return { status: 0, text: "", redirectedAway: true, attempts: 1 };
    } catch (_) { /* 真的是网络问题 */ }
    return { error: "请求商品页失败：" + String(e), attempts: 1 };
  }
}

async function runInPageInner(job, uidHint) {
  if (Object.hasOwn(job, "competitorPage")) return runCompetitorPage(job, uidHint);
  // tracknick 身份预检改为本地 chrome.cookies 读取（已有权限），绝不再打开 robots 页面。
  if (job.cookie === "tracknick" && job.launch === "https://item.taobao.com/robots.txt") {
    const c = await chrome.cookies.get({ url: "https://item.taobao.com/", name: "tracknick" });
    return { value: c ? c.value : "" };
  }
  const site = SITES[job.launch];
  if (isPage(site, job)) return fetchPage(job.url);
  const httpOnly = (site.HTTPONLY || []).includes(job.cookie);
  if (job.cookie && (httpOnly || site.COOKIE_URL)) {   // 登记过的名字才走到这里（allowed() 已核过 COOKIES 白名单）
    // HttpOnly 的（如 unb）：仍只读发射台本站；配了 COOKIE_URL 的令牌：按接口域名读，令牌挂在哪一层都能拿到
    const url = httpOnly ? new URL(job.launch).origin + "/" : site.COOKIE_URL;
    const c = await chrome.cookies.get({ url, name: job.cookie });
    return { value: c ? c.value : "" };
  }
  let last = null;
  // 只读查询重试有上限：普通请求 3 次；POST 收紧到 2 次（重发代价更高）；noRetry 严格单发
  const maxAttempts = job.noRetry ? 1 : (job.method === "POST" ? 2 : 3);
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      const tab = await launchTab(job.launch);
      const [res] = await chrome.scripting.executeScript(job.cookie
        ? { target: { tabId: tab.id }, world: "MAIN", args: [job.cookie], func: pageReadCookie }
        : { target: { tabId: tab.id }, world: "MAIN", func: pageFetch,
            args: [job.url, job.method || "GET", job.body || "", site.REFERRER || "", site.XSRF || "", !!job.form] });
      const out = res && res.result;
      // 现场：从哪个标签页发的、试了几次（写进日志，排查「发射台停在别处」「换号后旧页面」这类问题）
      if (out && !out.network) return { ...out, attempts: attempt + 1, tab: { id: tab.id, url: (tab.url || "").split("?")[0] } };
      last = (out && out.error) || "页面没有返回结果";
    } catch (e) {
      if (e instanceof NotLanded) return { error: e.message, notLanded: true };   // 没登录或没权限：重试没用
      last = String(e);                 // 发射台可能被丢弃/关闭了：下一轮换一个新的
      // 页面打不开每次要等 25 秒：最多试两次，赶在命令行 60 秒超时之前把原因报回去
      if (e instanceof PageNotOpened && attempt >= 1) break;
    }
    log("请求失败，准备重试", attempt + 1, isCompetitorScopedJob(job) ? "page_unavailable" : last);
    await sleep(1500 * (attempt + 1));
  }
  return { error: (maxAttempts > 1 ? "请求失败（已重试）：" : "请求失败：") + last, attempts: maxAttempts };
}

const COMPETITOR_PAGE_LOAD_MS = 12000;
const COMPETITOR_PAGE_WAIT_MS = 5000;
const COMPETITOR_PAGE_POLL_MS = 200;
const COMPETITOR_PAGE_OWNED_PREFIX = "competitor-page:";

function followReplacedTab(tabId) {
  let id = tabId;
  for (let i = 0; i < 8 && replacedBy[id]; i++) id = replacedBy[id];
  return id;
}

function classifyCompetitorUrl(rawUrl, p, strictSku, allowSkuChange = false) {
  if (!rawUrl || typeof rawUrl !== "string") return "pending";
  let u;
  try { u = new URL(rawUrl); } catch (_) { return "other"; }
  if (u.protocol !== "https:") return "other";
  const hp = u.hostname + u.pathname;
  if (LOGIN_HOSTS.includes(u.hostname) || /(^|\/)login(?:\.|\/|$)/i.test(u.pathname)
      || /(^|\/)passport(?:\.|\/|$)/i.test(u.pathname) || u.hostname === "passport.alibaba.com") return "login";
  if (/(captcha|punish|verify|challenge|security|safecenter|_____tmd_____)/i.test(hp)) return "risk";
  if (/(denied|forbidden)/i.test(hp)) return "permission_denied";
  if (u.hostname === "error.taobao.com") return "risk";
  if (p.kind === "desc") {
    return competitorDescriptionUrl(rawUrl, p.itemId, true) === competitorDescriptionUrl(p.descUrl, p.itemId)
      ? "ok" : "other";
  }
  if (p.kind === "item") {
    if (!["detail.tmall.com", "item.taobao.com"].includes(u.hostname)) return "other";
    if (u.pathname !== "/item.htm") return "other";
    const ids = u.searchParams.getAll("id");
    if (ids.length !== 1 || ids[0] !== p.itemId) return "other";
    if (p.skuId) {
      const skus = u.searchParams.getAll("skuId");
      if (skus.length > 1) return "other";
      if (allowSkuChange) {
        if (skus.length === 1 && !competitorPageId(skus[0])) return "other";
      } else {
        if (skus.length === 1 && skus[0] !== p.skuId) return "other";
        if (strictSku && skus.length !== 1) return "other";
      }
    }
    return "ok";
  }
  if (p.kind === "shop") {
    const host = u.hostname.toLowerCase();
    const numeric = /^shop(\d{1,20})\.taobao\.com$/.exec(host);
    if (!numeric
        && !/^(?!detail\.|login\.|www\.|list\.|s\.|uland\.|passport\.)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tmall\.com$/.test(host)) return "other";
    if (u.pathname !== "/category.htm") return "other";
    const tops = u.searchParams.getAll("topIds");
    if (tops.length !== 1 || tops[0] !== p.itemId) return "other";
    const targetShopId = competitorShopId(p);
    if (numeric && targetShopId && numeric[1] !== targetShopId) return "not_found";
    return "ok";
  }
  return "other";
}

function buildCompetitorPageUrl(p) {
  if (p.kind === "desc") return p.descUrl;
  if (p.kind === "html") {
    return "https://" + p.host + "/item.htm?id=" + p.itemId + "&skuId=" + p.skuId
      + (p.miId ? "&mi_id=" + encodeURIComponent(p.miId) : "");
  }
  if (p.kind === "item") {
    return "https://" + (p.host || "detail.tmall.com") + "/item.htm?id=" + p.itemId
      + (p.skuId ? "&skuId=" + p.skuId : "")
      + (p.miId ? "&mi_id=" + encodeURIComponent(p.miId) : "");
  }
  if (p.shopUrl) {
    const u = new URL(p.shopUrl);
    return "https://" + u.hostname + "/category.htm?topIds=" + encodeURIComponent(p.itemId);
  }
  return "https://shop" + p.shopId + ".taobao.com/category.htm?topIds=" + encodeURIComponent(p.itemId);
}

async function pageExtractDescription(expectedItem, waitMs) {
  const end = Date.now() + waitMs;
  const footer = "O1CN01XU1Y2d1Sk7fIMOkeU_!!6000000002284-2-tps-1125-1446.png";
  const imageHost = /^(?:img\d*|gd\d*|gw\d*|cbu01)\.alicdn\.com$/;
  const productPath = /^\/imgextra\/i\d+\/\d+\/[A-Za-z0-9_!.-]+\.(?:jpe?g|png|gif|webp|avif)$/i;
  let prior = "";
  let counts = [0, 0];
  const visible = node => node.getClientRects().length && getComputedStyle(node).visibility !== "hidden";
  while (Date.now() < end) {
    const login = [...document.querySelectorAll('iframe[src*="login.taobao.com/member/login"], iframe[src*="login.m.taobao.com"]')];
    if (login.some(visible)) return { challenge: "login" };
    const challenge = [...document.querySelectorAll('#nc-container,#nc_scale,[id^="rgv587"],iframe[src*="captcha"],iframe[src*="punish"]')];
    if (challenge.some(visible)) return { challenge: "risk" };
    const urls = [];
    let unsupported = false;
    let images = [...document.querySelectorAll('#root .descV8-container img[data-name="singleImage"]')];
    if (!images.length) {
      images = [...document.querySelectorAll('#root .descV8-container img, #root .desc-root img, #root img')].filter((img) => {
        const raw = img.getAttribute("data-src") || img.getAttribute("data-lazy-src")
          || img.getAttribute("data-ks-lazyload") || img.getAttribute("data-original") || img.getAttribute("src") || "";
        return /\/imgextra\/i\d+\/\d+\//i.test(raw);
      });
    }
    for (const img of images) {
      const raw = img.getAttribute("data-src") || img.getAttribute("data-lazy-src")
        || img.getAttribute("data-ks-lazyload") || img.getAttribute("data-original") || img.getAttribute("src");
      if (!raw) { unsupported = true; continue; }
      let url;
      try { url = new URL(raw, location.href); } catch (_) { unsupported = true; continue; }
      if (url.pathname.endsWith("/" + footer)) continue;
      if (url.protocol !== "https:" || url.username || url.password || url.port
          || !imageHost.test(url.hostname) || !productPath.test(url.pathname)) {
        if (img.naturalWidth && img.naturalWidth < 100 && img.naturalHeight < 100) continue;
        unsupported = true;
        continue;
      }
      urls.push(url.origin + url.pathname);
    }
    counts = [images.length, urls.length];
    if (urls.length > 80) return { error: "parse_failed" };
    if (!unsupported && urls.length && document.readyState === "complete"
        && new URL(location.href).searchParams.get("id") === expectedItem) {
      const key = JSON.stringify(urls);
      if (key === prior) return { ready: true, page: { item_id: expectedItem, images: urls } };
      prior = key;
    } else prior = "";
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  return { error: "parse_failed", counts };
}

function competitorShopId(p) {
  if (p.shopId) return p.shopId;
  if (p.shopUrl) {
    try {
      const m = /^shop(\d{1,20})\.taobao\.com$/i.exec(new URL(p.shopUrl).hostname);
      if (m) return m[1];
    } catch (_) {}
  }
  return "";
}

function sanitizePriceText(v) {
  if (typeof v !== "string" && typeof v !== "number") return null;
  const s = String(v).trim();
  return /^\d{1,9}(?:\.\d{1,2})?$/.test(s) ? s : null;
}

function sanitizeLabel(v, fallback) {
  if (typeof v !== "string") return fallback;
  const s = v.trim();
  return s && s.length <= 12 ? s : fallback;
}

function sanitizePageId(v) {
  return typeof v === "string" && /^\d{1,20}$/.test(v) ? v : null;
}

function sanitizePageIdArray(v) {
  if (!Array.isArray(v)) return [];
  const out = [];
  for (const x of v) {
    const id = sanitizePageId(x);
    if (id && !out.includes(id)) out.push(id);
    if (out.length >= 200) break;
  }
  return out;
}

function sanitizeDisplay(v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const price = sanitizePriceText(v.price);
  const sale = sanitizePriceText(v.sale_price);
  if (!price && !sale) return null;
  return {
    price, price_label: price ? sanitizeLabel(v.price_label, "优惠前") : null,
    sale_price: sale, sale_price_label: sale ? sanitizeLabel(v.sale_price_label, "券后") : null,
    range: v.range === true,
  };
}

function sanitizeAllPrices(v, skuIds) {
  if (!Array.isArray(v)) return [];
  const out = [];
  for (const item of v) {
    if (!item || typeof item !== "object") continue;
    const sku = sanitizePageId(item.sku_id);
    if (!sku || out.some((x) => x.sku_id === sku)) continue;
    if (skuIds.length && !skuIds.includes(sku)) continue;
    const price = sanitizePriceText(item.price);
    const sale = sanitizePriceText(item.sale_price);
    if (!price && !sale) continue;
    const name = typeof item.name === "string" ? item.name.replace(/\s+/g, " ").trim().slice(0, 200) : "";
    out.push({
      sku_id: sku, name,
      price, price_label: price ? sanitizeLabel(item.price_label, "优惠前") : null,
      sale_price: sale, sale_price_label: sale ? sanitizeLabel(item.sale_price_label, "券后") : null,
      source: "page_data",
    });
    if (out.length >= 100) break;
  }
  return out;
}

function sanitizeVisibleSpecs(v) {
  if (!Array.isArray(v)) return [];
  const out = [];
  for (const item of v) {
    if (!item || typeof item !== "object") continue;
    const price = sanitizePriceText(item.price);
    const sale = sanitizePriceText(item.sale_price);
    if (!price && !sale) continue;
    const vid = typeof item.vid === "string" && /^-?\d{1,20}$/.test(item.vid) ? item.vid : null;
    if (!vid) continue;
    const name = typeof item.name === "string" ? item.name.replace(/\s+/g, " ").trim().slice(0, 120) : "";
    out.push({
      vid, sku_id: sanitizePageId(item.sku_id), name,
      price, price_label: price ? sanitizeLabel(item.price_label, "优惠前") : null,
      sale_price: sale, sale_price_label: sale ? sanitizeLabel(item.sale_price_label, "券后") : null,
    });
    if (out.length >= 50) break;
  }
  return out;
}

function sanitizeDescImages(v) {
  if (!Array.isArray(v)) return [];
  const imageHost = /^(?:img\d*|gd\d*|gw\d*|cbu01)\.alicdn\.com$/i;
  const productPath = /^\/imgextra\/i\d+\/\d+\/[A-Za-z0-9_!.-]+\.(?:jpe?g|png|gif|webp|avif)$/i;
  const out = [];
  const seen = new Set();
  for (const raw of v) {
    if (typeof raw !== "string" || raw.length > 2048 || /\s/.test(raw)) continue;
    let u;
    try { u = new URL(raw); } catch (_) { continue; }
    if (u.protocol !== "https:" || u.username || u.password || u.port || u.hash) continue;
    if (!imageHost.test(u.hostname) || !productPath.test(u.pathname)) continue;
    const clean = u.origin + u.pathname;
    if (seen.has(clean)) continue;
    seen.add(clean);
    out.push(clean);
    if (out.length >= 80) break;
  }
  return out;
}

function sanitizeItemPage(raw, itemId, host) {
  if (!raw || typeof raw !== "object" || raw.kind !== "item" || raw.item_id !== itemId || raw.host !== host) return null;
  const skuIds = sanitizePageIdArray(raw.sku_ids);
  const selected = sanitizePageId(raw.selected_sku_id);
  let price = sanitizePriceText(raw.price);
  let sale = sanitizePriceText(raw.sale_price);
  let scope = ["sku", "aggregate", "missing"].includes(raw.price_scope) ? raw.price_scope : "missing";
  if (scope !== "sku" || !selected || !price || !sale || (skuIds.length && !skuIds.includes(selected))) {
    if (scope === "sku") scope = "missing";
    price = null;
    sale = null;
  }
  const descImages = sanitizeDescImages(raw.desc_images);
  return {
    kind: "item", item_id: itemId, host, selected_sku_id: selected,
    price, price_label: price ? sanitizeLabel(raw.price_label, "优惠前") : null,
    sale_price: sale, sale_price_label: sale ? sanitizeLabel(raw.sale_price_label, "券后") : null,
    price_scope: scope, display: sanitizeDisplay(raw.display), sku_ids: skuIds, sku_count: skuIds.length,
    all_prices: sanitizeAllPrices(raw.all_prices, skuIds),
    visible_spec_prices: sanitizeVisibleSpecs(raw.visible_spec_prices),
    ...(descImages.length ? { desc_images: descImages } : {}),
    shop_id: sanitizePageId(raw.shop_id),
  };
}

function sanitizeImageUrl(raw) {
  if (typeof raw !== "string" || raw.length > 2048 || /\s/.test(raw)) return null;
  let u;
  try { u = new URL(raw); } catch (_) { return null; }
  if (u.protocol !== "https:" || u.username || u.password || u.port || u.hash) return null;
  if (!/^(?:img\d*|gd\d*|gw\d*|cbu01)\.alicdn\.com$/i.test(u.hostname)) return null;
  if (!/^\/[A-Za-z0-9._~!$&'()*+,;=:@%\/-]+$/.test(u.pathname)) return null;
  if (!/\.(?:jpe?g|png|gif|webp)$/i.test(u.pathname)) return null;
  if (/tps-2-2\./i.test(u.pathname) || /placeholder/i.test(u.pathname)) return null;
  if (u.search.length > 256 || /[\s\u0000-\u001f]/.test(u.search)) return null;
  return "https://" + u.hostname + u.pathname + u.search;
}

function hasImageOptimizerSuffix(url) {
  try {
    const pathname = new URL(url).pathname;
    return /(\.(?:jpe?g|png|gif|webp))(?:_(?:(?:sum|m|b|\d+x\d+)(?:xz|xc)?|c[xy]\d+i\d+|co0|[qQ]\d+|g|s\d+)+(?:\.jpg)?(?:_\.webp)?|_\.webp)$/i.test(pathname);
  } catch (_) { return true; }
}

function shopTrustedHost(p) {
  if (!p || typeof p.shopUrl !== "string") return "";
  try { return new URL(p.shopUrl).hostname.toLowerCase(); } catch (_) { return ""; }
}

function resolveShopIdentity(p, host, raw) {
  if (!raw || typeof raw !== "object" || raw.anchored_shop_conflict === true) return null;
  const target = competitorShopId(p);
  const trustedHost = shopTrustedHost(p);
  const h = String(host || "").toLowerCase();
  if (!h) return null;
  const anchor = sanitizePageId(raw.anchored_shop_id);
  const numeric = /^shop(\d{1,20})\.taobao\.com$/.exec(h);
  const custom = /^(?!detail\.|login\.|www\.|list\.|s\.|uland\.|passport\.)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tmall\.com$/.test(h);
  if (!numeric && !custom) return null;
  if (numeric) {
    const hid = numeric[1];
    if (target && hid !== target) return null;
    if (!target && trustedHost && trustedHost !== h) return null;
    if (anchor && anchor !== hid) return null;
    return { host: h, shop_id: hid };
  }
  if (anchor) {
    if (target && anchor !== target) return null;
    return { host: h, shop_id: anchor };
  }
  if (target && trustedHost && trustedHost === h) return { host: h, shop_id: target };
  return null;
}

function sanitizeShopPage(raw, itemId, shopId, opts) {
  if (!raw || typeof raw !== "object" || raw.kind !== "shop" || raw.item_id !== itemId) return null;
  const image = sanitizeImageUrl(raw.image_url);
  if (!image) return null;
  const source = raw.image_url_source === "dom_direct" || raw.image_url_source === "dom_optimized_stripped" ? raw.image_url_source : null;
  if (!source) return null;
  if (source === "dom_optimized_stripped" && hasImageOptimizerSuffix(image)) return null;
  if (raw.anchored_shop_conflict === true) return null;
  const o = opts && typeof opts === "object" ? opts : {};
  const host = typeof o.host === "string" && o.host ? o.host.toLowerCase()
    : (typeof raw.host === "string" && raw.host ? raw.host.toLowerCase() : "");
  let proven = sanitizePageId(shopId);
  const anchor = sanitizePageId(raw.anchored_shop_id);
  if (anchor && proven && anchor !== proven) return null;
  if (host) {
    const numeric = /^shop(\d{1,20})\.taobao\.com$/.exec(host);
    const custom = /^(?!detail\.|login\.|www\.|list\.|s\.|uland\.|passport\.)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.tmall\.com$/.test(host);
    if (!numeric && !custom) return null;
    if (numeric) {
      if (proven && numeric[1] !== proven) return null;
      if (anchor && anchor !== numeric[1]) return null;
      proven = numeric[1];
    } else if (anchor) {
      if (proven && anchor !== proven) return null;
      proven = anchor;
    } else if (!(o.trustedHost === true && proven)) {
      return null;
    }
  } else if (!proven) {
    proven = anchor || sanitizePageId(raw.shop_id);
  }
  if (!proven) return null;
  return {
    kind: "shop", item_id: itemId, shop_id: proven,
    ...(host ? { host } : {}),
    card_item_id: itemId, image_url: image, image_url_source: source, verified: true,
  };
}

function competitorNormalWindow(win) {
  if (!win || typeof win !== "object" || !Number.isInteger(win.id)) return null;
  if (win.type && win.type !== "normal") return null;
  if (win.incognito === true) return null;
  return win.id;
}

// 页面后备只允许在“本资料已有 normal 窗口”里以非激活标签打开；绝不新建窗口或抢焦点。
async function competitorNormalWindowId() {
  const api = typeof chrome !== "undefined" && chrome ? chrome.windows : null;
  if (!api) return null;
  if (typeof api.getLastFocused === "function") {
    try {
      const id = competitorNormalWindow(await api.getLastFocused({ windowTypes: ["normal"] }));
      if (id !== null) return id;
    } catch (_) {}
  }
  if (typeof api.getAll === "function") {
    try {
      const wins = await api.getAll({ windowTypes: ["normal"] });
      if (Array.isArray(wins)) {
        for (const win of wins) {
          const id = competitorNormalWindow(win);
          if (id !== null) return id;
        }
      }
    } catch (_) {}
  }
  return null;
}

async function waitCompetitorTab(tabId, p, opts = {}) {
  const deadline = Date.now() + COMPETITOR_PAGE_LOAD_MS;
  const strictSku = opts.strictSku === true;
  const previousUrl = typeof opts.previousUrl === "string" ? opts.previousUrl : "";
  const targetUrl = typeof opts.targetUrl === "string" ? opts.targetUrl : "";
  const guard = typeof opts.guard === "function" ? opts.guard : null;
  let id = followReplacedTab(tabId);
  let otherSince = 0;
  let emptySince = 0;
  while (Date.now() < deadline) {
    if (guard && !(await guard())) return { errorCode: "page_unavailable", tabId: followReplacedTab(id), stopped: true };
    id = followReplacedTab(id);
    let tab;
    try { tab = await chrome.tabs.get(id); } catch (_) { return { errorCode: "page_unavailable", tabId: id, stopped: true }; }
    if (!tab) return { errorCode: "page_unavailable", tabId: id, stopped: true };
    if (guard && !(await guard())) return { errorCode: "page_unavailable", tabId: followReplacedTab(id), stopped: true };
    if (tab.active === true) return { errorCode: "page_unavailable", tabId: id, stopped: true, takenOver: true };
    if (tab.url) {
      emptySince = 0;
      const kind = classifyCompetitorUrl(tab.url, p, strictSku);
      if (kind === "login" || kind === "risk" || kind === "permission_denied" || kind === "not_found") return { errorCode: kind, tabId: id };
      const complete = tab.status === "complete" || tab.status === undefined;
      const stale = !!(previousUrl && targetUrl && previousUrl !== targetUrl && tab.url === previousUrl);
      if (kind === "ok" && complete && !stale) return { tabId: id, tab };
      if (stale) otherSince = 0;
      else if (kind === "other" && complete) {
        if (!otherSince) otherSince = Date.now();
        else if (Date.now() - otherSince > 2500) return { errorCode: "page_unavailable", tabId: id };
      } else otherSince = 0;
    } else {
      otherSince = 0;
      if (tab.status === "complete" || tab.status === undefined) {
        if (!emptySince) emptySince = Date.now();
        else if (Date.now() - emptySince > 2500) return { errorCode: "page_unavailable", tabId: id };
      } else emptySince = 0;
    }
    await sleep(COMPETITOR_PAGE_POLL_MS);
  }
  return { errorCode: "timeout", tabId: followReplacedTab(id) };
}

async function extractCompetitorPage(tabId, p, func, args, opts = {}) {
  const strictSku = opts.strictSku === true;
  const guard = typeof opts.guard === "function" ? opts.guard : null;
  if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
  const id = followReplacedTab(tabId);
  let tab;
  try { tab = await chrome.tabs.get(id); } catch (_) { return { errorCode: "page_unavailable", stopped: true }; }
  if (!tab) return { errorCode: "page_unavailable", stopped: true };
  if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
  if (tab.active === true) return { errorCode: "page_unavailable", stopped: true, takenOver: true };
  const pre = classifyCompetitorUrl(tab.url, p, strictSku);
  if (pre === "login" || pre === "risk" || pre === "permission_denied" || pre === "not_found") return { errorCode: pre };
  if (pre !== "ok") return { errorCode: "page_unavailable" };
  if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
  let result;
  try {
    const [r] = await chrome.scripting.executeScript({ target: { tabId: id }, world: p.kind === "desc" ? "ISOLATED" : "MAIN", func, args });
    result = r && r.result;
  } catch (_) {
    let after;
    try { after = await chrome.tabs.get(followReplacedTab(id)); } catch (_) { return { errorCode: "page_unavailable", stopped: true }; }
    if (!after) return { errorCode: "page_unavailable", stopped: true };
    if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
    if (after.active === true) return { errorCode: "page_unavailable", stopped: true, takenOver: true };
    if (after.url) {
      const k = classifyCompetitorUrl(after.url, p, strictSku);
      if (k === "login" || k === "risk" || k === "permission_denied" || k === "not_found") return { errorCode: k };
    }
    return { errorCode: "page_unavailable" };
  }
  if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
  let after;
  try { after = await chrome.tabs.get(followReplacedTab(id)); } catch (_) { return { errorCode: "page_unavailable", stopped: true }; }
  if (!after) return { errorCode: "page_unavailable", stopped: true };
  if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
  if (after.active === true) return { errorCode: "page_unavailable", stopped: true, takenOver: true };
  const post = classifyCompetitorUrl(after.url, p, strictSku, p.kind === "item" && p.sweepSkus === true);
  if (post === "login" || post === "risk" || post === "permission_denied" || post === "not_found") return { errorCode: post };
  if (post !== "ok") return { errorCode: "page_unavailable" };
  if (!result) return { errorCode: "parse_failed" };
  if (p.kind === "desc" && Array.isArray(result.counts) && result.counts.length === 2
      && result.counts.every(n => Number.isInteger(n) && n >= 0 && n <= 1000)) {
    journal({ kind: "competitor", event: "desc_scan", slots: result.counts[0], usable: result.counts[1] });
  }
  if (result.challenge === "login" || result.challenge === "risk" || result.challenge === "permission_denied") return { errorCode: result.challenge };
  if (result.error) {
    const allowed = ["login", "risk", "permission_denied", "not_found", "parse_failed", "timeout", "page_unavailable"];
    return { errorCode: allowed.includes(result.error) ? result.error : "parse_failed" };
  }
  if (!result.ready) return { errorCode: "parse_failed" };
  if (guard && !(await guard())) return { errorCode: "page_unavailable", stopped: true };
  let finalHost = "";
  try { finalHost = new URL(after.url).hostname.toLowerCase(); } catch (_) {}
  return { page: result.page, finalHost };
}

async function closeOwnedCompetitorTab(tabId, ownedKey, opts = {}) {
  // 结构化关闭结果：只有 ok=true 才代表已正常 remove 自有页；
  // ok=false 都是“不能证明合法完成”，旧版调用方必须丢弃暂存页面且绝不再强关。
  const done = (patch = {}) => {
    const result = {
      ok: false, removed: false, released: false,
      takenOver: false, unreliable: true, reason: "unreliable",
      ...patch,
    };
    if (opts && typeof opts === "object") {
      opts.takenOver = !result.ok;
      opts.unreliable = !result.ok;
      opts.removed = !!result.removed;
      opts.reason = result.reason;
    }
    return result;
  };
  const revoked = () => ownedRevokedKeys.has(ownedKey)
    || (typeof tabId === "number" && (ownedRevokedTabs.has(tabId) || ownedRevokedTabs.has(followReplacedTab(tabId))));
  const currentOwnedId = () => {
    if (!Object.hasOwn(owned, ownedKey)) return null;
    const id = owned[ownedKey];
    return typeof id === "number" ? followReplacedTab(id) : null;
  };
  const proofFor = (id) => typeof id === "number" && Object.hasOwn(owned, ownedKey)
    && ownedProofLive(ownedKey, id)
    && followReplacedTab(owned[ownedKey]) === followReplacedTab(id);
  const abandon = async () => {
    if (Object.hasOwn(owned, ownedKey)) await ownedDrop(ownedKey);
  };
  await ownedReady;
  if (revoked()) {
    await abandon();
    return done({ takenOver: true, reason: "revoked" });
  }
  let id = currentOwnedId();
  if (id === null || !proofFor(id)) {
    const wasRevoked = revoked();
    await abandon();
    return done({ takenOver: wasRevoked, reason: wasRevoked ? "revoked" : "missing_proof" });
  }

  // 跟随 onReplaced：旧 ID 查询失败时，先看同步标记和 owned 是否已指向新 ID；
  // 只有确认仍是同一自有证明才继续查询新页，否则宁可本次 partial，也不 remove 或交回页面。
  let tab = null;
  for (let hops = 0; hops < 4; hops++) {
    const attemptId = id;
    let got = null;
    let lookupFailed = false;
    try { got = await chrome.tabs.get(attemptId); } catch (_) { lookupFailed = true; }
    const wasRevoked = revoked();
    const ownedNow = currentOwnedId();
    if (wasRevoked) {
      await abandon();
      return done({ takenOver: true, reason: "revoked" });
    }
    if (ownedNow === null) {
      await abandon();
      return done({ reason: "missing_proof" });
    }
    if (ownedNow !== attemptId) {
      if (!proofFor(ownedNow)) {
        await abandon();
        return done({ reason: "proof_lost" });
      }
      id = ownedNow;
      continue;
    }
    if (!proofFor(attemptId)) {
      await abandon();
      return done({ reason: "proof_lost" });
    }
    if (lookupFailed || !got) {
      await abandon();
      return done({ reason: lookupFailed ? "lookup_failed" : "missing_tab" });
    }
    if (got.active === true) {
      await markOwnedTabRevoked(attemptId, "taken_over");
      return done({ takenOver: true, reason: "taken_over" });
    }
    tab = got;
    id = attemptId;
    break;
  }
  if (!tab) {
    await abandon();
    return done({ reason: "replace_loop" });
  }
  // 最后一次同步核对与 chrome.tabs.remove 之间没有任何 await。
  if (revoked()) {
    await abandon();
    return done({ takenOver: true, reason: "revoked" });
  }
  if (!proofFor(id) || currentOwnedId() !== id) {
    await abandon();
    return done({ reason: "proof_lost" });
  }
  if (tab.active === true) {
    await markOwnedTabRevoked(id, "taken_over");
    return done({ takenOver: true, reason: "taken_over" });
  }
  let removed = false;
  try {
    await chrome.tabs.remove(id);
    removed = true;
  } catch (_) {
    if (revoked()) return done({ takenOver: true, reason: "revoked" });
    if (!proofFor(id)) {
      await abandon();
      return done({ reason: "proof_lost" });
    }
    // 已验证自有且非激活，remove 失败不重试、不强关；保留证明给后续空闲清理兜底。
    return done({ reason: "remove_failed" });
  }
  if (removed) {
    await ownedDrop(ownedKey);
    return done({ ok: true, removed: true, released: true, takenOver: false, unreliable: false, reason: "removed" });
  }
  return done({ reason: "remove_failed" });
}

function competitorSessionGuard(rec) {
  return async () => {
    if (!rec || rec.state !== "active" || rec.tabId === null || !rec.ownedKey) return false;
    await ownedReady;
    return competitorSessionReadLive(rec);
  };
}

// 读取完成后的最终授权：同步 owned+本次 tab 证明，再异步读一次真实 tab 状态，
// await 后再做同步证明复核；任何一步发现接管都返回 false，由调用方丢弃整页结果。
async function competitorSessionReadAuthorized(rec) {
  if (!competitorSessionReadLive(rec)) return false;
  const id = followReplacedTab(rec.tabId);
  let tab;
  try { tab = await chrome.tabs.get(id); } catch (_) { tab = null; }
  if (!tab || tab.active === true) {
    await markOwnedTabRevoked(id, "taken_over");
    return false;
  }
  return competitorSessionReadLive(rec);
}

async function competitorPageResultStillAuthorized(job) {
  const p = job && job.competitorPage;
  if (!p || (p.kind !== "item" && p.kind !== "shop")) return true;
  const meta = competitorJobMeta.get(job);
  if (meta && meta.takenOver) return false;
  if (!competitorPageSessionId(p.sessionId)) return true; // 旧版成功关闭自有页后仍应回页
  await competitorSessionsReady;
  const rec = competitorSessions[p.sessionId];
  if (!rec || rec.itemId !== p.itemId) return false;
  return competitorSessionReadAuthorized(rec);
}

async function competitorSessionResolveUid(uidHint) {
  if (typeof uidHint === "string") return uidHint;
  try {
    const me = await loginNow();
    return me && typeof me.uid === "string" ? me.uid : "";
  } catch (_) { return ""; }
}

async function finishCompetitorSession(rec, state, endReason, shouldClose) {
  if (!rec || rec.state !== "active" || competitorSessions[rec.sessionId] !== rec) return false;
  let removed = false;
  if (shouldClose) {
    const ownedKey = rec.ownedKey;
    if (!ownedKey) {
      rec.state = state || "closed";
      rec.endReason = endReason || "";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      await competitorSessionsSave();
      return false;
    }
    const out = await competitorReleaseOwnedTab(ownedKey, {
      rec, state: state || "closed", endReason: endReason || "", reason: "close",
    });
    removed = !!out.removed;
    if (out.takenOver || out.already || out.missingProof || out.skipped || out.removeFailed) return false;
    if (competitorSessions[rec.sessionId] === rec && rec.state === "active") {
      rec.state = state || "closed";
      rec.endReason = endReason || "";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      await competitorSessionsSave();
    }
    return removed;
  }
  if (competitorSessions[rec.sessionId] === rec && rec.state === "active") {
    rec.state = state || "closed";
    rec.endReason = endReason || "";
    rec.tabId = null;
    rec.ownedKey = "";
    rec.lastAt = Date.now();
    rec.leaseUntil = 0;
    await competitorSessionsSave();
  }
  return false;
}

async function stopCompetitorSessionForJob(job, endReason) {
  const p = job && job.competitorPage;
  if (!p || !competitorPageSessionId(p.sessionId)) return null;
  await competitorSessionsReady;
  const rec = competitorSessions[p.sessionId];
  if (!rec || rec.state !== "active" || rec.itemId !== p.itemId) return null;
  return finishCompetitorSession(rec, "closed", endReason, true);
}

async function runCompetitorClose(job) {
  const p = job && job.competitorPage;
  if (!p || p.kind !== "close" || !competitorPageId(p.itemId) || !competitorPageSessionId(p.sessionId)) {
    return { errorCode: "invalid_request", error: "invalid_request" };
  }
  competitorNote(job, { event: "page_close", removed: false });
  await competitorSessionsReady;
  const sessionId = p.sessionId;
  let rec = competitorSessions[sessionId];
  if (rec && rec.itemId !== p.itemId) return { errorCode: "invalid_request", error: "invalid_request" };
  if (!rec) {
    rec = { sessionId, itemId: p.itemId, uid: "", tabId: null, ownedKey: "", state: "closed", endReason: "",
      createdAt: Date.now(), lastAt: Date.now(), leaseUntil: 0 };
    competitorSessions[sessionId] = rec;
    await competitorSessionsSave();
    return { closed: true, removed: false };
  }
  if (rec.state !== "active") return { closed: true, removed: false };
  const removed = await finishCompetitorSession(rec, "closed", "", true);
  competitorNote(job, { event: "page_close", removed: !!removed });
  return { closed: true, removed };
}

async function runCompetitorPageSession(job, uidHint) {
  const p = job.competitorPage;
  if (!p || !competitorPageAllowed(job)) {
    return { errorCode: "invalid_request", error: "invalid_request" };
  }
  const sessionId = p && p.sessionId;
  if (!competitorPageSessionId(sessionId)) return { errorCode: "invalid_request", error: "invalid_request" };
  let targetUrl;
  try { targetUrl = buildCompetitorPageUrl(p); } catch (_) { return { errorCode: "invalid_request", error: "invalid_request" }; }
  await competitorSessionsReady;
  const uid = await competitorSessionResolveUid(uidHint);
  let rec = competitorSessions[sessionId] || null;
  let tabId = null;
  let ownedKey = "";
  let previousUrl = "";
  if (rec) {
    if (rec.itemId !== p.itemId) return { errorCode: "invalid_request", error: "invalid_request" };
    if (rec.state !== "active") {
      const reason = COMPETITOR_STOP_CODES.has(rec.endReason) ? rec.endReason : "page_unavailable";
      return { errorCode: reason, error: reason };
    }
    if (rec.uid && uid && rec.uid !== uid) return { errorCode: "identity_unverified", error: "identity_unverified" };
    if (!rec.uid && uid) rec.uid = uid;
    if (rec.leaseUntil && Date.now() > rec.leaseUntil) {
      const removed = await finishCompetitorSession(rec, "closed", "page_unavailable", true);
      competitorNote(job, { event: "page_close", removed: !!removed });
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    await ownedReady;
    if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    ownedKey = rec.ownedKey;
    tabId = rec.tabId;
    if (!ownedKey || typeof tabId !== "number" || !competitorSessionLive(rec, tabId, ownedKey)) {
      rec.state = "lost";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      await competitorSessionsSave();
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    tabId = followReplacedTab(tabId);
    competitorNote(job, { event: "page_reuse", reused: true });
    let current;
    try { current = await chrome.tabs.get(tabId); } catch (_) { current = null; }
    if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (!competitorSessionLive(rec, tabId, ownedKey)) {
      if (rec.state === "active" && competitorSessions[sessionId] === rec) {
        rec.state = "lost";
        rec.endReason = "page_unavailable";
        rec.tabId = null;
        rec.ownedKey = "";
        rec.lastAt = Date.now();
        rec.leaseUntil = 0;
        await competitorSessionsSave();
      }
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (!current) {
      rec.state = "lost";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      await competitorSessionsSave();
      await ownedDrop(ownedKey);
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (current.active === true) {
      await markOwnedTabRevoked(tabId, "taken_over");
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    previousUrl = typeof current.url === "string" ? current.url : "";
    rec.lastAt = Date.now();
    rec.leaseUntil = Date.now() + COMPETITOR_SESSION_LEASE_MS;
    await competitorSessionsSave();
    if (competitorSessions[sessionId] !== rec || rec.state !== "active"
        || !competitorSessionLive(rec, tabId, ownedKey)) {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    let fresh;
    try { fresh = await chrome.tabs.get(followReplacedTab(rec.tabId)); } catch (_) { fresh = null; }
    if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (!competitorSessionLive(rec, tabId, ownedKey)) {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (!fresh) {
      rec.state = "lost";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
      await competitorSessionsSave();
      await ownedDrop(ownedKey);
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (fresh.active === true) {
      await markOwnedTabRevoked(fresh.id, "taken_over");
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    tabId = followReplacedTab(rec.tabId);
    if (!competitorSessionLive(rec, tabId, ownedKey)) {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    try { await chrome.tabs.update(tabId, { url: targetUrl }); }
    catch (_) { return { errorCode: "page_unavailable", error: "page_unavailable" }; }
  } else {
    rec = {
      sessionId, itemId: p.itemId, uid: uid || "", tabId: null,
      ownedKey: competitorSessionOwnedKey(sessionId), state: "active", endReason: "",
      createdAt: Date.now(), lastAt: Date.now(), leaseUntil: Date.now() + COMPETITOR_SESSION_LEASE_MS,
    };
    competitorSessions[sessionId] = rec;
    competitorNote(job, { event: "page_create", created: false });
    const windowId = await competitorNormalWindowId();
    if (windowId === null) {
      rec.state = "closed"; rec.endReason = "page_unavailable"; rec.tabId = null; rec.ownedKey = "";
      rec.lastAt = Date.now(); rec.leaseUntil = 0;
      await competitorSessionsSave();
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    let createdTab;
    competitorCreateDepth += 1;
    try { createdTab = await chrome.tabs.create({ url: targetUrl, active: false, windowId }); }
    catch (_) {
      rec.state = "closed"; rec.endReason = "page_unavailable"; rec.tabId = null; rec.ownedKey = "";
      rec.lastAt = Date.now(); rec.leaseUntil = 0;
      await competitorSessionsSave();
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    } finally {
      competitorCreateDepth -= 1;
    }
    if (!createdTab || typeof createdTab.id !== "number") {
      rec.state = "closed"; rec.endReason = "page_unavailable"; rec.tabId = null; rec.ownedKey = "";
      rec.lastAt = Date.now(); rec.leaseUntil = 0;
      await competitorSessionsSave();
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    tabId = createdTab.id;
    ownedKey = rec.ownedKey;
    rec.tabId = tabId;
    rec.ownedKey = ownedKey;
    pendingOwnedTabs.add(tabId);
    const activatedDuringCreate = competitorActivatedDuringCreate.has(tabId);
    competitorActivatedDuringCreate.delete(tabId);
    if (competitorCreateDepth === 0) competitorActivatedDuringCreate.clear();
    if (createdTab.active === true || activatedDuringCreate) {
      await markOwnedTabRevoked(tabId, "taken_over");
      pendingOwnedTabs.delete(tabId);
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    const added = await ownedAdd(ownedKey, tabId);
    pendingOwnedTabs.delete(tabId);
    if (!added || competitorSessions[sessionId] !== rec || rec.state !== "active"
        || !competitorSessionLive(rec, tabId, ownedKey)) {
      if (competitorSessions[sessionId] === rec && rec.state === "active") {
        rec.state = "lost";
        rec.endReason = "page_unavailable";
        rec.tabId = null;
        rec.ownedKey = "";
        rec.lastAt = Date.now();
        rec.leaseUntil = 0;
        await competitorSessionsSave();
      }
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    await competitorSessionsSave();
    if (competitorSessions[sessionId] !== rec || rec.state !== "active"
        || !competitorSessionLive(rec, tabId, ownedKey)) {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    competitorNote(job, { event: "page_create", created: true });
  }
  const guard = competitorSessionGuard(rec);
  const loaded = await waitCompetitorTab(tabId, p, { strictSku: true, previousUrl, targetUrl, guard });
  if (loaded.tabId !== undefined) tabId = loaded.tabId;
  if (loaded.errorCode) {
    if (loaded.takenOver || loaded.stopped) {
      const oldKey = rec.ownedKey || ownedKey;
      if (rec.state === "active") {
        rec.state = loaded.takenOver ? "taken_over" : "lost";
        rec.endReason = "page_unavailable";
        rec.tabId = null;
        rec.ownedKey = "";
        rec.lastAt = Date.now();
        rec.leaseUntil = 0;
        await competitorSessionsSave();
      }
      if (oldKey) await ownedDrop(oldKey);
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (COMPETITOR_STOP_CODES.has(loaded.errorCode)) {
      const removed = await finishCompetitorSession(rec, "closed", loaded.errorCode, true);
      competitorNote(job, { removed: !!removed });
    } else {
      if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      rec.lastAt = Date.now();
      rec.leaseUntil = Date.now() + COMPETITOR_SESSION_LEASE_MS;
      await competitorSessionsSave();
    }
    return { errorCode: loaded.errorCode, error: loaded.errorCode };
  }
  tabId = followReplacedTab(tabId);
  const shopId = p.kind === "shop" ? competitorShopId(p) : "";
  const args = p.kind === "item"
    ? [p.itemId, p.skuId || "", p.host || "detail.tmall.com", COMPETITOR_PAGE_WAIT_MS, p.sweepSkus === true]
    : p.kind === "desc" ? [p.itemId, 8000] : [p.itemId, shopId, COMPETITOR_PAGE_WAIT_MS];
  const extract = p.kind === "item" ? pageExtractItem : p.kind === "desc" ? pageExtractDescription : pageExtractShop;
  const extracted = await extractCompetitorPage(tabId, p, extract, args,
    { strictSku: true, guard });
  if (extracted.errorCode) {
    if (extracted.takenOver || extracted.stopped) {
      const oldKey = rec.ownedKey || ownedKey;
      if (rec.state === "active") {
        rec.state = extracted.takenOver ? "taken_over" : "lost";
        rec.endReason = "page_unavailable";
        rec.tabId = null;
        rec.ownedKey = "";
        rec.lastAt = Date.now();
        rec.leaseUntil = 0;
        await competitorSessionsSave();
      }
      if (oldKey) await ownedDrop(oldKey);
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    if (COMPETITOR_STOP_CODES.has(extracted.errorCode)) {
      const removed = await finishCompetitorSession(rec, "closed", extracted.errorCode, true);
      competitorNote(job, { removed: !!removed });
    } else {
      if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      rec.lastAt = Date.now();
      rec.leaseUntil = Date.now() + COMPETITOR_SESSION_LEASE_MS;
      await competitorSessionsSave();
    }
    return { errorCode: extracted.errorCode, error: extracted.errorCode };
  }
  let page;
  if (p.kind === "item") {
    page = sanitizeItemPage(extracted.page, p.itemId, p.host || "detail.tmall.com");
  } else if (p.kind === "desc") {
    if (extracted.finalHost === "market.m.taobao.com" && extracted.page?.item_id === p.itemId
        && Array.isArray(extracted.page.images) && extracted.page.images.length && extracted.page.images.length <= 80) {
      page = { kind: "desc", item_id: p.itemId, images: extracted.page.images };
    }
  } else {
    const landing = resolveShopIdentity(p, extracted.finalHost, extracted.page);
    if (!landing) {
      if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      rec.lastAt = Date.now();
      rec.leaseUntil = Date.now() + COMPETITOR_SESSION_LEASE_MS;
      await competitorSessionsSave();
      return { errorCode: "parse_failed", error: "parse_failed" };
    }
    page = sanitizeShopPage(extracted.page, p.itemId, landing.shop_id,
      { host: landing.host, trustedHost: shopTrustedHost(p) === landing.host });
  }
  if (!page) {
    if (competitorSessions[sessionId] !== rec || rec.state !== "active") {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    rec.lastAt = Date.now();
    rec.leaseUntil = Date.now() + COMPETITOR_SESSION_LEASE_MS;
    await competitorSessionsSave();
    return { errorCode: "parse_failed", error: "parse_failed" };
  }
  let authorized = await competitorSessionReadAuthorized(rec);
  if (authorized) {
    rec.lastAt = Date.now();
    rec.leaseUntil = Date.now() + COMPETITOR_SESSION_LEASE_MS;
    await competitorSessionsSave();
    // 会话持久化 await 之后、交回页数据前再核一次：同步接管标记 + 真实 tab 状态。
    if (!competitorSessionReadLive(rec)) authorized = false;
    else authorized = await competitorSessionReadAuthorized(rec);
  }
  if (!authorized) {
    const oldKey = rec.ownedKey || ownedKey;
    if (competitorSessions[sessionId] === rec && rec.state === "active") {
      rec.state = "taken_over";
      rec.endReason = "page_unavailable";
      rec.tabId = null;
      rec.ownedKey = "";
    }
    if (competitorSessions[sessionId] === rec) {
      rec.lastAt = Date.now();
      rec.leaseUntil = 0;
    }
    await competitorSessionsSave();
    if (oldKey) await ownedDrop(oldKey);
    competitorNote(job, { takenOver: true });
    return { errorCode: "page_unavailable", error: "page_unavailable" };
  }
  return { page };
}

async function runCompetitorPageHtml(job) {
  const p = job && job.competitorPage;
  if (!p || p.kind !== "html"
      || !competitorPageAllowed({ launch: "https://item.taobao.com/robots.txt", competitorPage: p })) {
    return { errorCode: "invalid_request", error: "invalid_request" };
  }
  let targetUrl;
  try { targetUrl = buildCompetitorPageUrl(p); } catch (_) { return { errorCode: "invalid_request", error: "invalid_request" }; }
  competitorNote(job, { event: "html_direct" });
  return fetchPage(targetUrl);
}

async function runCompetitorMiId(job) {
  const p = job && job.competitorPage;
  if (!p || p.kind !== "mi_id" || !Object.keys(p).every((k) => k === "kind")) {
    return { errorCode: "invalid_request", error: "invalid_request" };
  }
  const probeScript = () => {
    const out = [];
    const seen = new Set();
    const add = (v) => {
      if (typeof v === "string" && /^0000[0-9A-Za-z_-]{36,96}$/.test(v) && !seen.has(v)) {
        seen.add(v);
        out.push(v);
      }
    };
    try {
      for (const a of document.querySelectorAll('a[href*="mi_id="]')) {
        try { add(new URL(a.href).searchParams.get("mi_id")); } catch (_) {}
        if (out.length >= 16) break;
      }
    } catch (_) {}
    if (out.length < 4) {
      try {
        const html = (document.documentElement && document.documentElement.innerHTML) || "";
        const re = /mi_id(?:=|%3D|\\u003d)(0000[0-9A-Za-z_-]{36,96})/g;
        let m;
        while ((m = re.exec(html)) !== null && out.length < 16) add(m[1]);
      } catch (_) {}
    }
    return out;
  };
  const readFromTab = async (tabId) => {
    try {
      const res = await chrome.scripting.executeScript({
        target: { tabId },
        world: "ISOLATED",
        func: probeScript,
      });
      const list = res && res[0] && Array.isArray(res[0].result) ? res[0].result : [];
      if (list.length > 0) {
        return list[Math.floor(Math.random() * list.length)];
      }
    } catch (_) {}
    return null;
  };
  try {
    const existing = await chrome.tabs.query({ url: ["https://www.taobao.com/*"] });
    for (const t of existing || []) {
      if (t && typeof t.id === "number") {
        const found = await readFromTab(t.id);
        if (found) return { miId: found, source: "taobao_home_tab" };
      }
    }
  } catch (_) {}
  const windowId = await competitorNormalWindowId();
  if (windowId === null) return { errorCode: "page_unavailable", error: "page_unavailable" };
  let tempTab = null;
  try {
    tempTab = await chrome.tabs.create({ url: "https://www.taobao.com/", active: false, windowId });
    if (!tempTab || typeof tempTab.id !== "number") {
      return { errorCode: "page_unavailable", error: "page_unavailable" };
    }
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline) {
      const found = await readFromTab(tempTab.id);
      if (found) return { miId: found, source: "taobao_home_temp" };
      await sleep(500);
    }
    return { errorCode: "not_found", error: "not_found" };
  } catch (_) {
    return { errorCode: "page_unavailable", error: "page_unavailable" };
  } finally {
    if (tempTab && typeof tempTab.id === "number") {
      try { await chrome.tabs.remove(tempTab.id); } catch (_) {}
    }
  }
}

async function runCompetitorPage(job, uidHint) {
  const p = job && job.competitorPage;
  if (p && p.kind === "close") return runCompetitorClose(job);
  if (p && p.kind === "mi_id") return runCompetitorMiId(job);
  if (p && p.kind === "html") return runCompetitorPageHtml(job);
  if (p && Object.hasOwn(p, "sessionId")) {
    try { return await runCompetitorPageSession(job, uidHint); }
    catch (_) { return { errorCode: "internal_error", error: "internal_error" }; }
  }
  const ownedKey = COMPETITOR_PAGE_OWNED_PREFIX + String(job.id == null ? "" : job.id).slice(0, 80);
  let tabId = null;
  let created = false;
  let result;
  try {
    result = await (async () => {
      let targetUrl;
      try { targetUrl = buildCompetitorPageUrl(p); } catch (_) { return { errorCode: "invalid_request", error: "invalid_request" }; }
      competitorNote(job, { event: "page_create", created: false });
      const windowId = await competitorNormalWindowId();
      if (windowId === null) return { errorCode: "page_unavailable", error: "page_unavailable" };
      let createdTab;
      competitorCreateDepth += 1;
      try { createdTab = await chrome.tabs.create({ url: targetUrl, active: false, windowId }); }
      catch (_) { return { errorCode: "page_unavailable", error: "page_unavailable" }; }
      finally { competitorCreateDepth -= 1; }
      if (!createdTab || typeof createdTab.id !== "number") return { errorCode: "page_unavailable", error: "page_unavailable" };
      tabId = createdTab.id;
      created = true;
      pendingOwnedTabs.add(tabId);
      const activatedDuringCreate = competitorActivatedDuringCreate.has(tabId);
      competitorActivatedDuringCreate.delete(tabId);
      if (competitorCreateDepth === 0) competitorActivatedDuringCreate.clear();
      if (createdTab.active === true || activatedDuringCreate) {
        await markOwnedTabRevoked(tabId, "taken_over");
        pendingOwnedTabs.delete(tabId);
        competitorNote(job, { takenOver: true });
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      const added = await ownedAdd(ownedKey, tabId);
      pendingOwnedTabs.delete(tabId);
      if (!added || !ownedProofLive(ownedKey, tabId)) {
        competitorNote(job, { takenOver: true });
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      competitorNote(job, { event: "page_create", created: true });
      const guard = async () => {
        await ownedReady;
        if (!Object.hasOwn(owned, ownedKey)) return false;
        const ownedId = owned[ownedKey];
        if (typeof ownedId !== "number") return false;
        const current = followReplacedTab(ownedId);
        if (!ownedProofLive(ownedKey, current)) return false;
        return tabId !== null && followReplacedTab(tabId) === current;
      };
      const loaded = await waitCompetitorTab(tabId, p, { guard });
      if (loaded.tabId !== undefined) tabId = loaded.tabId;
      if (loaded.errorCode) {
        if (loaded.takenOver || loaded.stopped) {
          if (loaded.takenOver) await markOwnedTabRevoked(tabId, "taken_over");
          competitorNote(job, { takenOver: true });
          return { errorCode: "page_unavailable", error: "page_unavailable" };
        }
        return { errorCode: loaded.errorCode, error: loaded.errorCode };
      }
      tabId = followReplacedTab(tabId);
      const shopId = p.kind === "shop" ? competitorShopId(p) : "";
      const args = p.kind === "item"
        ? [p.itemId, p.skuId || "", p.host || "detail.tmall.com", COMPETITOR_PAGE_WAIT_MS, p.sweepSkus === true]
        : [p.itemId, shopId, COMPETITOR_PAGE_WAIT_MS];
      const extracted = await extractCompetitorPage(tabId, p, p.kind === "item" ? pageExtractItem : pageExtractShop, args, { guard });
      if (extracted.errorCode) {
        if (extracted.takenOver || extracted.stopped) {
          if (extracted.takenOver) await markOwnedTabRevoked(tabId, "taken_over");
          competitorNote(job, { takenOver: true });
          return { errorCode: "page_unavailable", error: "page_unavailable" };
        }
        return { errorCode: extracted.errorCode, error: extracted.errorCode };
      }
      let page;
      if (p.kind === "item") {
        page = sanitizeItemPage(extracted.page, p.itemId, p.host || "detail.tmall.com");
      } else {
        const landing = resolveShopIdentity(p, extracted.finalHost, extracted.page);
        if (!landing) return { errorCode: "parse_failed", error: "parse_failed" };
        page = sanitizeShopPage(extracted.page, p.itemId, landing.shop_id,
          { host: landing.host, trustedHost: shopTrustedHost(p) === landing.host });
      }
      if (!page) return { errorCode: "parse_failed", error: "parse_failed" };
      if (!(await guard())) {
        competitorNote(job, { takenOver: true });
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      let finalTab;
      try { finalTab = await chrome.tabs.get(followReplacedTab(owned[ownedKey])); } catch (_) { finalTab = null; }
      if (!finalTab || finalTab.active === true || !(await guard())) {
        if (finalTab && finalTab.active === true) {
          await markOwnedTabRevoked(followReplacedTab(owned[ownedKey] || tabId), "taken_over");
        }
        competitorNote(job, { takenOver: true });
        return { errorCode: "page_unavailable", error: "page_unavailable" };
      }
      return { page };
    })();
  } catch (_) {
    result = { errorCode: "internal_error", error: "internal_error" };
  } finally {
    if (created && tabId !== null) {
      let close;
      try { close = await closeOwnedCompetitorTab(tabId, ownedKey); }
      catch (_) { close = { ok: false, removed: false, takenOver: false, unreliable: true, reason: "close_error" }; }
      competitorNote(job, { removed: !!close.removed });
      if (!close.ok) {
        competitorNote(job, { takenOver: true });
        if ((result && result.page) || close.takenOver) {
          result = { errorCode: "page_unavailable", error: "page_unavailable" };
        }
      }
    }
  }
  return result;
}
function browserInfo() {
  const m = /(Chrome|Edg)\/([\d.]+)/.exec(navigator.userAgent) || [];
  return `${m[1] === "Edg" ? "Edge" : "Chrome"} ${m[2] || ""}`.trim();
}

// 这一刻浏览器里登录的淘宝系账号（编号 + 昵称）；没登录返回 {uid: ""}
async function loginNow() {
  const me = whoIs("taobao", await scopeCookies("taobao"));
  return { uid: me.uid, nick: me.nick };
}

// 竞品采集及其既有首段/身份预检只保留安全任务标签和固定码，不把原始地址、
// query/fragment、异常文本或账号编号/昵称写进 journal/console。响应保持不变。
const COMPETITOR_LAUNCH = "https://item.taobao.com/robots.txt";
const COMPETITOR_DETAIL_URL = /^https:\/\/(?:item\.taobao\.com|detail\.tmall\.com)\/item\.htm\?id=\d+(?:&mi_id=[0-9A-Za-z_-]{16,128})?$/;
const COMPETITOR_IDENTITY_COOKIES = new Set(["unb", "tracknick"]);
const COMPETITOR_FIXED_CODES = new Set(["login", "risk", "permission_denied", "identity_unverified", "not_found", "parse_failed",
  "timeout", "page_unavailable", "invalid_request", "internal_error"]);

function isCompetitorPageJob(job) {
  return !!job && typeof job === "object" && Object.hasOwn(job, "competitorPage");
}
function isCompetitorDetailIntent(job) {
  if (!job || typeof job !== "object" || Object.hasOwn(job, "competitorPage")) return false;
  if (job.launch !== COMPETITOR_LAUNCH || job.cookie) return false;
  if (job.method && job.method !== "GET") return false;
  if (typeof job.url !== "string") return false;
  if (!/^https:\/\/(?:item\.taobao\.com|detail\.tmall\.com)\/item\.htm(?:[?#]|$)/i.test(job.url)) return false;
  try {
    const u = new URL(job.url);
    return u.protocol === "https:" && (u.hostname === "item.taobao.com" || u.hostname === "detail.tmall.com") && u.pathname === "/item.htm";
  } catch (_) { return true; }
}
function isCompetitorDetailJob(job) {
  return isCompetitorDetailIntent(job) && COMPETITOR_DETAIL_URL.test(job.url);
}
function isCompetitorIdentityProbe(job) {
  if (!job || typeof job !== "object" || Object.hasOwn(job, "competitorPage")) return false;
  return job.launch === COMPETITOR_LAUNCH && COMPETITOR_IDENTITY_COOKIES.has(job.cookie);
}
function isCompetitorScopedJob(job) {
  return isCompetitorPageJob(job) || isCompetitorDetailIntent(job) || isCompetitorIdentityProbe(job);
}
// 兼容旧静态契约：function competitorSafeErrorCode(job, out)
function competitorSafeErrorCode(job, out, who) {
  if (!out || typeof out !== "object") return null;
  if (typeof out.errorCode === "string" && COMPETITOR_FIXED_CODES.has(out.errorCode)) return out.errorCode;
  if (out.landed || out.redirectedAway) {
    if (typeof out.landed === "string" && out.landed) {
      if (isLoginPage(out.landed)) return "login";
      try {
        const u = new URL(out.landed);
        if (/(captcha|punish|verify|challenge|security|safecenter|_____tmd_____)/i.test(u.hostname + "/" + u.pathname)
            || u.hostname === "error.taobao.com") return "risk";
        if (/(denied|forbidden)/i.test(u.hostname + "/" + u.pathname)) return "permission_denied";
      } catch (_) {}
    }
    return "page_unavailable";
  }
  if (typeof out.status === "number") {
    if (out.status === 401) return "login";
    if (out.status === 403) return "permission_denied";
    if (out.status === 429) return "risk";
  }
  if (isCompetitorIdentityProbe(job) && who && !who.uid) return "login";
  if (out.error) return isCompetitorDetailIntent(job) ? "page_unavailable" : "internal_error";
  return null;
}

function jobName(job) {
  if (Object.hasOwn(job, "competitorPage") && job.competitorPage && job.competitorPage.kind === "close") return "关闭竞品页";
  if (Object.hasOwn(job, "competitorPage") && job.competitorPage && job.competitorPage.kind === "mi_id") return "刷新入口凭证";
  if (Object.hasOwn(job, "competitorPage")) return job.competitorPage && job.competitorPage.kind === "shop" ? "竞品店铺页" : "竞品商品页";
  if (job.cookie) {
    if (job.launch === COMPETITOR_LAUNCH) {
      return ["_m_h5_tk", "_m_h5_tk_enc", "tracknick", "unb"].includes(job.cookie) ? "读 " + job.cookie : "读 cookie";
    }
    return "读 " + job.cookie;
  }
  if (isCompetitorDetailIntent(job)) return "竞品商品页";
  if (job.launch === COMPETITOR_LAUNCH) {
    try {
      const u = new URL(job.url);
      if (u.host === "h5api.m.taobao.com" && u.pathname.startsWith("/h5/")) {
        return (job.method || "GET") + " " + u.host + u.pathname;
      }
      return "竞品页面任务";
    }
    catch (_) { return "竞品页面任务"; }
  }
  try { return (job.method || "GET") + " " + new URL(job.url).host + new URL(job.url).pathname; } catch (_) { return String(job.url).slice(0, 80); }
}

// Login assistance only navigates to fixed official destinations. Chrome owns
// credentials and submission. No field values, page text or URLs leave the tab.
function visibleChallenge() {
  const visible = (e) => {
    if (!e) return false;
    try {
      let cur = e;
      while (cur) {
        if (cur.visible === false) return false;
        try {
          if (typeof cur.getAttribute === "function") {
            if (cur.getAttribute("hidden") != null) return false;
            const st = String(cur.getAttribute("style") || "").toLowerCase();
            if (/display\s*:\s*none|visibility\s*:\s*hidden/.test(st)) return false;
          }
        } catch (_) {}
        try {
          const cs = typeof getComputedStyle === "function" ? getComputedStyle(cur) : null;
          if (cs && (cs.visibility === "hidden" || cs.display === "none")) return false;
        } catch (_) {}
        cur = cur.parentElement || cur.parentNode || null;
      }
    } catch (_) { return false; }
    try { return typeof e.getClientRects === "function" && e.getClientRects().length > 0; } catch (_) { return false; }
  };
  const selector = '[id*="captcha" i],[class*="captcha" i],[id*="qrcode" i],[class*="qr-code" i],.nc-container,.nc_scale,.baxia-dialog,[id*="baxia" i],[class*="baxia" i],[id*="challenge" i],[class*="challenge" i],[id*="slider" i],iframe[src*="punish"],iframe[src*="captcha"],form[action*="punish" i],form[action*="captcha" i],form[action*="verify" i],form[action*="challenge" i],form[action*="security" i],form[id*="captcha" i],form[class*="captcha" i],form[name*="captcha" i],form[name*="verify" i],form[id*="verify" i],form[class*="verify" i],input[name*="captcha" i],input[id*="captcha" i],[data-captcha],[data-challenge]';
  if (Array.from(document.querySelectorAll(selector)).some(visible)) return true;
  try {
    const words = /验证码|安全验证|请完成验证|请输入验证码|短信验证码|图形验证码|滑块验证|人机验证/;
    for (const form of Array.from(document.querySelectorAll("form"))) {
      if (!visible(form)) continue;
      const controls = Array.from(form.querySelectorAll("input,button,textarea,select,[role='button']")).filter(visible);
      if (!controls.some((el) => ["input", "textarea"].includes(String(el.tagName || "").toLowerCase()))) continue;
      if (!controls.some((el) => {
        const tag = String(el.tagName || "").toLowerCase();
        if (tag === "button") return true;
        if (tag === "input") {
          const type = String(el.getAttribute && el.getAttribute("type") || "").toLowerCase();
          return type === "submit" || type === "button";
        }
        return String(el.getAttribute && el.getAttribute("role") || "").toLowerCase() === "button";
      })) continue;
      for (const el of Array.from(form.querySelectorAll("label,legend,span,div,p,h1,h2,h3,h4,h5,h6"))) {
        if (!visible(el)) continue;
        const t = String(el.textContent || "").replace(/\s+/g, " ").trim();
        if (t && t.length <= 80 && words.test(t)) return true;
      }
      for (const el of controls) {
        const t = String(el.getAttribute && (el.getAttribute("placeholder") || el.getAttribute("aria-label") || el.getAttribute("title")) || "").replace(/\s+/g, " ").trim();
        if (t && t.length <= 80 && words.test(t)) return true;
      }
    }
  } catch (_) {}
  return false;
}

let lastLoginAttempt = 0;
async function assistLogin(job) {
  const destinations = { alimama: "https://one.alimama.com/", sycm: "https://sycm.taobao.com/",
    qianniu: "https://qn.taobao.com/", taobao: "https://www.taobao.com/" };
  if (typeof job.loginAssist !== "string" || !Object.hasOwn(destinations, job.loginAssist)
      || job.to !== await myInstance() || Object.keys(job).some(k => !["id","loginAssist","to"].includes(k))) return "unsupported";
  if (Date.now() - lastLoginAttempt < 120000) return "cooldown";
  lastLoginAttempt = Date.now();
  const destination = destinations[job.loginAssist];
  const login = "https://login.taobao.com/member/login.jhtml?redirectURL=" + encodeURIComponent(destination);
  const tab = await chrome.tabs.create({url: login, active: true});
  // Never register this tab for idle cleanup. The user may need it for a challenge.
  for (let n = 0; n < 24; n++) {
    await sleep(500);
    const page = await chrome.tabs.get(tab.id);
    if (page.status !== "complete" || !page.url) continue;
    const url = new URL(page.url);
    if (url.protocol !== "https:" || /captcha|punish|verify|challenge|security|safecenter|_____tmd_____/i.test(url.hostname + url.pathname)) return "challenge";
    if (!/(^|\.)(taobao\.com|alimama\.com|tmall\.com|passport\.alibaba\.com)$/.test(url.hostname)) return "manual";
    const frames = await chrome.scripting.executeScript({target:{tabId:tab.id, allFrames:true},func:visibleChallenge});
    if (frames.some(frame => frame.result === true)) return "challenge";
    if (url.origin === new URL(destination).origin && !/login|passport/i.test(url.pathname)) return "landed";
  }
  return "manual";
}

async function handle(job) {
  if (Object.hasOwn(job, "loginAssist")) {
    const loginState = await assistLogin(job).catch(() => "manual");
    return { id: job.id, loginState, browser: browserInfo() };
  }
  if (job.journal) {   // tb log export：本地日志 + 存了哪些账号（只有名字、昵称、编号）+ 现在登录的是谁
    const accounts = await accountList();
    return { id: job.id, journal: await readJournal(), accounts: accounts.scopes, current: accounts.current, browser: browserInfo(),
             instance: await myInstance(), version: VERSION };
  }
  if (job.account) {   // 账号切换：只回账号名和昵称，不回 cookie
    try { return { id: job.id, account: await handleAccount(job.account) }; }
    catch (e) {
      journal({ kind: "account", from: "命令行", op: job.account.op, name: job.account.name || "", error: String(e.message || e) });
      return { id: job.id, error: String(e.message || e) };
    }
  }
  const what = jobName(job);
  const pageJob = Object.hasOwn(job, "competitorPage");
  const scopedJob = pageJob || isCompetitorScopedJob(job);
  if (!allowed(job)) {
    const scopedInvalid = scopedJob
      || (job.launch === COMPETITOR_LAUNCH && (Object.hasOwn(job, "cookie")
          || /^https:\/\/(?:item\.taobao\.com|detail\.tmall\.com)(?:\/|$)/i.test(String(job.url || ""))));
    journal(scopedInvalid
      ? { kind: "job", id: String(job.id).slice(0, 8), app: state.app, job: what, error: "invalid_request" }
      : { kind: "job", app: state.app, job: what, error: "不在放行清单" });
    return pageJob ? { id: job.id, errorCode: "invalid_request", error: "invalid_request" }
      : { id: job.id, error: "插件拒绝：只允许已登记平台的只读接口。" };
  }
  if (pageJob && job.competitorPage && job.competitorPage.kind === "close") {
    // 结束会话只释放本地自有页面：不读账号、不联网、不注入页面，也不需要 expectUid。
    const closeStart = Date.now();
    let closed;
    try { closed = await runInPage(job); }
    catch (_) { closed = { errorCode: "internal_error", error: "internal_error" }; }
    const closeMs = Date.now() - closeStart;
    const closeEntry = { kind: "job", id: String(job.id).slice(0, 8), app: state.app, job: what, ms: closeMs };
    const closeCode = competitorSafeErrorCode(job, closed);
    if (closeCode) closeEntry.error = closeCode;
    const closeMeta = competitorJobMeta.get(job) || {};
    if (closeMeta.event) { closeEntry.event = closeMeta.event; closeEntry.op = closeMeta.event; }
    if (closeMeta.removed !== undefined) closeEntry.removed = !!closeMeta.removed;
    else if (closed && Object.hasOwn(closed, "removed")) closeEntry.removed = !!closed.removed;
    if (closeEntry.removed !== undefined) closeEntry.result = closeEntry.removed ? "removed" : "not_removed";
    journal(closeEntry);
    return { id: job.id, browser: browserInfo(), ...closed, ms: closeMs };
  }
  const t0 = Date.now();
  // 请求前后各看一次登录的是谁：命令行据此认定这条命令只用一个账号，中途换了就作废
  const who = await loginNow();
  let out;
  let stopRemoved = null;
  if (pageJob) {
    if (!who.uid) out = { errorCode: "login", error: "login" };
    else if (Object.hasOwn(job, "expectUid") && who.uid !== job.expectUid) out = { errorCode: "identity_unverified", error: "identity_unverified" };
    else {
      try { out = await runInPage(job, who.uid); }
      catch (_) { out = { errorCode: "internal_error", error: "internal_error" }; }
    }
    if (!who.uid) stopRemoved = await stopCompetitorSessionForJob(job, "login");
  } else {
    try { out = await runInPage(job); }
    catch (e) { out = { error: "插件执行失败：" + String(e) }; }
  }
  const after = await loginNow();
  if (pageJob && after.uid !== who.uid) {
    out = { errorCode: after.uid ? "identity_unverified" : "login", error: after.uid ? "identity_unverified" : "login" };
    stopRemoved = await stopCompetitorSessionForJob(job, out.errorCode);
  }
  // 身份快照 await 之后、交回本地桥之前再核一次读取授权；接管后整页结果必须丢弃。
  if (pageJob && out && out.page && job.competitorPage
      && ["item", "shop", "desc"].includes(job.competitorPage.kind)) {
    let stillAuthorized = false;
    try { stillAuthorized = await competitorPageResultStillAuthorized(job); } catch (_) { stillAuthorized = false; }
    if (!stillAuthorized) {
      competitorNote(job, { takenOver: true });
      out = { errorCode: "page_unavailable", error: "page_unavailable" };
    }
  }
  if (stopRemoved !== null) competitorNote(job, { removed: !!stopRemoved });
  const ms = Date.now() - t0;
  if (scopedJob) {
    const entry = { kind: "job", id: String(job.id).slice(0, 8), app: state.app, job: what, ms };
    const code = competitorSafeErrorCode(job, out, who);
    if (code) entry.error = code;
    const meta = competitorJobMeta.get(job) || {};
    if (meta.event) { entry.event = meta.event; entry.op = meta.event; }
    if (meta.created !== undefined) entry.created = !!meta.created;
    if (meta.reused !== undefined) entry.reused = !!meta.reused;
    if (meta.removed !== undefined) {
      entry.removed = !!meta.removed;
      entry.result = entry.removed ? "removed" : "not_removed";
    }
    journal(entry);
  } else {
    journal({ kind: "job", id: String(job.id).slice(0, 8), app: state.app, job: what, who, ...(after.uid !== who.uid ? { whoAfter: after } : {}),
              tab: pageJob ? undefined : out.tab, status: pageJob ? undefined : out.status,
              bytes: pageJob ? undefined : (out.text ? out.text.length : undefined),
              landed: pageJob ? undefined : out.landed, redirectedAway: pageJob ? undefined : out.redirectedAway,
              attempts: pageJob ? undefined : out.attempts, ms, error: pageJob ? (out.errorCode || out.error) : out.error });
  }
  return { id: job.id, browser: browserInfo(), ...out, who, ...(after.uid !== who.uid ? { whoAfter: after } : {}), ms };
}

async function loop() {
  if (running) return;
  running = true;
  log("开始探测本机服务");
  let misses = 0;
  try {
    while (true) {
      if (!base) base = await findBridge();
      if (!base) {
        state.connected = false;
        // 没有命令行在等：每 2 秒探一次本机端口（只访问 127.0.0.1，没有任何外网流量）。
        // 这样命令行一启动就能被立刻发现，不用等 30 秒闹钟。空闲超过 10 分钟就退回闹钟，省资源。
        idleSince = idleSince || Date.now();
        if (Date.now() - idleSince > 10 * 60 * 1000) { idleSince = 0; break; }
        await sleep(2000);
        continue;
      }
      idleSince = 0;
      const t0 = Date.now();
      let r;
      try { r = await fetch(`${base}/next?wait=20&v=${VERSION}&i=${await myInstance()}`, { headers: HEADERS }); }
      catch (_) { base = null; state.connected = false; break; }
      state.connected = true;
      if (r.status === 204) {
        // 正常情况下服务端会挂起约 20 秒才回 204；如果回得太快（对面不对劲），退避，绝不空转
        if (Date.now() - t0 < 1000) { misses += 1; await sleep(Math.min(5000, 500 * misses)); if (misses > 20) { base = null; break; } }
        else misses = 0;
        continue;
      }
      if (!r.ok) { base = null; break; }
      misses = 0;
      const job = await r.json();
      log("收到任务", job.account ? "账号 " + job.account.op : job.journal ? "导出日志" : jobName(job));
      state.lastJob = Date.now(); state.jobs += 1;
      const out = { ...(await handle(job)), instance: await myInstance() };
      try { await fetch(`${base}/result`, { method: "POST", headers: { ...HEADERS, "Content-Type": "text/plain" }, body: JSON.stringify(out) }); }
      catch (e) { state.lastError = String(e); base = null; break; }
    }
  } finally { running = false; if (!base) state.connected = false; }
}

// 规范化 CfT / --headless=new 的 Sec-CH-UA Client Hints，避免暴露 HeadlessChrome 导致天猫商品页软降级。
async function syncClientHintRule() {
  try {
    if (!chrome.declarativeNetRequest?.updateSessionRules) return;
    const ua = String(navigator.userAgent || "");
    const m = /Chrome\/(\d{2,3})\./.exec(ua);
    const major = m ? m[1] : "159";
    const brands = `"Google Chrome";v="${major}", "Chromium";v="${major}", "Not_A Brand";v="24"`;
    await chrome.declarativeNetRequest.updateSessionRules({
      removeRuleIds: [8901],
      addRules: [{
        id: 8901,
        priority: 1,
        condition: {
          requestDomains: ["taobao.com", "tmall.com", "tmall.hk"],
          resourceTypes: ["main_frame", "sub_frame", "xmlhttprequest", "other"],
        },
        action: {
          type: "modifyHeaders",
          requestHeaders: [
            { header: "sec-ch-ua", operation: "set", value: brands },
          ],
        },
      }],
    });
  } catch (_) {}
}
syncClientHintRule();

// 唤醒：每 30 秒一次的闹钟、平台页面每几秒发来的「心跳」、以及用户打开平台页面时
log("插件后台已启动，id =", chrome.runtime.id);
chrome.alarms.create("taobao-cli-poll", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "taobao-cli-poll") { loop(); cleanupExpiredCompetitorSessions("expired"); }
});
chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg && msg.type === "tick") loop();
  if (msg && msg.type === "status") reply({ ...state, base });
  if (msg && msg.type === "account") {   // 弹窗里的账号操作
    // 有命令正连着插件取数时不许换号：换了，那条命令后面的请求就会取到另一个账号的数据
    if (["use", "fresh", "remove"].includes(msg.op) && state.connected) {
      const why = "有命令正在通过插件读取数据，请等待其完成后再切换账号，否则读取的数据可能来自其他账号。";
      journal({ kind: "account", from: "弹窗", op: msg.op, name: msg.name || "", error: "取数中，拒绝换号" });
      reply({ error: why });
      return true;
    }
    const run = msg.op === "remove" ? accountRemove(msg.scope, msg.name) : handleAccount(msg);
    run.then((r) => reply({ ok: r }), (e) => {
      journal({ kind: "account", from: "弹窗", op: msg.op, name: msg.name || "", error: String(e.message || e) });
      reply({ error: String(e.message || e) });
    });
    return true;
  }
});
chrome.runtime.onStartup.addListener(loop);
chrome.runtime.onInstalled.addListener(loop);
chrome.tabs.onUpdated.addListener((_id, info, tab) => {
  if (info.status === "complete" && tab.url && Object.keys(SITES).some((u) => tab.url.startsWith(new URL(u).origin + "/"))) loop();
});
