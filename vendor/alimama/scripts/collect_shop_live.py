#!/usr/bin/env python3
"""仅采集商品实时排行及万相台计划状态/实时表现；不取历史，不设置定时。"""
import argparse
import asyncio
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from collect_shop_exports import CN, ROOT, collect
from shop_data import DEFAULT_DB, parse_snapshot, save
from shop_warehouse import AD_METRICS, LABELS, WAREHOUSE, from_keys, get_ad, row, save_batch, time_at, whole

SCENES = {'promow':'wholesite','promok':'keyword','promoc':'crowd'}


def ad_specs(day):
    for key,scene in SCENES.items():
        yield key,'promo-'+scene,['--status','start','pause','end','--limit','100']
    yield 'adliveplan','report-realtime',['--date',day,'--dim','campaign','--limit','100','--all-fields']


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def verified_ad_batches(stage, shop, day):
    batches = []
    for name in (*SCENES, 'adliveplan'):
        path = stage/(name+'.json')
        stamp, data = time_at(path), get_ad(read_json(path))
        count, entries = whole(data['count']), data['list']
        if stamp[:10] != day or not isinstance(entries,list) or len(entries) != count:
            raise ValueError('万相台日期不一致或未取得全量计划列表')
        live = name == 'adliveplan'
        if live and entries:
            totals = data.get('totalData')
            if not isinstance(totals, list) or len(totals)!=1:
                raise ValueError('万相台计划报表缺少对账合计')
            for key, scale in [('charge', '0.01'), ('adPv', '1'), ('click', '1')]:
                actual = sum((Decimal(str(r[key])) for r in entries), Decimal(0))
                if actual.quantize(Decimal(scale)) != Decimal(str(totals[0][key])).quantize(Decimal(scale)):
                    raise ValueError('万相台计划合计未对平')
        rows = []
        for r in entries:
            key = str(r['campaignId'])
            if not key.isascii() or not key.isdigit():
                raise ValueError('计划 ID 无效')
            attrs = from_keys(r,'sceneId','bizCode','originalSceneId','originalSceneName','scene1Name',
                              'displayStatus','onlineStatus','gmtModified','dayBudget','totalBudget','launchPeriodDisplayTime')
            if not live and 'displayStatus' not in attrs:
                raise ValueError('管理列表缺少计划状态')
            rows.append(row(key,r['campaignName'],attrs,r if live else None,AD_METRICS))
        if len({r[0] for r in rows}) != len(rows):
            raise ValueError('计划 ID 重复')
        dataset = 'alimama.live_campaigns' if live else 'alimama.campaign_status'
        scope = stamp if live else SCENES[name]+'/'+stamp
        batches.append(((shop,dataset,day,scope),stamp,rows,count))
    return batches


def persist(stage, dbpath, shop, day):
    rank = read_json(stage/'rank-live.json')
    _, _, rank_day, count, items, _ = parse_snapshot(rank)
    if day != rank_day or count != len(items) or 'options' not in rank:
        raise ValueError('商品实时榜与采集日期或覆盖约定不符')
    batches = verified_ad_batches(stage,shop,day)
    dbpath.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    dbpath.touch(mode=0o600,exist_ok=True)
    with sqlite3.connect(dbpath) as db:
        rank_receipt = save(db,rank,shop)
        db.executescript(WAREHOUSE)
        with db:
            db.executemany('INSERT OR IGNORE INTO dataset_catalog VALUES(?,?,?,?)',LABELS)
        for key,at,rows,n in batches:
            save_batch(db,key,at,rows,n,note='当天实时批次；状态与实绩各自记录采集时点')
            print(f'{key[1]} {key[3]}：{len(rows)}/{n} 条',flush=True)
        print(rank_receipt,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--shop',required=True)
    p.add_argument('--db',type=Path,default=DEFAULT_DB)
    p.add_argument('--extension-id',default='gifdenhgccikkfbodclkdbohicghfhco')
    args=p.parse_args()
    os.umask(0o077)
    browser=shutil.which('ego-browser') or str(Path.home()/'.local/bin/ego-browser')
    day=datetime.now(CN).date().isoformat(); started=monotonic()
    try:
        with TemporaryDirectory(prefix='shop-live-') as temp:
            stage=Path(temp).resolve()
            js='const SHOP='+json.dumps(args.shop)+', OUT='+json.dumps(str(stage/'rank-live.json'))+';\n'
            js+=(ROOT/'scripts/collect_sycm_live.js').read_text(encoding='utf-8')
            if subprocess.run([browser,'nodejs'],input=js,text=True,check=False,timeout=90).returncode:
                return 2
            if not asyncio.run(collect('alimama',ROOT,stage,list(ad_specs(day)),args.extension_id)):
                return 2
            persist(stage,args.db,args.shop,day)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, subprocess.TimeoutExpired):
        print('本轮取数或入库校验失败，请检查页面和连接；不发布未通过校验的数据。',flush=True)
        return 2
    finally:
        print(f'本轮总运行时间：{monotonic()-started:.1f} 秒',flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
