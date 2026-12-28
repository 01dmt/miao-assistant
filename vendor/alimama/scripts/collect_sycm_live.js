// Run with Ego Lite's `ego-browser nodejs`; SHOP and OUT are supplied by the launcher.
const origin = 'https://sycm.taobao.com';
const endpoint = '/cc/item/live/view/top.json';
const common = ['payAmt','payItmCnt','payByrCnt','payRate','itmUv','itmPv','itemCartCnt','itemCartByrCnt','itemCltByrCnt','visitCartRate','visitCltRate'];
const desired = ['itmUv','payByrCnt','itmPv','payAmt','payItmCnt'];
const codes = [...common,'taoSeUv','taoRecUv','payPct'];
const stop = /请登录|重新登录|滑块验证|请完成验证|操作过于频繁|访问受限|安全验证/;
const task = await taskSpace('生意参谋商品实时排行取数');
const page = task.page('p1');
let handedOff = false, phase = "打开实时榜";
try {
  const day = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date());
  await page.goto(`${origin}/cc/item_rank?dateRange=${day}%7C${day}&dateType=today`);
  const initial = await page.snapshot();
  if (stop.test(initial) || new URL(await page.url()).origin !== origin) {
    await task.handOff(); handedOff = true;
    throw Error('请在 Ego Lite 完成登录或验证；本轮未入库');
  }
  await page.waitForFunction(() => !!document.querySelector('table.ant-table-fixed tr[data-row-key]'), undefined, {timeout:12000});
  const context = await page.snapshot({ scope:'full_page' });
  if (!context.includes(`text "${SHOP}"`) || !context.includes('全部商品')) throw Error('未确认目标店铺和全部商品页签');
  phase = "应用指标";
  await page.cdp('Network.enable');
  await page.events();
  await page.click('.sycm-cc-item-rank-picker > .low-common-index-picker-control',{label:'选择实时商品指标'});
  await page.waitForFunction(retained => {
    const controls = [...document.querySelectorAll('label.ant-checkbox-group-item input[type=checkbox]')];
    return retained.every(c=>controls.some(e=>e.value===c && e.getBoundingClientRect().width>0));
  }, common, {timeout:5000});
  const selected = await page.evaluate(({wanted, retained}) => {
    const visible = e => e.getBoundingClientRect().width > 0;
    const controls = [...document.querySelectorAll('label.ant-checkbox-group-item input[type=checkbox]')].filter(visible);
    const options = Object.fromEntries(controls.filter(e => retained.includes(e.value))
      .map(e => [e.value,e.closest('label').innerText.trim()]));
    if (retained.some(c => !options[c])) throw Error('经营指标选择器结构改变');
    const save = [...document.querySelectorAll('label.oui-checkbox')].find(x => visible(x) && x.innerText.includes('保存为默认配置'))?.querySelector('input');
    if (!save) throw Error('未找到默认配置开关');
    if (save.checked) save.click();
    for (const e of controls.filter(e => e.checked && !wanted.includes(e.value))) e.click();
    for (const e of controls.filter(e => !e.checked && wanted.includes(e.value))) e.click();
    const b = [...document.querySelectorAll('button.ant-btn-primary')].filter(e => visible(e) && e.innerText.trim()==='确认');
    if (b.length !== 1 || save.checked || controls.some(e => e.checked !== wanted.includes(e.value))) throw Error('不能安全应用本次指标');
    b[0].click();
    return options;
  }, {wanted:desired, retained:common});
  async function readPage(pageNumber) {
    const seen = new Map();
    const done = new Set();
    let payload, requestSize;
    for (let n=0; n<40 && !payload; n++) {
      await page.waitForTimeout(300);
      for (const e of await page.events()) {
        if (e.method === 'Network.loadingFinished') done.add(e.params.requestId);
        if (e.method !== 'Network.responseReceived') continue;
        const u = new URL(e.params.response.url);
        if (u.origin !== origin || u.pathname !== endpoint || u.searchParams.get('page') !== String(pageNumber)) continue;
        const requested = u.searchParams.get('indexCode')?.split(',');
        if (requested?.length !== desired.length || !desired.every(k => requested.includes(k))) continue;
        if (u.searchParams.get('dateType') !== 'today' || u.searchParams.get('dateRange') !== `${day}|${day}` ||
            u.searchParams.get('follow') !== 'false' || ['keyword','cateId','cateLevel'].some(k => u.searchParams.get(k))) throw Error('实时榜筛选条件不匹配');
        seen.set(e.params.requestId, Number(u.searchParams.get('pageSize')));
      }
      const id = [...seen.keys()].find(k => done.has(k));
      if (!id) continue;
      const res = await page.cdp('Network.getResponseBody',{requestId:id});
      if (stop.test(res.body.slice(0,700))) {await task.handOff(); handedOff=true; throw Error('请处理 Ego Lite 中的登录或验证');}
      payload = JSON.parse(res.body);
      requestSize = seen.get(id);
    }
    return {payload, requestSize};
  }
  async function verifyDisplay(entries, pageNumber) {
    const expectedIds = entries.map(r=>String(r.item.itemId));
    await page.waitForFunction(({wanted, ids}) => {
      const rows = [...document.querySelectorAll('table.ant-table-fixed tbody tr[data-row-key]')];
      return rows.length === ids.length && rows.every((r,i)=>r.dataset.rowKey===ids[i]) &&
        wanted.every(c=>rows[0].querySelector(`.alife-dt-card-common-table-${c}`));
    }, {wanted:desired, ids:expectedIds}, {timeout:8000});
    const display = await page.evaluate(() => {
      const visible=e=>e.getBoundingClientRect().width>0;
      return {display_time:[...document.querySelectorAll('.oui-date-picker-current-date')].find(visible)?.innerText,
        observed_at:new Date().toISOString(),rows:[...document.querySelectorAll('table.ant-table-fixed tbody tr[data-row-key]')]
          .map(r=>({id:r.dataset.rowKey}))};
    });
    if (!display.display_time?.trim() || display.rows.length !== entries.length || display.rows.some((r,i)=>r.id!==expectedIds[i])) {
      throw Error('实时榜响应和页面商品不一致，或缺少页面时间');
    }
    if (pageNumber>1 && await page.evaluate(() => document.querySelector('.ant-pagination-item-active')?.getAttribute('title')) !== String(pageNumber)) {
      throw Error('页面未切换到指定页');
    }
    return display;
  }
  const rows = [], pageDisplays = [], ids = new Set();
  let count, size, result, previousSourceTime;
  for (let n=1; n===1 || rows.length<count; n++) {
    phase = `读取实时响应（第 ${n} 页）`;
    if (n>1) {
      await page.events();
      await page.click('.ant-pagination li[title="下一页"] a',{label:'读取下一页商品'});
    }
    const {payload, requestSize} = await readPage(n);
    const source = payload?.data;
    const total = source?.data?.recordCount;
    const entries = source?.data?.data;
    if (payload?.code !== 0 || !Number.isInteger(total) || total<1 || total>500 ||
        !Number.isInteger(requestSize) || requestSize<1 || !Array.isArray(entries) ||
        entries.length !== Math.min(requestSize,total-rows.length) || !source?.updateTime?.startsWith(day+' ')) {
      throw Error('未取得可核对的实时榜分页');
    }
    if (n===1) { count=total; size=requestSize; result=source; }
    else {
      const elapsed=(Date.parse(source.updateTime.replace(' ','T')+'+08:00')-
        Date.parse(result.updateTime.replace(' ','T')+'+08:00'))/1000;
      if (count!==total || size!==requestSize || !Number.isFinite(elapsed) || elapsed<0 || elapsed>60 || source.updateTime<previousSourceTime) {
        throw Error('分页总数变化或统计时间超出 60 秒');
      }
    }
    previousSourceTime=source.updateTime;
    for (const r of entries) {
      const id=String(r?.item?.itemId);
      if (!/^\d+$/.test(id) || ids.has(id)) throw Error('榜单商品标识缺失或重复');
      ids.add(id);
    }
    phase = `核对页面经营列与商品（第 ${n} 页）`;
    pageDisplays.push({...await verifyDisplay(entries,n), source_time:source.updateTime});
    rows.push(...entries);
  }
  const {display_time, observed_at} = pageDisplays.at(-1);
  const display = {display_time, observed_at, rows:pageDisplays.flatMap(p=>p.rows)};
  if (pageDisplays.length>1) display.pages=pageDisplays;
  const clean = {updateTime:result.updateTime,fetchedAt:display.observed_at,options:selected,display,
    data:{recordCount:count,data:rows.map(({item,sellerId,...row})=>({
      item:{itemId:item.itemId,title:item.title},sellerId:{value:sellerId.value},
      ...Object.fromEntries(codes.filter(c=>c in row).map(c=>[c,{value:row[c]?.value??null,cycleCrc:row[c]?.cycleCrc??null}]))
    }))}};
  const fs=await import('node:fs/promises');
  await fs.writeFile(OUT,JSON.stringify(clean),{mode:0o600,flag:'wx'});
  console.log(`生意参谋：${result.updateTime}，${rows.length}/${count} 商品（${pageDisplays.length} 页），核对 ${common.length} 个可选经营指标`);
} catch (error) {
  // Check normal browser login/verification state before closing if a wait failed.
  if (!handedOff) {
    const s = await page.snapshot().catch(()=> '');
    if (stop.test(s)) {await task.handOff(); handedOff=true;}
  }
  console.error(handedOff ? '请在 Ego Lite 中完成登录或验证后重试。' : `商品实时榜未满足完整性校验（${phase}），本轮不覆盖已有快照。`);
  process.exitCode=2;
} finally {
  if (!handedOff) await task.finish({keep:[]});
}
