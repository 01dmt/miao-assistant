#!/usr/bin/env python3
"""Stage supported merchant reports via the signed-in Ego Lite bridge; never mutate the shop.

Run with: uv run --no-project --with 'mcp~=2.3' python scripts/collect_shop_exports.py --help
"""
import argparse
import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
CN = timezone(timedelta(hours=8))
STOP = re.compile(r'滑块|验证码|操作过于频繁|请重新登录|异常请求|风控|captcha|risk control|not logged in|登录失效|未登录', re.I)


def requests(platform, start, end, today, snapshots):
    a,b=start.isoformat(),end.isoformat()
    if platform=='sycm':
        yield 'shopdaily','home-table',['--date',a,'--end-date',b]
    else:
        yield 'adscene30','scene-daily',['--date',a,'--end-date',b,'--all-fields']
    for offset in range((end-start).days+1):
        d=(end-timedelta(days=offset)).isoformat()
        if platform=='sycm':
            for prefix, cmd in [('items','item-list'),('categories','cate-list'),('sales','sale-shop-list'),('refund','refund-item-list')]:
                yield prefix+'-'+d,cmd,['--date',d,'--limit','50']
        else:
            yield 'plans-'+d,'report-campaign',['--date',d,'--limit','100','--all-fields']
            yield 'aditems-'+d,'report-item',['--date',d,'--limit','100','--all-fields','--offset','0']
            yield 'charges-'+d,'charge-summary',['--date',d]
    if snapshots:
        suffix=today.strftime('%Y%m%d'); d=today.isoformat()
        if platform=='sycm':
            yield 'macro'+suffix,'macro-monitor',[]
        else:
            for tag,cmd in [('promow','promo-wholesite'),('promok','promo-keyword'),('promoc','promo-crowd'),('units'+suffix,'promo-units')]:
                yield tag,cmd,['--status','start','pause','end']+([] if cmd=='promo-units' else ['--limit','100'])
            for tag,dim in [('adlive','date'),('adliveplan','campaign')]:
                yield tag+suffix,'report-realtime',['--date',d,'--dim',dim,'--limit','100','--all-fields']


def platform_message(payload):
    info=payload.get('info') or {}
    return ' '.join(str(x) for x in (payload.get('message'),payload.get('msg'),info.get('message')) if x)


async def collect(platform,root,stage,specs,extension):
    env=dict(os.environ,SYCM_MODE='extension',ALIMAMA_MODE='extension',
             SYCM_ONLY_EXTENSION_IDS=extension,ALIMAMA_ONLY_EXTENSION_IDS=extension,
             TB_MCP_TIMEOUT=os.environ.get('TB_MCP_TIMEOUT', '60'))
    launcher=StdioServerParameters(command=str(root/'scripts/tb.sh'),args=['mcp'],env=env)
    with open(os.devnull,'w') as no_log:
        async with stdio_client(launcher,errlog=no_log) as (r,w):
            async with ClientSession(r,w) as session:
                await session.initialize()
                for name,command,args in specs:
                    temp=stage/(name+'.incoming.json'); dest=stage/(name+'.json')
                    temp.unlink(missing_ok=True)
                    try:
                        res=await session.call_tool('run',{'platform':platform,'command':command,'args':[*args,'--out',str(temp)]})
                        text='\n'.join(c.text for c in res.content if getattr(c,'type','')=='text')
                        if STOP.search(text):
                            print(f'{platform} {name}：平台要求登录或验证，已停止。',flush=True)
                            return False
                        if res.is_error or not temp.is_file():
                            print(f'{platform} {name}：未取得报表，已停止本轮。',flush=True)
                            return False
                        try:
                            data=json.loads(temp.read_text(encoding='utf-8'))
                        except (ValueError,OSError):
                            print(f'{platform} {name}：报表不可读，已停止本轮。',flush=True)
                            return False
                        if isinstance(data,dict) and STOP.search(platform_message(data)):
                            print(f'{platform} {name}：平台要求登录或验证，已停止。',flush=True)
                            return False
                        temp.replace(dest)
                        print(f'{platform} {name}：已暂存，待入库校验',flush=True)
                    finally:
                        temp.unlink(missing_ok=True)
                    await asyncio.sleep(1)
    return True


async def work(a):
    today=datetime.now(CN).date()
    for platform,root in [('sycm',a.sycm_root),('alimama',ROOT)]:
        if a.platform not in ('both',platform):continue
        if not await collect(platform,root,a.stage,requests(platform,a.start,a.end,today,a.snapshots),a.extension_id):
            print('请在 Ego Lite 确认取数桥、登录状态和店铺后再试；此前已暂存的文件保留。')
            return 2
    return 0


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('stage',type=lambda s: Path(s).expanduser().resolve());p.add_argument('--sycm-root',type=lambda s: Path(s).expanduser().resolve(),default=ROOT.parent/'sycm-cli');p.add_argument('--platform',choices=('both','sycm','alimama'),default='both');p.add_argument('--extension-id',default='gifdenhgccikkfbodclkdbohicghfhco');p.add_argument('--start',required=True,type=date.fromisoformat);p.add_argument('--end',required=True,type=date.fromisoformat);p.add_argument('--snapshots',action='store_true')
    a=p.parse_args()
    if not 0<=(a.end-a.start).days<30 or a.end>=datetime.now(CN).date():
        p.error('历史日期只能到昨天，每批限制 30 天；实时快照用 --snapshots')
    os.umask(0o077)
    a.stage.mkdir(parents=True,exist_ok=True,mode=0o700)
    if a.stage.stat().st_mode & 0o077: p.error('暂存目录必须为私有权限（chmod 700）')
    raise SystemExit(asyncio.run(work(a)))


if __name__=='__main__':main()
