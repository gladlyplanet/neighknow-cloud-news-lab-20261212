"""Execute and reconcile the isolated lab. Only a verified Pages receipt records daily success."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, new as hmac_new
import re
from html import escape
import json
import os
from pathlib import Path
import shutil
import sys
from urllib.parse import urljoin
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from collect import BJ, CATEGORIES, COUNTRIES, STATES, Harvest, Network, combine, isotime

PRIMARY='17 11 * * *'
RECOVERY='47 11 * * *'
REPOSITORY='gladlyplanet/neighknow-cloud-news-lab-20261212'
BASE='https://gladlyplanet.github.io/neighknow-cloud-news-lab-20261212/'
FORMATS=('zh-CN','en')


def load(file,default=None):
    return json.loads(file.read_text(encoding='utf-8')) if file.exists() else default


def encode(payload):
    return (json.dumps(payload,ensure_ascii=False,sort_keys=True,indent=2)+'\n').encode('utf-8')


def put(file,payload):
    file.parent.mkdir(parents=True,exist_ok=True)
    temp=file.with_suffix('.tmp')
    temp.write_bytes(encode(payload));temp.replace(file)


def digest(payload):
    return sha256(encode({k:v for k,v in payload.items() if k!='receipt'})).hexdigest()


def plan(event,cron,at,last_complete,case_started=None):
    now=at.astimezone(BJ)
    scheduled=None
    today=now.date().isoformat()
    if event=='schedule':
        if cron not in (PRIMARY,RECOVERY):
            return None,'unknown-schedule'
        minute,hour,*_=cron.split(' ')
        ref=(case_started or at).astimezone(BJ)
        scheduled=ref.replace(hour=int(hour),minute=int(minute),second=0,microsecond=0)
        if scheduled>ref:scheduled-=timedelta(days=1)
        planned=scheduled.astimezone(BJ).date().isoformat()
        if planned!=today:
            return None,'cross-day-late-schedule'
        if last_complete and last_complete>=planned:
            return None,'day-already-published'
        return dict(mode='daily',day=planned,slot=scheduled.isoformat()),'ready'
    if event=='cloudflare-cron':
        planned=(case_started or at).astimezone(BJ).date().isoformat()
        if planned!=today:
            return None,'cross-day-late-recovery'
        if last_complete and last_complete>=planned:
            return None,'day-already-published'
        return dict(mode='daily',day=planned,slot=(case_started or at).isoformat()),'ready'
    if event in ('workflow_dispatch','local'):
        return dict(mode='manual',day=today,slot=None),'ready'
    return None,'unauthorised-trigger'


def fmt(value,english=False):
    if not value:return 'Unknown' if english else '未核实'
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        if len(value)==10:return value
        return stamp.astimezone(BJ).strftime('%Y-%m-%d %H:%M:%S UTC+08:00')
    except ValueError:return value


def page(snapshot,locale,manual=False):
    en=locale=='en'
    t=lambda zh,eng:eng if en else zh
    data=snapshot['items']
    meta=snapshot['meta']
    opposite='zh-CN' if en else 'en'
    label=t('Cloud Lab · 云端隔离测试','Cloud Lab · isolated trial')
    count=len(snapshot['added'])
    status=t('检查完成，本轮没有符合条件的新增','Checks completed; no eligible new events.') if count==0 else t(f'检查完成，新增 {count} 条',f'Checks completed; {count} new items.')
    if meta.get('state')!='complete':
        status=t('检查未完成，不能判断是否有新增预警。','The check is incomplete; a lack of new alerts cannot be established.')
    coverage=meta.get('coverageGaps',[])
    supplementary=t('补充来源有未完成或待确认项。','Some supplementary sources could not be fully checked.') if coverage else ''
    attrs=[
      (t('最近检查完成','Last completed check'),fmt(meta.get('finished'),en)),
      (t('取样时间','Collection started'),fmt(meta.get('started'),en)),
      (t('最近新增原文日期','Latest new source date'),fmt(meta.get('latestPublished'),en)),
      (t('执行类别','Run type'),t('人工云端运行','Cloud manual run') if manual else t('云端每日定时','Cloud daily schedule')),
      (t('证据状态','Check state'),status),
      (t('补充覆盖','Supplementary coverage'),supplementary)
    ]
    regions={'UK':['英国','United Kingdom'],'Norway':['挪威','Norway'],
             'China':['中国','China'],'欧盟':['欧盟','European Union'],'Uganda':['乌干达','Uganda'],
             '全球／英国':['全球／英国','Global / UK']}
    def link(r):
        label=t('国家统计局网站 · www.stats.gov.cn','National Bureau of Statistics website · www.stats.gov.cn') if r['sourceId']=='nbs-statistics' else t('查看官方原文','Official original')
        return '<a href="'+escape(r['source'],quote=True)+'" rel="noreferrer">'+label+'</a>'
    def article(r):
        info=' · '.join([t('来源日期 ','Publication ')+r['published'][:10],r['issuer'][int(en)], regions.get(r['region'],[r['region'],r['region']])[int(en)],STATES[r['lifecycle']][int(en)]])
        scope=[]
        if r.get('productOriginal'):
            scope.append(t('公告品名 ','Product in notice ')+r['productOriginal'])
        if r.get('origins'):
            scope.append(t('原产地 ','Origins ')+', '.join(r['origins']) if en else '原产地 '+'、'.join(COUNTRIES[x] for x in r['origins']))
        if r.get('effective'):
            scope.append(t('生效时间 ','Commencement ')+fmt(r.get('effective'),en))
        title=r['title'][int(en)]
        original='<p class="original">'+escape(r['originalTitle'])+'</p>' if title!=r['originalTitle'] else ''
        return ('<article data-record="'+escape(r['id'],quote=True)+'"><h3>'+escape(title)+'</h3>'+original+
         '<p class="time">'+escape(info)+'</p><p>'+escape(r['summary'][int(en)])+'</p>'+
         ('<p>'+escape(' · '.join(scope))+'</p>' if scope else '')+link(r)+'</article>')
    pieces=''.join('<section><h2>'+CATEGORIES[area][int(en)]+'</h2>'+(''.join(article(r) for r in data if r['category']==area) or
      '<p>'+t('本次没有可展示的核验记录','No verified record is displayed for this category.')+'</p>')+'</section>'
       for area in ('leader','diplomat','business','policy','alert'))
    return ('<!doctype html><html lang="'+locale+'"><meta charset="utf-8"><meta name=viewport content="width=device-width, initial-scale=1">'
      '<meta name=robots content="noindex,nofollow"><title>'+label+'</title><style>'
      'body{margin:0;background:#f8f5ec;color:#143c32;font:17px/1.54 system-ui}main{width:min(calc(100% - 36px),1100px);margin:38px auto}'
      'h1{font-size:clamp(1.8rem,4vw,3.25rem);line-height:1.1}h2{border-bottom:2px solid #a68848;margin-top:1.55em}'
      'article{background:#fff;border:1px solid #e0e1d8;border-radius:8px;padding:15px 20px;margin:12px 0}'
      'p,h3,div{overflow-wrap:anywhere}h3{margin:.1em 0 .6em}.original,.time{color:#466059;font-size:.92em}'
      'a{color:#0d6048}.meta{padding:14px 18px;border-radius:8px;background:#e7ecdf}.meta div{margin:4px 0}'
      '</style><main><a href="'+opposite+'.html">'+t('English','中文')+'</a><h1>'+label+'</h1><div class=meta>'+
      ''.join('<div><strong>'+escape(k)+'</strong>　'+escape(v)+'</div>' for k,v in attrs if v)+'</div>'+pieces+'</main></html>')


def site(snapshot,site_root,store):
    site_root.mkdir(parents=True,exist_ok=True)
    (site_root/'robots.txt').write_text('User-agent: *\nDisallow: /\n',encoding='utf-8')
    history_root=site_root/'history'
    history_root.mkdir(exist_ok=True)
    for file in sorted((store/'checks').glob('*.json')):
        prior=load(file)
        target=history_root/file.stem
        target.mkdir(exist_ok=True)
        put(target/'snapshot.json',prior)
        for locale in FORMATS:(target/(locale+'.html')).write_text(page(prior,locale),encoding='utf-8')
    manual=snapshot['meta']['mode']=='manual'
    manifests={'sha256':digest(snapshot),'mode':snapshot['meta']['mode'],'day':snapshot['meta']['day'],'sourceCommit':snapshot['meta']['commit'],
               'count':len(snapshot['items']),'runId':snapshot['meta']['runId']}
    if manual:
        (site_root/'manual').mkdir(exist_ok=True)
        put(site_root/'manual/snapshot.json',snapshot)
        for locale in FORMATS:(site_root/'manual'/(locale+'.html')).write_text(page(snapshot,locale,True),encoding='utf-8')
        put(site_root/'manual/manifest.json',manifests)
        current=load(store/'latest.json')
        if current:
            put(site_root/'snapshot.json',current)
            for locale in FORMATS:(site_root/(locale+'.html')).write_text(page(current,locale),encoding='utf-8')
            put(site_root/'manifest.json',{'sha256':digest(current),'mode':'daily','day':current['meta']['day'],'count':len(current['items'])})
        else:
            for locale in FORMATS:
                en=locale=='en'
                notice='Awaiting the first verified scheduled update.' if en else '等待首个已验证的云端定时更新。'
                manual_link='Open the separate manual test' if en else '查看单独的手动测试'
                (site_root/(locale+'.html')).write_text(
                    f'<!doctype html><html lang="{locale}"><meta charset="utf-8"><meta name="robots" content="noindex,nofollow">'
                    f'<title>NeighKnow Cloud Lab</title><main><h1>{notice}</h1><p><a href="manual/{locale}.html">{manual_link}</a></p></main></html>',
                    encoding='utf-8')
    else:
        put(site_root/'snapshot.json',snapshot)
        put(site_root/'manifest.json',manifests)
        for locale in FORMATS:(site_root/(locale+'.html')).write_text(page(snapshot,locale),encoding='utf-8')
        manual_prior=load(store/'manual.json')
        if manual_prior:
            (site_root/'manual').mkdir(exist_ok=True)
            put(site_root/'manual/snapshot.json',manual_prior)
            for locale in FORMATS:(site_root/'manual'/(locale+'.html')).write_text(page(manual_prior,locale,True),encoding='utf-8')
            put(site_root/'manual/manifest.json',{'sha256':digest(manual_prior),'mode':'manual','day':manual_prior['meta']['day'],'count':len(manual_prior['items'])})
    shutil.copyfile(site_root/'zh-CN.html',site_root/'index.html')


def event_info():
    if not os.getenv('GITHUB_ACTIONS'):
        return 'local',None,None,'local',None
    if os.getenv('GITHUB_REPOSITORY')!=REPOSITORY:
        raise ValueError('workflow is authorised only in the isolated repository')
    payload=load(Path(os.environ['GITHUB_EVENT_PATH']),{})
    event=os.environ['GITHUB_EVENT_NAME']
    marker=payload.get('schedule')
    if event=='workflow_dispatch' and payload.get('inputs',{}).get('mode')=='cloudflare-cron':
        marker=authenticate_recovery(payload['inputs'],os.environ.get('NEIGHKNOW_RECOVERY_HMAC',''))
        event='cloudflare-cron'
    return event,marker,os.environ.get('GITHUB_SHA'),os.environ['GITHUB_RUN_ID'],os.environ['GITHUB_SERVER_URL']+'/'+REPOSITORY+'/actions/runs/'+os.environ['GITHUB_RUN_ID']


def authenticate_recovery(inputs,secret,now=None):
    now=now or datetime.now(timezone.utc)
    seconds=inputs.get('scheduled_at','')
    day=inputs.get('planned_date','')
    ticket=inputs.get('ticket','')
    if not re.fullmatch(r'[a-f0-9]{64}',secret) or not re.fullmatch(r'[0-9]{10}',seconds):
        raise ValueError('missing or invalid isolated recovery proof')
    when=datetime.fromtimestamp(int(seconds),timezone.utc)
    if when.hour!=4 or when.minute!=17 or when.astimezone(BJ).date().isoformat()!=day:
        raise ValueError('invalid recovery slot')
    if not 0<=(now-when).total_seconds()<=3600 or now.astimezone(BJ).date().isoformat()!=day:
        raise ValueError('recovery proof expired or outside the Beijing day')
    proof=hmac_new(secret.encode(),f'{REPOSITORY}\n{day}\n{seconds}'.encode(),'sha256').hexdigest()
    if not compare_digest(proof,ticket):
        raise ValueError('recovery proof mismatch')
    return when.isoformat()


def inspect(args,network=None,at=None):
    event,cron,commit,run_id,run_url=event_info()
    now=at or datetime.now(timezone.utc)
    daily=load(args.store/'latest.json')
    last=daily['meta']['day'] if daily else None
    scheduled_creation=os.getenv('NEIGHKNOW_RUN_CREATED') if event=='schedule' else cron if event=='cloudflare-cron' else None
    case_started=datetime.fromisoformat(scheduled_creation.replace('Z','+00:00')) if scheduled_creation else None
    repair=None
    today=now.astimezone(BJ).date().isoformat()
    if daily and last==today and event in ('schedule','cloudflare-cron'):
        expected=daily.get('receipt',{}).get('hash')
        candidate={k:v for k,v in daily.items() if k!='receipt'}
        if expected != digest(candidate):
            raise ValueError('existing ledger content conflicts with its receipt')
        try:
            published=live_manifest(False,run_id)
        except HTTPError as error:
            if error.code != 404:
                raise
            published={}
        if published.get('sha256')!=expected:
            repair=candidate
    intent,why=plan(event,cron,now,None if repair else last,case_started)
    args.output.mkdir(parents=True,exist_ok=True)
    run=dict(event=event,githubEvent=os.getenv('GITHUB_EVENT_NAME',event),cron=cron,commit=commit,runId=run_id,runUrl=run_url,started=now.isoformat(),githubCreated=scheduled_creation,plan=intent,reason=why)
    if intent and event=='cloudflare-cron':
        claim=args.store/'recovery-attempts'/(intent['day']+'.json')
        previous_claim=load(claim,{})
        attempts=previous_claim.get('runs',[previous_claim['runId']] if 'runId' in previous_claim else [])
        if run_id in attempts or len(attempts)>=2:
            intent=None
            run.update(reason='recovery-attempt-limit',plan=None)
        else:
            put(claim,{'day':intent['day'],'slot':intent['slot'],'runs':[*attempts,run_id]})
    if not intent:
        put(args.output/'run.json',run)
        return 'skip'
    key=intent['day'] if intent['mode']=='daily' else 'manual'
    stage_file=args.store/'staging'/(key+'.json')
    previous={'snapshot':repair} if repair else load(stage_file)
    if intent['mode']=='daily' and previous and previous.get('snapshot'):
        snapshot=previous['snapshot']
        if snapshot['meta']['day']!=intent['day']:
            raise ValueError('staging belongs to another day')
        run.update(state='needs-deploy',resumedFrom=snapshot['meta']['runId'],requests=0,publishedDatapoints=len(snapshot['items']))
    else:
        net=network or Network()
        fetcher=Harvest(net,now.astimezone(BJ).date(),previous)
        discovered=fetcher.collect()
        incomplete=[k for k,v in fetcher.source_state.items() if v['required'] and v['status']!='complete']
        incomplete_coverage=sorted(name for name,state in fetcher.source_state.items()
                                   if state['status']!='complete' or state.get('itemErrors',0))
        stats=dict(requests=net.count,policyRequests=getattr(net,'policy_count',0),bytes=net.size,requestsLog=net.log,sourceCoverage=fetcher.source_state,
            decisions=fetcher.log,held=fetcher.pending,independentlyVerified=len(discovered),missingRequired=incomplete,coverageGaps=incomplete_coverage,coverageComplete=not incomplete,finished=isotime(),paidApiCalls=0)
        put(args.output/'harvest.json',stats)
        run.update({k:stats[k] for k in ('requests','policyRequests','bytes','independentlyVerified','missingRequired','coverageGaps','coverageComplete','finished','paidApiCalls')})
        if incomplete:
            put(stage_file,dict(verified=fetcher.verified,blocked=incomplete,run=run))
            run['state']='incomplete'
            put(args.output/'run.json',run)
            return 'incomplete'
        agreed=dedupe_source_events(discovered)
        items,added,revised,duplicates=combine(daily['items'] if daily and intent['mode']=='daily' else [],agreed)
        snapshot=dict(meta={**intent,**run,'slot':intent['slot'],'finished':stats['finished'],'state':'complete',
                            'latestPublished':next((r['published'][:10] for r in items if r['id'] in added),None)
                                               or (daily or {}).get('meta',{}).get('latestPublished')},
                      items=items,added=added,revised=revised,duplicates=duplicates)
        put(stage_file,dict(snapshot=snapshot))
        run.update(added=len(added),revised=len(revised),duplicates=len(duplicates),state='needs-deploy')
    run['expectedHash']=digest(snapshot)
    put(args.output/'run.json',run)
    put(args.output/'snapshot.json',snapshot)
    if intent['mode']=='daily' and run.get('resumedFrom'):
        try:
            if live_manifest(False,run_id).get('sha256')==digest(snapshot):
                return 'verify-existing'
        except (OSError, ValueError):
            pass
    site(snapshot,args.output/'site',args.store)
    return 'needs-deploy'


def dedupe_source_events(rows):
    """Exclude secondary pages for a known case only with document-family corroboration."""
    families={r['family'] for r in rows if r.get('family')}
    return [r for r in rows if r['source'] not in families]


def live_manifest(manual,run_id):
    endpoint=urljoin(BASE,'manual/manifest.json' if manual else 'manifest.json')
    req=Request(endpoint+'?check='+run_id,headers={'User-Agent':'NeighKnow Pages receipt','Cache-Control':'no-cache'})
    with urlopen(req,timeout=15) as res:
        return json.load(res)


def receipt(args):
    run=load(args.output/'run.json')
    snapshot=load(args.output/'snapshot.json')
    if not run or not snapshot or run.get('expectedHash')!=digest(snapshot):
        raise ValueError('no matching prepared snapshot')
    event,_,commit,run_id,_=event_info()
    if event=='local':raise ValueError('a local process cannot record cloud success')
    manual=snapshot['meta']['mode']=='manual'
    if snapshot['meta']['commit']!=commit and run.get('resumedFrom') != snapshot['meta']['runId']:
        raise ValueError('workflow revision changed since the snapshot was prepared')
    manifest_path='manual/manifest.json' if manual else 'manifest.json'
    manifest=live_manifest(manual,run_id)
    if (manifest.get('sha256')!=digest(snapshot) or manifest.get('day')!=snapshot['meta']['day']
            or manifest.get('mode')!=snapshot['meta']['mode'] or manifest.get('count')!=len(snapshot['items'])):
        raise ValueError('live Pages data hash or scope mismatch')
    snapshot_path='manual/snapshot.json' if manual else 'snapshot.json'
    public_snapshot=urljoin(BASE,snapshot_path)
    with urlopen(Request(public_snapshot+'?check='+run_id,headers={'User-Agent':'NeighKnow Pages receipt'}),timeout=15) as res:
        if digest(json.loads(res.read(750_000)))!=digest(snapshot):
            raise ValueError('published snapshot differs from the verified candidate')
    if not manual and (snapshot['meta'].get('coverageComplete') is not True or
            datetime.now(BJ).date().isoformat()!=snapshot['meta']['day']):
        raise ValueError('coverage incomplete or daily check crossed midnight')
    # Confirm both Pages assets are real and both language variants mention the accepted result.
    from html import unescape
    for locale in FORMATS:
        endpoint=urljoin(BASE,('manual/' if manual else '')+locale+'.html')
        with urlopen(Request(endpoint+'?check='+run_id,headers={'User-Agent':'NeighKnow Pages receipt'}),timeout=15) as res:
            raw=unescape(res.read(750_000).decode('utf-8'))
        i=int(locale=='en')
        if '<html lang="'+locale+'"' not in raw or any(
            f'data-record="{r["id"]}"' not in raw or r['title'][i] not in raw or r['summary'][i] not in raw
            or r['source'] not in raw for r in snapshot['items']):
            raise ValueError('live bilingual contents mismatch')
    current=load(args.store/'latest.json')
    if not manual and current:
        current_day=current['meta']['day']
        new_day=snapshot['meta']['day']
        if current_day>new_day or (current_day==new_day and current['receipt']['hash']!=digest(snapshot)):
            raise ValueError('a newer or conflicting successful day already exists')
    proof=dict(verified=isotime(),hash=digest(snapshot),manifest=manifest_path,liveUrl=BASE,verifiedRunId=run_id,
               runUrl=run['runUrl'],event=event,cron=run['cron'],day=snapshot['meta']['day'],
               bilingualChecks=list(FORMATS),coverageComplete=snapshot['meta'].get('coverageComplete',False))
    saved={**snapshot,'receipt':proof}
    if manual:
        put(args.store/'manual.json',saved)
    else:
        put(args.store/'latest.json',saved)
        put(args.store/'checks'/(snapshot['meta']['day']+'.json'),saved)
    put(args.output/'receipt.json',proof)
    print(json.dumps(proof,ensure_ascii=False))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command',choices=['collect','verify'])
    ap.add_argument('--store',type=Path,required=True);ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    if args.command=='verify':
        receipt(args)
        return
    state=inspect(args)
    raw=load(args.output/'run.json')
    print(json.dumps(raw,ensure_ascii=False))
    if where:=os.getenv('GITHUB_OUTPUT'):
        with open(where,'a',encoding='utf-8') as f:f.write('trial_state='+state+'\n')


if __name__=='__main__':
    main()

