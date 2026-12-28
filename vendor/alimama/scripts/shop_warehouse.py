#!/usr/bin/env python3
"""Import checked, locally staged merchant exports into the shop SQLite database."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3

if __package__:
    from .shop_data import DEFAULT_DB, init_schema, number_or_none, platform_id
else:
    from shop_data import DEFAULT_DB, init_schema, number_or_none, platform_id

CN = timezone(timedelta(hours=8))
SYCM_METRICS = set('''rfdFinshDur buyAmtRatio pv consultRate hasPurchaseUbyCntRate payOldByrCnt shopCustomer cubeAmt payAmtRfdRate noPurchaseBuyCnt payItmCnt stayTime consultingUv interestPortalUv slrRespRate cltItmCnt rePurchasePayAmount hasPurchaseNewUv zzExpendAmt uv cartCnt payByrCnt payRate wwGoodCstEvaRate hasPurchasedUbyCnt payAmt tkExpendAmt livePayAmt ordRfdRate payPct subPayOrdAmt feedCharge cartItemCnt gotInTime48hRate releaseItmCnt payShopRfdAmt allContentSupplyScale disputeDutyRatio productCoverage cartByrCnt postTimeLenHour sucRefundRate payOrdCnt gotInTime24hRate admCostFamtQzt reVisitAmtRatio wwReplyManualAvgTimeLen cstTransRate cstUserCnt adStrategyAmt noBuyPayGmv p4pExpendAmt olderPayAmt postVideoCheckCnt subPayOrdSubCnt netPaymentAmount rfdSucAmt hasBuyPayGmv avgSignTimeHh followStayTime seGuideUv uvAvgValue itmUv itmPv seGuidePayByrCnt juPayAmt itemCartByrCnt itemCartCnt mtdPayItmCnt visitCltRate crtByrCnt newPayByrCnt crtAmt crtItmQty mtdPayAmt rfdSucGoodsAmt itemCltByrCnt visitCartRate seGuidePayRate itmStayTime stayTimeAvg ytdPayAmt sucRefundAmt itmBounceRate subPayOrdItmQty crtRate visitedItemCnt paidItemCnt payAmtRatio miniDetailUv'''.split())
SYCM_METRICS.update('itemCaseCrtCnt itemCaseEndSucAmt itemCaseEndSucCnt itemCaseEndSucRate itemOrdPayCnt1d itemPayAmt1d itemSlrResCnt servPayAmt1d servPayItmCnt1d servPayUsrCnt1d shopPayAmt1d shopPayItmCnt1d shopPayUsrCnt1d silentPayAmt1d silentPayItmCnt1d silentPayUsrCnt1d uvRatio orderByrCnt orderAmt'.split())
AD_METRICS = set('''itemColCartCost alipayInshopAmt cartRate newAlipayInshopUv alipayInshopNum naturalPayAmt shopColDirNum newAlipayInshopUvRate roi inshopPotentialUv orgNaturalPv cartCost itemColInshopNum cvr ctr charge adPv alipayDirNum click inshopUv alipayInshopUv colCartNum colCartCost alipayInshopCost cartInshopNum inshopPotentialUvRate ecpc wwIndustryLzNum wwMsgLzNum gmvInshopNum wwLzNum wwCardLzNum lzNum leadsNum contentSceneCharge searchCharge totalCharge onebpSiteCharge siteSceneCharge activitySceneCharge agencySceneCharge crowdSceneCharge shopSceneCharge displayCharge itemSceneCharge cartDirNum cartIndirNum alipayDirAmt alipayIndirAmt alipayIndirNum'''.split())
LABELS = (
    ('qn.item_catalog','千牛 / 我的商品','店铺 × 采集时点 × 商品','按标签页计数核对；全部、出售中、仓库中等不能相加'),
    ('qn.sku_catalog','千牛 / SKU管理','店铺 × 采集时点 × SKU','仅该页面全部可见分页；页面未给商品ID，用唯一商品标题匹配'),
    ('sycm.daily_shop','生意参谋 / 首页数据概览','店铺 × 日期','店铺大盘优先于对商品榜加总'),
    ('sycm.daily_items','生意参谋 / 历史商品排行','店铺 × 日期 × 商品','仅有排行记录的商品，不等于商品主档'),
    ('sycm.daily_categories','生意参谋 / 品类排行','店铺 × 日期 × 品类','父子类目并存，禁止跨层级加总'),
    ('sycm.daily_refund_items','生意参谋 / 退款商品汇总','店铺 × 请求日 × 商品','仅退款汇总，不含售后单、订单号、个人信息'),
    ('sycm.daily_sales_items','生意参谋 / 商品销售汇总','店铺 × 请求日 × 商品','仅销售汇总，不含买家或订单详情'),
    ('sycm.live_shop','生意参谋 / 实时概况','店铺 × 统计时点','当日累计，不与日结或其他时点相加'),
    ('sycm.live_item_overview','生意参谋 / 单品实时总览','店铺 × 采集时点 × 商品','单条链接当日累计实时总览（直调 API，含较昨日同时段对比），不与日结或跨快照相加'),
    ('sycm.live_item_flow','生意参谋 / 单品实时流量来源','店铺 × 采集时点 × 商品 × 流量来源','无线端当日累计三级流量来源树（含手淘搜索-商品及其他、手淘搜索-短视频等），不与日结或跨快照相加'),
    ('alimama.campaigns','万相台 / 计划报表','账户 × 日期 × 计划','15 天归因；按请求日标记，不是实时状态'),
    ('alimama.daily_items','万相台 / 商品推广报表','账户 × 日期 × 推广对象','15 天归因；promotionId 只有商品子类型才当商品 ID'),
    ('alimama.daily_charge','万相台 / 花费汇总','账户 × 日期','平台账户花费总额；分项可能不是互斥口径'),
    ('alimama.daily_scenes','万相台 / 营销场景日详情','账户 × 日期 × 场景','15 天归因；只含全站、关键词、人群；无行不填 0'),
    ('alimama.live_campaigns','万相台 / 实时报表 / 计划维度','账户 × 采集时点 × 计划','账户当天计划明细；平台未回显日期，按单日请求范围；计划状态另表'),
    ('alimama.live_hours','万相台 / 实时报表','账户 × 采集时点 × 小时','账户分时数据，最后一小时可能未结束，不能当作单计划实时'),
    ('alimama.live_total','万相台 / 实时报表合计','账户 × 采集时点','账户当日累计，不能和分时行或其他快照相加'),
    ('alimama.promo_units','万相台 / 推广商品单元','账户 × 采集时点 × 单元 × 商品','用于关联计划和商品；数量是 CLI 拉平行数，非平台独立总数'),
    ('alimama.campaign_status','万相台 / 推广计划列表','账户 × 采集时点 × 场景 × 计划','状态筛选 start/pause/end，仅 3 个玩法；状态不代表当前有实际消耗'),
)
WAREHOUSE = """
CREATE TABLE IF NOT EXISTS warehouse_batch (
 shop TEXT NOT NULL, dataset TEXT NOT NULL REFERENCES dataset_catalog(dataset),
 report_date TEXT NOT NULL, observed_at TEXT NOT NULL, scope TEXT NOT NULL,
 row_count INTEGER NOT NULL CHECK(row_count>=0), source_count INTEGER,
 status TEXT NOT NULL CHECK(status IN ('matched_count','returned','empty','partial','missing','error')),
 note TEXT NOT NULL, PRIMARY KEY(shop,dataset,report_date,scope)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS warehouse_row (
 shop TEXT NOT NULL,dataset TEXT NOT NULL,report_date TEXT NOT NULL,scope TEXT NOT NULL,
 entity_id TEXT NOT NULL,title TEXT, attrs TEXT NOT NULL CHECK(json_valid(attrs)),
 PRIMARY KEY(shop,dataset,report_date,scope,entity_id),
 FOREIGN KEY(shop,dataset,report_date,scope) REFERENCES warehouse_batch(shop,dataset,report_date,scope) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS warehouse_metric (
 shop TEXT NOT NULL,dataset TEXT NOT NULL,report_date TEXT NOT NULL,scope TEXT NOT NULL,
 entity_id TEXT NOT NULL,metric TEXT NOT NULL,value NUMERIC NOT NULL,cycle_raw NUMERIC,sync_raw NUMERIC,year_sync_raw NUMERIC,
 PRIMARY KEY(shop,dataset,report_date,scope,entity_id,metric),
 FOREIGN KEY(shop,dataset,report_date,scope,entity_id) REFERENCES warehouse_row(shop,dataset,report_date,scope,entity_id) ON DELETE CASCADE
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS watched_items (
 shop TEXT NOT NULL, item_id TEXT NOT NULL, alias TEXT NOT NULL DEFAULT '',
 title TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
 added_at TEXT NOT NULL,
 PRIMARY KEY(shop, item_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS warehouse_entity_history ON warehouse_row(shop,dataset,entity_id,report_date);
CREATE VIEW IF NOT EXISTS warehouse_entities AS
SELECT r.*, b.observed_at, b.status AS coverage_status FROM warehouse_row r JOIN warehouse_batch b USING(shop,dataset,report_date,scope);
CREATE VIEW IF NOT EXISTS warehouse_values AS
SELECT m.*, r.title,b.observed_at FROM warehouse_metric m JOIN warehouse_row r USING(shop,dataset,report_date,scope,entity_id)
JOIN warehouse_batch b USING(shop,dataset,report_date,scope);
CREATE VIEW IF NOT EXISTS warehouse_coverage AS
SELECT c.dataset,c.source,c.grain,c.boundary,MIN(CASE WHEN b.row_count>0 THEN b.report_date END) first_date,
 MAX(CASE WHEN b.row_count>0 THEN b.report_date END) last_date, COALESCE(SUM(b.row_count),0) row_count,
 COUNT(CASE WHEN b.status='matched_count' THEN 1 END) counted_batches,
 COUNT(CASE WHEN b.status='returned' THEN 1 END) reported_batches,
 COUNT(CASE WHEN b.status='empty' THEN 1 END) empty_batches,
 COUNT(CASE WHEN b.status IN ('partial','missing','error') THEN 1 END) gap_batches
FROM dataset_catalog c LEFT JOIN warehouse_batch b USING(dataset)
WHERE c.dataset!='sycm.live_item_rank' GROUP BY c.dataset
UNION ALL
SELECT c.dataset,c.source,c.grain,c.boundary,MIN(b.report_date),MAX(b.report_date),COALESCE(SUM(b.row_count),0),
 COUNT(CASE WHEN b.row_count=b.declared_count THEN 1 END),0,0,COUNT(CASE WHEN b.row_count<b.declared_count THEN 1 END)
FROM dataset_catalog c LEFT JOIN live_item_batch b ON c.dataset='sycm.live_item_rank'
WHERE c.dataset='sycm.live_item_rank' GROUP BY c.dataset;
DROP VIEW IF EXISTS latest_item_live_coverage;
DROP VIEW IF EXISTS latest_qn_catalog;
CREATE VIEW latest_qn_catalog AS
SELECT e.shop,e.observed_at,e.entity_id AS item_id,e.title,json_extract(e.attrs,'$.state') AS state,
 json_extract(e.attrs,'$.price') AS price,json_extract(e.attrs,'$.stock') AS stock,
 json_extract(e.attrs,'$.sales_30d') AS sales_30d,e.attrs
FROM warehouse_entities e WHERE e.dataset='qn.item_catalog' AND e.scope=(SELECT MAX(b.scope) FROM warehouse_batch b WHERE b.shop=e.shop AND b.dataset=e.dataset AND instr(b.scope,'/')=0 AND b.status IN ('matched_count','empty'));
CREATE VIEW IF NOT EXISTS latest_item_live_coverage AS
SELECT c.*,s.snapshot_at,s.itmUv,s.payAmt,s.payItmCnt,(s.item_id IS NOT NULL) AS present_in_rank
FROM latest_qn_catalog c LEFT JOIN live_item_snapshot s ON s.shop_name=c.shop AND s.item_id=c.item_id AND
 s.snapshot_at=(SELECT MAX(snapshot_at) FROM live_item_batch WHERE shop_name=c.shop);
CREATE VIEW IF NOT EXISTS latest_ad_campaign_live AS
SELECT e.shop,e.report_date,e.observed_at,e.entity_id AS campaign_id,e.title,
 json_extract(e.attrs,'$.originalSceneName') AS scene,
 MAX(CASE WHEN v.metric='charge' THEN v.value END) AS spend,
 MAX(CASE WHEN v.metric='adPv' THEN v.value END) AS impressions,
 MAX(CASE WHEN v.metric='click' THEN v.value END) AS clicks,
 MAX(CASE WHEN v.metric='alipayInshopAmt' THEN v.value END) AS attributed_amount
FROM warehouse_entities e LEFT JOIN warehouse_metric v USING(shop,dataset,report_date,scope,entity_id)
WHERE e.dataset='alimama.live_campaigns' AND e.scope=(SELECT MAX(b.scope) FROM warehouse_batch b WHERE b.shop=e.shop AND b.dataset=e.dataset AND b.status='matched_count')
GROUP BY e.shop,e.report_date,e.observed_at,e.entity_id,e.title,e.attrs;
"""


def value(v):
    return v.get('value') if isinstance(v, dict) else v


def time_at(path):
    return datetime.fromtimestamp(path.stat().st_mtime, CN).isoformat(timespec='seconds')


def zoned(stamp):
    dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    return (dt.replace(tzinfo=CN) if dt.tzinfo is None else dt.astimezone(CN)).isoformat(timespec='seconds')


def source_day(raw):
    raw = value(raw)
    if type(raw) in (int, float):
        return datetime.fromtimestamp(raw/1000, CN).date().isoformat()
    return date.fromisoformat(raw).isoformat()


def from_keys(raw, *keys):
    return {k: value(raw[k]) for k in keys if k in raw and type(value(raw[k])) in (str,int,float,bool)}


def business_metrics(raw, allowed):
    out = []
    for code in sorted(raw.keys() & allowed):
        source = raw[code] if isinstance(raw[code],dict) else {}
        num = number_or_none(value(raw[code]))
        if num is not None:
            out.append((code, num, *(number_or_none(source.get(k)) for k in ('cycleCrc','syncCrc','yearSyncCrc'))))
    return out


def number_display(text, currency=False):
    match = re.fullmatch(r'\s*(?:[¥￥]\s*)?([\d,]+(?:\.\d+)?)\s*(?:件)?\s*', text or '')
    return (float if currency else int)(match[1].replace(',','')) if match and (currency or '.' not in match[1]) else None


def whole(n):
    if type(n) is not int or n<0:
        raise ValueError('无有效平台行数')
    return n


def row(key, title, attrs, raw=None, allowed=SYCM_METRICS):
    return str(key),title,attrs,business_metrics(raw or {}, allowed)


def save_batch(db, key, at, rows=(), count=None, status=None, note=''):
    rows = tuple(rows)
    if len({x[0] for x in rows}) != len(rows):
        raise ValueError('自然键重复，拒绝覆盖')
    if count is not None and len(rows)>count:
        raise ValueError('实际行数大于源声明')
    status = status or ('empty' if count==0 else 'matched_count' if count==len(rows) else 'partial' if count is not None else 'returned' if rows else 'missing')
    old = db.execute('SELECT status,observed_at FROM warehouse_batch WHERE shop=? AND dataset=? AND report_date=? AND scope=?', key).fetchone()
    if old and (at < old[1] or (old[0] in ('matched_count','empty','returned') and status in ('partial','missing','error'))):
        return
    with db:
        db.execute('DELETE FROM warehouse_batch WHERE shop=? AND dataset=? AND report_date=? AND scope=?',key)
        db.execute('INSERT INTO warehouse_batch VALUES(?,?,?,?,?,?,?,?,?)',(*key[:3],at,key[3],len(rows),count,status,note))
        db.executemany('INSERT INTO warehouse_row VALUES(?,?,?,?,?,?,?)',((*key,i,t,json.dumps(a,ensure_ascii=False,allow_nan=False)) for i,t,a,_ in rows))
        db.executemany('INSERT INTO warehouse_metric VALUES(?,?,?,?,?,?,?,?,?,?)',((*key,i,*m) for i,_,_,metrics in rows for m in metrics))


def get_sycm(payload):
    if payload.get('code') != 0:
        raise ValueError('生意参谋报表未成功')
    return payload['data']


def get_ad(payload):
    if payload.get('info',{}).get('ok') is not True:
        raise ValueError('万相台报表未成功')
    return payload['data']


def categories(rows, day, level=1):
    for r in rows:
        if source_day(r['statDate']) != day:
            raise ValueError('品类源日期不符')
        yield row(platform_id(value(r['cateId'])), value(r.get('cateName')),
                  {'level':level, **from_keys(r,'parentCateId','parentCateName','isLeaf')}, r)
        yield from categories(r.get('children') or [],day,level+1)


def main_import(db, stage, shop, start, end):
    init_schema(db)
    db.executescript(WAREHOUSE)
    with db:
        db.executemany('INSERT INTO dataset_catalog VALUES(?,?,?,?) ON CONFLICT(dataset) DO UPDATE SET source=excluded.source,grain=excluded.grain,boundary=excluded.boundary',LABELS)
    asof=datetime.now(CN).isoformat(timespec='seconds')
    days=[(start+timedelta(days=n)).isoformat() for n in range((end-start).days+1)]
    errors=[]
    def load(name):
        p=stage/(name+'.json')
        return time_at(p),json.loads(p.read_text(encoding='utf-8'))
    def pack(ds, day, scope, at, *args, **kwargs):
        save_batch(db,(shop,ds,day,scope),at,*args,**kwargs)
    def failure(ds,day,scope,err,at):
        status='missing' if isinstance(err,FileNotFoundError) else 'error'
        pack(ds,day,scope,at,status=status,note='未找到暂存响应' if status=='missing' else '源响应、日期或唯一键未通过检查')
        errors.append((ds,day,scope,type(err).__name__))
    def run(name,ds,day,scope,parse,note=''):
        at=asof
        try:
            at,d=load(name); rows,count=parse(d)
            pack(ds,day,scope,at,rows,count,note=note)
        except (FileNotFoundError,ValueError,KeyError,TypeError,AttributeError) as err:
            failure(ds,day,scope,err,at)
    def parse_shop(d,day):
        r=d['data'][day]
        if source_day(r['statDate'])!=day or 'payAmt' not in r or 'uv' not in r:
            raise ValueError('店铺大盘日期或字段不符')
        return [row('shop',None,{},r)],None
    def parse_items(d,day):
        d=get_sycm(d); rows=[]
        for r in d['data']:
            if source_day(r['statDate']) != day:
                raise ValueError('商品源日期不符')
            item=r['item']; key=platform_id(item['itemId'])
            if 'itemId' in r and platform_id(value(r['itemId'])) != key:
                raise ValueError('商品 ID 不符')
            rows.append(row(key,item['title'],from_keys(r,'cateId','cateLevel1Id','cateLevel2Id','itemStatus','hasSku')|{'reported_online':item.get('online')},r))
        return rows,whole(d['recordCount'])
    def ad_rows(d,kind):
        d=get_ad(d); rows=[]
        for r in d['list']:
            if kind=='plans':
                key=platform_id(r['campaignId']); title=r['campaignName']; a=from_keys(r,'sceneId','originalSceneId','originalSceneName','scene1Name','bizCode','originalBizCode')
            else:
                pid=platform_id(r['promotionId']); key=str(r.get('subPromotionTypeId','unknown'))+':'+pid; title=r.get('promotionName'); a=from_keys(r,'promotionId','subPromotionTypeId','subPromotionTypeName'); a['promotionId']=pid; a['item_id']=pid if r.get('subPromotionTypeName')=='商品' else None
            rows.append(row(key,title,a,r,AD_METRICS))
        return rows,whole(d['count'])
    def parse_sale(d, refund):
        if d.get('success') is not True or d.get('code')!=200:
            raise ValueError('交易汇总未成功')
        a=d['data']; out=[]
        for r in a['dataSource']:
            key=platform_id(r['itemId'] if refund or r.get('itemId') else r['id'])
            title=r.get('itemName' if refund else 'itemTitle') or None
            attrs=from_keys(r,'fstReasonId','fstReasonName') if refund else {'id_field':'itemId' if r.get('itemId') else 'id'}
            out.append(row(key,title,attrs,r))
        return out,whole(a['count'])
    for day in days:
        for prefix,ds in [('refund','sycm.daily_refund_items'),('sales','sycm.daily_sales_items')]:
            run(prefix+'-'+day,ds,day,'daily',lambda d:parse_sale(d,prefix=='refund'),'仅使用单日请求日期；没有订单或买家明细')
        run('shopdaily','sycm.daily_shop',day,'daily',lambda d:parse_shop(d,day),'与日期键和平台 statDate 对照')
        run('items-'+day,'sycm.daily_items',day,'rank',lambda d:parse_items(d,day),'平台排行的 recordCount 不是全店件数')
        run('categories-'+day,'sycm.daily_categories',day,'tree',lambda d:(list(categories(get_sycm(d),day)),None),'包含子类目；来源无总数')
        for prefix, ds in [('plans','alimama.campaigns'),('aditems','alimama.daily_items')]:
            run(prefix+'-'+day,ds,day,'15d',lambda d:ad_rows(d,prefix),'平台未回显日期，使用单日请求范围；15 天归因')
        run('charges-'+day,'alimama.daily_charge',day,'15d',lambda d:([row('account',None,{},get_ad(d),AD_METRICS)] if number_or_none(get_ad(d).get('totalCharge')) is not None else (),None),'平台未回显日期，使用单日请求范围')
    for scene in ('wholesite','keyword','crowd'):
        at=asof
        try:
            at,d=load('adscene30'); report=d['scenes'][scene]; source=[(date.fromisoformat(r['thedate']).isoformat(),r) for r in report['list']]
            by_day=dict(source)
            if len(by_day)!=len(source):
                raise ValueError('场景日期重复')
            for day in days:
                r=by_day.get(day)
                pack('alimama.daily_scenes',day,f'{scene}/15d',at,[row(scene,None,{},r,AD_METRICS)] if r is not None else [],note='场景报表无行不补零')
        except (FileNotFoundError,ValueError,KeyError,TypeError,AttributeError) as err:
            for day in days: failure('alimama.daily_scenes',day,f'{scene}/15d',err,at)
    for source,scene in [('promow','wholesite'),('promok','keyword'),('promoc','crowd')]:
        if not (stage/(source+'.json')).exists(): continue
        def parse_status(d):
            d=get_ad(d); out=[]
            for r in d['list']:
                a=from_keys(r,'displayStatus','onlineStatus','gmtCreate','gmtModified','sceneId','bizCode','dayBudget','totalBudget','launchPeriodDisplayTime')
                a['dayBudget']=number_or_none(value(r.get('dayBudget'))) if not isinstance(r.get('dayBudget'),str) else number_display(r['dayBudget'],True)
                out.append(row(platform_id(r['campaignId']),r['campaignName'],a))
            return out,whole(d['count'])
        at=time_at(stage/(source+'.json'))
        run(source,'alimama.campaign_status',at[:10],scene+'/'+at,parse_status,'筛选 start/pause/end；计划状态与实时消耗不同')
    for path in sorted(stage.glob('macro*.json')):
        at,d=load(path.stem); stamp=zoned(d['updateTime'])
        pack('sycm.live_shop',stamp[:10],stamp,at,[row('shop',None,{},d['data'])],note='按源数据更新时间的当天累计快照')
    for path in sorted(stage.glob('adlive[0-9]*.json')):
        at,d=load(path.stem); ad=get_ad(d); hours=[]
        if not ad['list']:
            continue
        source_dates={r['thedate'][:10] for r in ad['list']}
        if source_dates!={at[:10]}:
            raise ValueError('广告实时日期与采集日期不一致')
        for r in ad['list']:
            h=r['hourId']
            if type(h) is not int or not 0<=h<=23: raise ValueError('无效小时标识')
            hours.append(row(f'{h:02d}',None,from_keys(r,'thedate','hourId','startTime','endTime'),r,AD_METRICS))
        pack('alimama.live_hours',at[:10],at,at,hours,whole(ad['count']),note='账户小时数据，最后一小时可能尚未结束')
        totals=ad['totalData']
        if len(totals)==1:
            pack('alimama.live_total',at[:10],at,at,[row('account',None,{},totals[0],AD_METRICS)],note='实时报表自带账户总计')
    for path in sorted(stage.glob('adliveplan*.json')):
        at,d=load(path.stem); rows,count=ad_rows(d,'plans')
        pack('alimama.live_campaigns',at[:10],at,at,rows,count,note='report-realtime / campaign；单日请求范围；不等于当前已启用计划列表')
    for path in sorted(stage.glob('units*.json')):
        at,d=load(path.stem); units=[]
        for r in d['units']:
            item=platform_id(r['itemId']); campaign=platform_id(r['campaignId']); unit=platform_id(r['adgroupId']); scene=r['biz']
            units.append(row(f'{scene}:{unit}:{item}',r.get('title'),{'item_id':item,'campaign_id':campaign,'adgroup_id':unit,**from_keys(r,'campaignName','on','onlineStatus','biz')}))
        if len(units)!=whole(d['unitCount']): raise ValueError('推广单元行数校验失败')
        pack('alimama.promo_units',at[:10],at,at,units,note='CLI 扁平化记录，非平台独立总数')
    title_map=defaultdict(set)
    if (stage/'qncatalog.json').exists():
        at,d=load('qncatalog'); stamp=zoned(d['observed_at'])
        if d['shop_name']!=shop: raise ValueError('千牛店铺名称与目标不符')
        for label,tab in d['tabs'].items():
            out=[]
            for cells in tab['rows']:
                data=dict(zip(tab['head'][1:],cells)); title,ident=data['商品标题'].rsplit('\n',1)
                key=platform_id(re.fullmatch(r'ID[:：]\s*(\d+)',ident)[1]); created=data.get('创建时间','').splitlines(); quality=data.get('质量分','')
                attr={'state': created[1] if len(created)>1 else (label if label!='全部' else None),'created_at':created[0] if created else None,'price':number_display(data.get('价格'),True),'price_display':data.get('价格'),'stock':number_display(data.get('库存')),'sales_total':number_display(data.get('累计销量')),'sales_30d':number_display(data.get('30日销量')),'quality_display':quality}
                out.append(row(key,title,attr))
                if label=='全部':title_map[title].add(key)
            status=None if tab['next'] is False else 'partial'
            if tab['count']==0 and not tab['empty']:status='partial'
            pack('qn.item_catalog',stamp[:10],stamp if label=='全部' else stamp+'/'+label,at,out,tab['count'],status,f'千牛「{label}」页签')
    if (stage/'qnsku.json').exists():
        at,d=load('qnsku'); stamp=zoned(d['observed_at']); out={}; seen_pages=[]; totals=set(); duplicates=False
        for p in d['pages']:
            curr,total=map(int,p['page'].split('/')); seen_pages.append(curr); totals.add(total)
            for r in p['rows']:
                key=platform_id(r['sku_id']); match=title_map.get(r['item_title'],set())
                a={k:r.get(k) for k in ('item_title','state','type','search_title','properties')}; a.update(item_id=next(iter(match)) if len(match)==1 else None,price=number_display(r['price'],True),stock=number_display(r['quantity']))
                if key in out: duplicates=True
                out[key]=row(key,r['sku_title'],a)
        full=len(totals)==1 and seen_pages==list(range(1,next(iter(totals))+1)) and not d['pages'][-1]['has_next'] and not duplicates
        pack('qn.sku_catalog',stamp[:10],stamp,at,out.values(),None,'returned' if full else 'partial',f'分页 {len(seen_pages)}/{max(totals,default=0)}；页面未声明 SKU 总数')
    return errors


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('stage',type=Path);p.add_argument('--db',type=Path,default=DEFAULT_DB);p.add_argument('--shop',required=True); p.add_argument('--start',required=True,type=date.fromisoformat);p.add_argument('--end',required=True,type=date.fromisoformat)
    a=p.parse_args()
    if not a.stage.is_dir() or a.end<a.start: p.error('暂存目录不存在或日期范围无效')
    a.db.parent.mkdir(parents=True,exist_ok=True,mode=0o700);a.db.touch(mode=0o600,exist_ok=True)
    with sqlite3.connect(a.db) as db:
        failures=main_import(db,a.stage,a.shop,a.start,a.end)
        for entry in db.execute('SELECT dataset, row_count, counted_batches, reported_batches, empty_batches, gap_batches FROM warehouse_coverage WHERE row_count>0 OR gap_batches>0'):
            print(*entry,sep='\t')
        if failures:
            print('暂存缺件或未通过校验（按类型统计）：',dict(Counter((x[0],x[3]) for x in failures)))


if __name__=='__main__':main()
