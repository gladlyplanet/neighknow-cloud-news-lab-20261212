"""Read-only editorial verification. Indexes discover events; no fixed article is an intake requirement."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET

BJ = timezone(timedelta(hours=8))
UA = 'NeighKnow-Cloud-Lab/1.0 (+https://buzchina.com/en/contact/)'
ROOT = Path(__file__).parent
SOURCES = json.loads((ROOT/'sources.json').read_text(encoding='utf-8'))
MAX_REQUESTS = 55
MAX_POLICY_REQUESTS = 20
MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December']
COUNTRIES = dict(zip(
    ['India','Taiwan','Turkey','Türkiye','Vietnam','China','Mexico','South Korea','United States','United Kingdom','Egypt','Indonesia','Thailand','Malaysia','Singapore','Canada','Australia','Japan','Pakistan','Norway','Kenya','Ghana'],
    ['印度','中国台湾','土耳其','土耳其','越南','中国','墨西哥','韩国','美国','英国','埃及','印度尼西亚','泰国','马来西亚','新加坡','加拿大','澳大利亚','日本','巴基斯坦','挪威','肯尼亚','加纳']))
CATEGORIES={'leader':['领导人动态','Leaders'],'diplomat':['外交官新闻','Diplomacy'],
    'business':['国际商业新闻','Business'],'policy':['全球政策动态','Policy'],'alert':['全球商业预警','Business alerts']}
STATES={
    'planned':['计划／拟议','Planned or proposed'],'investigation':['调查','Investigation'],
    'registration':['进口登记','Import registration'], 'announced':['已公布','Announced'],
    'effective':['公告生效日期已到','Announced effective date reached'],
    'expired':['已终止或已失效','Terminated or expired'],'review':['待复核','Needs review'],
}
DAY = r'\d{1,2} (?:'+'|'.join(MONTHS)+r') 20\d\d'
MONTH = r'('+'|'.join(MONTHS)+r') (20\d\d)'
DOC = re.compile(r'\b(20\d{2}/\d+)\b')


def norm(s):
    return ' '.join(re.findall(r'[^\W_]+',clean(s).casefold()))


def clean(s):
    return ' '.join(unescape(s or '').split())


def isotime():
    return datetime.now(timezone.utc).isoformat()


def published(s):
    if not s:
        return None
    s=clean(s)
    try:
        v=datetime.fromisoformat(s.replace('Z','+00:00'))
        return v.date().isoformat() if len(s)==10 else v.isoformat() if v.tzinfo else None
    except ValueError:
        pass
    for fmt in ('%d %B %Y','%Y年%m月%d日'):
        try:return datetime.strptime(s,fmt).date().isoformat()
        except ValueError:pass
    try:return parsedate_to_datetime(s).isoformat()
    except (TypeError, ValueError, AttributeError):return None


def clean_url(url, host, query=False):
    x=urlsplit(url)
    if x.scheme!='https' or x.netloc!=host or re.search(r'\\|(?:^|/)\.\.?(?:/|$)|%2e|%2f|[\x00-\x20]',x.path,re.I):
        raise ReadError('URL outside source policy')
    return urlunsplit(('https',host,x.path or '/',x.query if query else '',''))


class ReadError(Exception):
    def __init__(self,message,status=None):
        super().__init__(message)
        self.status=status


class Budget(ReadError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Network:
    def __init__(self,limit=MAX_REQUESTS):
        self.limit=limit
        self.count=0
        self.policy_count=0
        self.lane='general'
        self.size=0
        self.log=[]
        self.robots={}
        self.content={}
        self.opener=build_opener(NoRedirect)
        self.deadline=time.monotonic()+132

    def request(self,url,host,*,robot=False):
        key=clean_url(url,host,query=True)
        if key in self.content:
            return self.content[key]
        if not robot:
            if host not in self.robots:
                try:
                    body,_=self.request('https://'+host+'/robots.txt',host,robot=True)
                    if re.search(rb'<(?:html|!doctype html)\b',body[:600],re.I):
                        raise ReadError('robots returned HTML')
                    parser=RobotFileParser();parser.parse(body.decode('utf-8','replace').splitlines())
                    self.robots[host]=parser
                except Budget:
                    raise
                except ReadError as error:
                    if error.status in (404,410):
                        parser=RobotFileParser();parser.parse([]);self.robots[host]=parser
                    else:
                        self.robots[host]=None
            parser=self.robots[host]
            if parser is None or not parser.can_fetch(UA,key):
                raise ReadError('robots unavailable or disallows access')
        current=key
        for _ in range(3):
            if self.count>=self.limit or time.monotonic()>=self.deadline:
                raise Budget('request or wall-time ceiling')
            if self.lane=='policy':
                if self.policy_count>=MAX_POLICY_REQUESTS:
                    raise Budget('policy request ceiling')
                self.policy_count+=1
            self.count+=1
            record={'url':current,'at':isotime(),'lane':self.lane}
            self.log.append(record)
            try:
                with self.opener.open(Request(current,headers={'User-Agent':UA,'Accept-Encoding':'identity'}),timeout=6) as response:
                    record['http']=response.status
                    if response.status!=200:raise ReadError('non-200 document',response.status)
                    body=response.read(650_001)
                    self.size+=len(body);record['bytes']=len(body)
                    if len(body)>650_000:raise ReadError('document exceeds byte ceiling')
                    if robot and urlsplit(current).path!='/robots.txt':raise ReadError('robots redirect leaves robots path')
                    self.content[key]=(body,current)
                    return body,current
            except HTTPError as err:
                record['http']=err.code
                if err.code in (301,302,303,307,308) and err.headers.get('Location'):
                    current=clean_url(urljoin(current,err.headers['Location']),host,query=True)
                    if robot and urlsplit(current).path!='/robots.txt':raise ReadError('robots redirect leaves robots path')
                    continue
                raise ReadError('HTTP '+str(err.code),err.code) from None
            except (URLError,TimeoutError,OSError) as err:
                record['error']=type(err).__name__
                raise ReadError('network or timeout') from None
        raise ReadError('redirect ceiling')


class Page(HTMLParser):
    def __init__(self,body):
        super().__init__(convert_charrefs=True)
        self.raw=body.decode('utf-8-sig','replace')
        self.meta={};self.links=[];self.parts=[];self.h1=[];self.a=None;self.h=None;self.skip=None
        self.feed(self.raw)

    def handle_starttag(self,t,attrs):
        attrs=dict(attrs)
        if t=='meta':
            self.meta[attrs.get('name',attrs.get('property','')).lower()]=attrs.get('content','')
        elif t=='h1':
            self.h=[]
        elif t=='a' and attrs.get('href'):
            self.a=[attrs['href'],[]]
        elif t in ('script','style'):self.skip=t

    def handle_endtag(self,t):
        if t==self.skip:self.skip=None
        if t=='a' and self.a:
            self.links.append((self.a[0],clean(' '.join(self.a[1]))));self.a=None
        if t=='h1' and self.h is not None:
            self.h1.append(clean(' '.join(self.h)));self.h=None

    def handle_data(self,d):
        if self.skip:return
        self.parts.append(d)
        if self.a:self.a[1].append(d)
        if self.h is not None:self.h.append(d.strip())

    @property
    def text(self):return clean(' '.join(self.parts))
    @property
    def title(self):return next((h for h in self.h1 if h),self.meta.get('og:title',''))


def official_date(page):
    for k in ('govuk:first-published-at','article:published_time','og:article:published_time','pubdate','publishdate','datepublished'):
        if d:=published(page.meta.get(k)):return d
    if m:=re.search(r'\b(?:Released|Release date|Published)\s*:?\s*('+DAY+r')\b',page.text):
        return published(m[1])
    return None


def eu_publication_date(page,url):
    dates=re.findall(r'<dt[^>]*>\s*Publication date\s*</dt>\s*<dd[^>]*>\s*<div[^>]*>\s*('+DAY+r')',page.raw,re.I)
    if len(dates)!=1:return None
    recorded=[]
    for block in re.findall(r'<script\b[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',page.raw,re.I|re.S):
        try:
            item=json.loads(block)
        except (ValueError,TypeError):
            continue
        documents=item.get('@graph',[item]) if isinstance(item,dict) else item
        if not isinstance(documents,list):continue
        for row in documents:
            if not isinstance(row,dict):continue
            typ=row.get('@type')
            if 'NewsArticle' not in (typ if isinstance(typ,list) else [typ]):continue
            parent=row.get('mainEntityOfPage')
            addresses=[row.get('url'),row.get('@id'),parent.get('@id') if isinstance(parent,dict) else parent]
            if not any(isinstance(address,str) and address.split('#',1)[0].rstrip('/') in (url.removesuffix('_en'),url) for address in addresses):
                continue
            stamp=published(row.get('datePublished'))
            if stamp and stamp[:10]==published(dates[0]):recorded.append(stamp)
    return recorded[0] if len(set(recorded))==1 else None


def get_links(body,adapter,allow_empty=False):
    if adapter!='feed':
        return [dict(url=url,title=title,hint=None) for url,title in Page(body).links]
    if re.search(rb'<!DOCTYPE|<!ENTITY',body,re.I):
        raise ReadError('feed declarations are not accepted')
    try: root=ET.fromstring(body)
    except ET.ParseError:raise ReadError('invalid XML') from None
    for node in root.iter():node.tag=node.tag.rsplit('}',1)[-1]
    entries=root.findall('entry') or root.findall('channel/item')
    if not entries:
        if allow_empty and root.tag=='rss' and root.find('channel') is not None:return []
        raise ReadError('empty or unrecognised feed')
    result=[]
    for entry in entries:
        link=next((k.get('href') or k.text for k in entry.findall('link') if k.get('rel','alternate')=='alternate'),None)
        if link:result.append(dict(url=link,title=clean(entry.findtext('title')),hint=published(entry.findtext('published') or entry.findtext('pubDate'))))
    return result


def event_key(title,url,kind,doc):
    if doc and kind in ('policy','alert'):return 'govuk-doc-'+doc[0].replace('/','-')
    return 'url-'+sha256(url.encode()).hexdigest()[:20]


def family_slug(url):
    path=urlsplit(url).path
    return path.strip('/').split('/')[-1]


NORWAY_SERIES = {
    'building statistics': '建筑统计',
    'external trade in goods': '货物贸易统计',
    'consumer price index': '居民消费价格指数',
    'producer price index': '生产者价格指数',
    'economic trends': '经济趋势统计',
    'construction cost index for residential buildings': '住宅建设成本指数',
    'national accounts non financial sector accounts': '国民账户（非金融部门）',
}
CHINA_SERIES = {
    'consumer price index': '居民消费价格指数',
    'industrial producer price indexes': '工业生产者价格指数',
    'purchasing managers index': '采购经理指数',
}
NBS_SERIES = re.compile(r"(.+?) (?:in|for) "+MONTH,re.I)


def source_publication_date(source,page,url,feed=None):
    if source['id']=='eu-trade':
        first=eu_publication_date(page,url)
        return first if first and (not feed or first[:10]==feed[:10]) else None
    if source['id']=='ssb-statistics':
        dates={published(m) for m in re.findall(r'(?<!last )\bUpdated:\s*('+DAY+r')',page.text,re.I)}
        return feed if feed and dates=={feed[:10]} else None
    first=official_date(page)
    if source['id']=='nbs-statistics':
        path=re.search(r'/t(20\d{6})_',urlsplit(url).path)
        if not path:
            return None
        year,month,day=path[1][:4],path[1][4:6],path[1][6:]
        expected=f'{year}-{month}-{day}'
        try:
            declared=datetime.strptime(page.meta.get('pubdate',''),'%Y/%m/%d %H:%M').replace(tzinfo=BJ)
        except ValueError:
            return None
        visible=declared.strftime('%Y-%m-%d %H:%M')
        if visible[:10]==expected and visible in page.text[:1500]:
            return declared.isoformat()
        return None
    return first


def gate(source,page,url,day,parent=None,feed=None):
    """Return a verified projection or a specific reason to hold. No paid translation."""
    title=clean(page.title)
    first=source_publication_date(source,page,url,feed)
    if not title or not first:return None,'missing-title-or-official-publication-date'
    age=(day-date.fromisoformat(first[:10])).days
    if not 0<=age<14:return None,'outside-window'
    doc=None; sector=None; countries=None; effective=None; lifecycle=None
    key=None;family=parent
    if source.get('rights')=='reference-only':
        hint='leader' if source['id']=='xinhua-leaders' else 'business'
        return {'originalTitle':title,'source':url,'published':first,'category':hint},'source-rights-or-bilingual-review'
    if not source.get('license'):
        return None,'source-licensing-evidence-missing'
    if source['id']=='ons':
        if re.search(r'\btime series\b',title,re.I):return None,'associated-data-set'
        profiles=[
          (r'UK trade: '+MONTH,['英国货物和服务贸易统计','Trade in goods and services']),
          (r'GDP monthly estimate, UK: '+MONTH,['英国国内生产总值月度估计','Monthly GDP estimate']),
          (r'Consumer price inflation, UK: '+MONTH,['英国消费价格通胀统计','Consumer price inflation']),
          (r'Producer price inflation, UK: '+MONTH,['英国生产者价格通胀统计','Producer price inflation']),
          (r'Labour market overview, UK: '+MONTH,['英国劳动力市场概览','Labour market overview']),
        ]
        for pattern,labels in profiles:
            m=re.fullmatch(pattern,title,re.I)
            if m:
                month=MONTHS.index(m[1].title())+1
                category='business'; lifecycle='announced'
                zh=f'{m[2]}年{month}月{labels[0]}'
                summary=[f'英国国家统计局发布{m[2]}年{month}月的{labels[0].removeprefix("英国")}。',f'The ONS released {labels[1].lower()} for {m[1]} {m[2]}.']
                key=f'ons-{norm(labels[1]).replace(" ","-")}-{m[2]}-{month:02}'
                break
        else:return None,'unsupported-statistical-headline'
    elif source['id']=='uk-tariff':
        number=re.search(r'\(Tariff notice (\d{1,3})\)$',title,re.I)
        if not number:return None,'not-a-numbered-classification-notice'
        if not re.search(r'(?:classification|classif(?:y|ied)|commodity code|heading|subheading)',page.text,re.I):
            return None,'classification-not-corroborated'
        category='policy';lifecycle='announced'
        zh=f'英国发布第 {number[1]} 号海关商品归类指引'
        summary=['英国海关商品归类指引。适用品名按官方原文列示，归类号与适用条件以原文为准。',
                 'UK customs classification guidance for the products named in the official title. The source specifies the classification and conditions.']
        key=f'govuk-tariff-notice-{first[:4]}-{number[1]}'
    elif source['id']=='uk-remedies':
        if re.search(r'\bexpired\b|revocation',title,re.I):return None,'expired-not-current-alert'
        if re.search(r'\bproposed\b|consultation|initiation|intention',title,re.I):return None,'proposal-or-investigation-review'
        m=re.fullmatch(r'Trade remedies notice (20\d{2}/\d+): registration of imports of (.+?) (?:originating )?from (.+)',title,re.I)
        if not m:return None,'legal-stage-or-product-scope-review'
        doc=DOC.search(m[1]);sector=m[2]
        countries=re.split(r',\s*|\s+and\s+',m[3].rstrip('.'))
        if not all(c in COUNTRIES for c in countries):
            return None,'origin-translation-evidence-missing'
        if not re.search(r'\bongoing investigation\b',page.text,re.I) or not re.search(r'\bdefinitive remedy\b',page.text,re.I):
            return None,'insufficient-operative-text'
        mdate=re.search(r'\b(?:registration of the goods applies, from|will begin registering the goods on) ('+DAY+r')\b',page.text,re.I)
        effective=published(mdate[1]) if mdate else None
        if not effective:return None,'registration-commencement-unverified'
        origins='、'.join(COUNTRIES[c] for c in countries)
        zh=f'英国公布对原产于{origins}的特定商品的进口登记安排（{doc[0]}）'
        category='policy';lifecycle='registration'
        summary=[f'公告所列商品登记自 {effective} 起适用，原产地为{origins}。登记公告未设定最终反倾销税。调查结案后的状态需另查。',
                 f'Registration from {effective} applies to the goods and origins specified in the notice. The notice does not set a definitive anti-dumping duty. Check later case status separately.']
        key=event_key(title,url,category,doc)
    elif source['id']=='eu-trade':
        legal_links=[u for u,label in page.links if urlsplit(u).netloc=='eur-lex.europa.eu' and 'definitive' in label.casefold()]
        if legal_links and re.search(r'countervailing dut|anti-dumping dut',page.text,re.I):
            return {'category':'alert','evidenceLinks':legal_links},'operative-law-needs-independent-verification'
        if re.search(r'proposal|proposes|consultation',title,re.I):
            return {'category':'policy'},'proposal-awaiting-bilingual-verification'
        review=re.fullmatch(r'WTO (?:examines|reviews) (?:the )?EU trade policy and practices',title,re.I)
        if not review or 'trade policy review' not in page.text.casefold():
            return {'category':'business'},'bilingual-or-policy-scope-review'
        category='policy';lifecycle='announced'
        zh='世贸组织审议欧盟贸易政策与做法'
        summary=['欧盟委员会发布了世贸组织审议欧盟贸易政策及做法的消息。具体讨论议题见官方原文。',
                 'The European Commission reported on the WTO review of the EU’s trade policy and practices. See the official article for the topics discussed.']
    elif source['id']=='ssb-statistics':
        series=NORWAY_SERIES.get(norm(title))
        if not series:return None,'unsupported-statistical-headline'
        category='business';lifecycle='announced'
        zh=f'挪威统计局更新{series}'
        summary=[f'挪威统计局于 {first[:10]} 更新{series}，统计口径及数据见原文。',
                 f'Statistics Norway updated its {title.lower()} on {first[:10]}. See the official release for the series and definitions.']
    elif source['id']=='nbs-statistics':
        match=NBS_SERIES.fullmatch(title)
        series=CHINA_SERIES.get(norm(match[1])) if match else None
        if not series:return None,'unsupported-statistical-headline'
        month=MONTHS.index(match[2].title())+1
        category='business';lifecycle='announced'
        zh=f'中国国家统计局发布{match[3]}年{month}月{series}'
        summary=[f'国家统计局发布中国{match[3]}年{month}月{series}，数据和口径见官方原文。',
                 f'The National Bureau of Statistics of China released {match[1].lower()} for {match[2]} {match[3]}. See the official release for the figures and definitions.']
    elif source['id']=='fcdo':
        match=re.fullmatch(r"The (.+?) WTO Trade Policy Review: UK Statement - "+MONTH,title)
        places={'European Union’s':'欧盟','European Union\'s':'欧盟','China’s':'中国','China\'s':'中国'}
        # This profile matches a type of statement, never a person or fixed item URL.
        if (not match or match[1] not in places or not re.search(r'Permanent Representative to the WTO',page.text,re.I)):
            return {'originalTitle':title,'source':url,'published':first,'category':'diplomat'},'role-or-bilingual-review'
        zh=f'英国常驻代表在世贸组织{places[match[1]]}贸易政策审议中发表声明'
        category='diplomat';lifecycle='announced'
        summary=['英国官方公布驻世贸组织代表的贸易政策审议声明。声明内容见原文。',
                 'The UK published its representative’s statement in a WTO Trade Policy Review. See the official transcript for the positions expressed.']
    else:
        return {'originalTitle':title,'source':url,'published':first,'category':'business'},'bilingual-or-policy-scope-review'
    result=dict(id=key or event_key(title,url,category,doc),sourceId=source['id'],source=url,index=source['index'],
         title=[zh,title],summary=summary,originalTitle=title,published=first,found=isotime(),category=category,
         issuer=source['label'],region=source['scope'],lifecycle=lifecycle,effective=effective,origins=countries,
         productOriginal=sector,notice=doc[0] if doc else None,family=family,terms=source['license'],
         issueStage=('registration' if lifecycle=='registration' else 'announced'),
         dateEvidence='official-feed-and-original' if feed else 'official-original',
         kind='updating-statistical-series' if source['id']=='ssb-statistics' else 'release')
    return result,'eligible'


TOPICS={
'trade-remedy':r'\b(?:anti-dumping|trade remed(?:y|ies)|countervailing|safeguard measure)\b',
'tariff':r'\b(?:tariff|customs duty|import duty)\b',
'investment-access':r'\b(?:foreign investment|investment screening|national security and investment|acquisition)\b',
'import-export-control':r'\b(?:export control|import restrictions?|export restrictions?|export licence)\b',
'payments-fx':r'\b(?:foreign exchange|remittances?|payment services|cross-border payments)\b',
'supply-chain':r'\b(?:supply chain|supply disruption|shortage)\b',
}


def indicators(value):
    hits=[name for name,rex in TOPICS.items() if re.search(rex,value,re.I)]
    if re.search(r'\b(?:expired|revocation)\b',value,re.I): stage='expired'
    elif re.search(r'\b(?:proposal|proposed|consultation|call for input)\b',value,re.I):stage='planned'
    elif re.search(r'\b(?:to investigate|initiation of investigation)\b',value,re.I):stage='investigation'
    else:stage='review'
    return dict(topics=hits,observedStage=stage)


def member(source,url):
    path=urlsplit(url).path
    return any(path.startswith(p) for p in source['paths'])


def identity_title(name):
    return norm(re.sub(r'\((?:updated|revised)\)$','',name,flags=re.I))


class Harvest:
    def __init__(self,network,day,checkpoint=None):
        self.net=network;self.day=day
        self.log=[];self.rows=[];self.pending=[];self.source_state={}
        self.resume=(checkpoint or {}).get('verified',{})
        self.verified={}
        self.attempt_failure=False

    def add_links(self,source,base,items):
        seen=set(); output=[]
        for entry in items:
            try:url=clean_url(urljoin(base,entry['url']),source['host'])
            except ReadError:continue
            title=entry['title']
            if not title or url in seen or not member(source,url):continue
            hint=entry.get('hint')
            if hint and (self.day-date.fromisoformat(hint[:10])).days>=14:continue
            if source['id']=='uk-tariff' and not re.search(r'Tariff notice \d{1,3}',title,re.I):continue
            if source['id']=='ons' and ('time series' in title.lower() or not re.search(r'UK trade|monthly estimate|price inflation|labour market',title,re.I)):continue
            if source['id']=='mofcom' and not re.search(r'/art/20\d{2}/',urlsplit(url).path):continue
            if source['id']=='uk-remedies' and ('(expired)' in title.lower() or not re.search('trade remedies notice',title,re.I)):continue
            if source['id']=='nbs-statistics':
                title=re.sub(r'^\d+\.\s*','',title)
                if not re.fullmatch(r'/english/PressRelease/20\d{4}/t20\d{6}_\d+\.html',urlsplit(url).path):continue
                m=NBS_SERIES.fullmatch(title)
                if not m or norm(m[1]) not in CHINA_SERIES:continue
            if source['id']=='ssb-statistics' and norm(title) not in NORWAY_SERIES:continue
            if source['id']=='xinhua-leaders' and not re.search(r'/20\d{6}/[^/]+/[^/]+\.html$',urlsplit(url).path):continue
            if source['id'] in {'fcdo','dbt'} and not re.search(r'WTO|trade|investment|visit|cooperation|tariff|export',title,re.I):continue
            output.append((url,title))
            seen.add(url)
        return output

    def collect(self):
        for source in SOURCES:
            name=source['id']; count=self.net.count
            self.net.lane='policy' if name in {'uk-tariff','uk-remedies'} else 'general'
            status={'required':source['required'],'index':source['index'],'status':'complete',
                    'scope':source['scope'],'discovered':0,'checked':0,'accepted':0}
            self.source_state[name]=status
            try:
                body,base=self.net.request(source['index'],source['host'])
                raw_links=get_links(body,source['adapter'],source.get('allowEmpty',False))
                hints={}
                for entry in raw_links:
                    if entry.get('hint'):
                        try: hints[clean_url(urljoin(base,entry['url']),source['host'])]=entry['hint']
                        except ReadError: pass
                if source['required'] and not raw_links and not source.get('allowEmpty'):
                    raise ReadError('required index structure not recognized')
                links=self.add_links(source,base,raw_links)
                status['discovered']=len(links)
                cap=4 if source['required'] else (3 if name=='eu-trade' else 1)
                if name in {'uk-remedies','nbs-statistics','ssb-statistics','eu-trade'}:cap=2
                for url,label in links[:cap]:
                    try:
                        if name=='uk-remedies':
                            document,link=self.net.request(url,source['host'])
                            parent=Page(document)
                            leaf=[(x,y) for x,y in self.add_links(source,link,[dict(url=x,title=y) for x,y in parent.links])
                                  if x.startswith(url+'/') and re.search(r'notice \d{4}/\d+',y,re.I)]
                            if not leaf:
                                self.decision(source,url,label,'no-linked-legal-document');continue
                            for target,t in leaf[:3]:
                                self.check(source,target,t,url)
                            status['checked']+=len(leaf[:3])
                        else:
                            self.check(source,url,label,None,hints.get(url));status['checked']+=1
                    except Budget:
                        raise
                    except (ReadError,ValueError,ET.ParseError) as error:
                        status['itemErrors']=status.get('itemErrors',0)+1
                        self.decision(source,url,label,'single-document-error',reason=str(error))
                # Bounded discovery is considered complete for observed sources, not exhaustive.
                if status.get('itemErrors') and (source['required'] or status['checked']==0) and links:
                    status['status']='incomplete'
                status['accepted']=sum(r['sourceId']==name for r in self.rows)
                status['notInspected']=max(0,len(links)-cap)
            except Budget as error:
                status.update(status='budget',reason=str(error))
            except (ReadError,ValueError,ET.ParseError) as error:
                status.update(status='incomplete',reason=str(error))
            status['requests']=self.net.count-count
        return self.rows

    def check(self,source,url,label,parent,hint=None):
        current=self.resume.get(url)
        if current and current.get('sourceId')==source['id'] and current['expiresDay']==self.day.isoformat() and current['case']==label:
            self.verified[url]=current
            if current['row']:self.rows.append(current['row'])
            self.decision(source,url,label,'resumed-verified-document')
            return
        raw,final=self.net.request(url,source['host'])
        if not member(source,final):raise ReadError('detail redirected outside approved route')
        page=Page(raw)
        row,result=gate(source,page,final,self.day,parent,hint)
        if result=='eligible' and identity_title(label)!=identity_title(page.title):
            row,result=None,'index-and-original-title-mismatch'
        if (source['id'] in {'eu-trade','ssb-statistics','nbs-statistics'} and
                result in {'missing-title-or-official-publication-date','index-and-original-title-mismatch'}):
            raise ReadError(result)
        verified_date=source_publication_date(source,page,final,hint)
        self.decision(source,final,label,result,originalTitle=page.title,published=verified_date,feedDate=hint,**indicators(page.title))
        if result=='eligible':
            self.rows.append(row)
        elif result not in {'outside-window','associated-data-set','expired-not-current-alert'}:
            self.pending.append(dict(url=final,sourceId=source['id'],originalTitle=page.title,
                published=verified_date,reason=result,**indicators(page.title),
                category=(row or {}).get('category'),evidenceLinks=(row or {}).get('evidenceLinks',[])))
        self.verified[url]={'row':row if result=='eligible' else None,'expiresDay':self.day.isoformat(),
                            'case':label,'sourceId':source['id']}

    def decision(self,source,url,label,kind,**detail):
        self.log.append(dict(sourceId=source['id'],index=source['index'],url=url,listingTitle=label,decision=kind,**detail))


def combine(history, discovered):
    byid={r['id']:r for r in history}
    urls={r['source']:r['id'] for r in history}
    fingerprints={(r['sourceId'],r['published'][:10],identity_title(r['originalTitle'])):r['id'] for r in history}
    added=[];revised=[];duplicates=[]
    for row in sorted(discovered,key=lambda x:(x['published'],x['category']=='alert'),reverse=True):
        f=(row['sourceId'],row['published'][:10],identity_title(row['originalTitle']))
        key=byid.get(row['id'],{}).get('id') or urls.get(row['source']) or fingerprints.get(f) or row['id']
        old=byid.get(key)
        if old:
            watch=('originalTitle','lifecycle','effective','origins','productOriginal','notice','category')
            if row.get('kind')=='updating-statistical-series':watch+=('published',)
            if not any(old.get(k)!=row.get(k) for k in watch):
                duplicates.append({'id':key,'source':row['source']});continue
            if row['published']<old['published']:
                duplicates.append({'id':key,'source':row['source'],'reason':'older-revision'});continue
            row={**row,'id':key,'firstFound':old['firstFound'],
                 'revisions':old.get('revisions',[])+[{k:old.get(k) for k in ('source','published','lifecycle','effective','notice')}]}
            revised.append(key)
        else:
            row={**row,'firstFound':row['found'],'revisions':[]};added.append(key)
        byid[key]=row;urls[row['source']]=key;fingerprints[f]=key
    return sorted(byid.values(),key=lambda r:(r['published'],r['id']),reverse=True),added,revised,duplicates

