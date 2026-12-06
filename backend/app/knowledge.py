"""Offline city retrieval: identity-filtered Chinese bigram FTS and extractive augmentation."""
import hashlib
import os
import re
import sqlite3
import logging
import json
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_SOURCE=Path(__file__).resolve().parents[1]/'knowledge'/'cities.md'
SHORT_NAMES={
    '延边朝鲜族自治州':'延边','恩施土家族苗族自治州':'恩施','湘西土家族苗族自治州':'湘西',
    '阿坝藏族羌族自治州':'阿坝','甘孜藏族自治州':'甘孜','凉山彝族自治州':'凉山',
    '黔西南布依族苗族自治州':'黔西南','黔东南苗族侗族自治州':'黔东南','黔南布依族苗族自治州':'黔南',
    '楚雄彝族自治州':'楚雄','红河哈尼族彝族自治州':'红河','文山壮族苗族自治州':'文山',
    '西双版纳傣族自治州':'西双版纳','大理白族自治州':'大理','德宏傣族景颇族自治州':'德宏',
    '怒江傈僳族自治州':'怒江','迪庆藏族自治州':'迪庆','临夏回族自治州':'临夏','甘南藏族自治州':'甘南',
    '海北藏族自治州':'海北','黄南藏族自治州':'黄南','海南藏族自治州':'海南州',
    '果洛藏族自治州':'果洛','玉树藏族自治州':'玉树','海西蒙古族藏族自治州':'海西',
    '昌吉回族自治州':'昌吉','博尔塔拉蒙古自治州':'博州','巴音郭楞蒙古自治州':'巴州',
    '克孜勒苏柯尔克孜自治州':'克州','伊犁哈萨克自治州':'伊犁'}
EXTRA_ALIASES={'青岛':['青岛市','黄岛','崂山'],'厦门':['厦门市','鼓浪屿'],'大兴安岭地区':['大兴安岭','漠河'],
    '台北':['臺北'],'台中':['臺中'],'台南':['臺南'],'台东':['臺東'],'海南藏族自治州':['青海海南州'],
    '神农架':['神农架林区']}


def tokens(text):
    chars=re.findall(r'[\u3400-\u9fffA-Za-z0-9]',text)
    return ' '.join(a+b for a,b in zip(chars,chars[1:]))


def records_from_text(text):
    province=''; result=[]
    for number,line in enumerate(text.splitlines(),1):
        if line.startswith('## '): province=line[3:].strip()
        elif province and '|' in line and not line.startswith('#'):
            city,intro=map(str.strip,line.split('|',1))
            if not province or not city or not intro: raise ValueError(f'Invalid city record at line {number}')
            aliases={city,city+'市'} if not city.endswith(('自治州','地区','盟')) else {city}
            if city in SHORT_NAMES: aliases.add(SHORT_NAMES[city])
            if city.endswith('地区'): aliases.add(city[:-2])
            aliases.update(EXTRA_ALIASES.get(city,[]))
            if city in ('香港','澳门'): aliases.add(city+'特别行政区')
            result.append({'id':province+':'+city,'province':province,'city':city,'intro':intro,'aliases':sorted(aliases),'tags':[],'practical':''})
    if len({r['id'] for r in result})!=len(result): raise ValueError('Duplicate city records')
    return result


def index_path():
    return Path(os.getenv('TRAVEL_DATA_DIR',Path(__file__).resolve().parents[1]/'data'))/'city_knowledge.sqlite3'


def managed_records(source=None):
    path=Path(source or os.getenv('CITY_KNOWLEDGE_FILE') or DEFAULT_SOURCE)
    records={r['id']:{**r,'custom':False} for r in records_from_text(path.read_text(encoding='utf-8'))}
    if source is None:
        index=index_path();index.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(index,timeout=5) as db:
            db.execute('CREATE TABLE IF NOT EXISTS city_customizations(id TEXT PRIMARY KEY,data TEXT)')
            for key,data in db.execute('SELECT id,data FROM city_customizations'):
                item=json.loads(data)
                if item.get('deleted'):records.pop(key,None)
                else:records[key]={**item,'tags':item.get('tags') or [],'practical':item.get('practical') or '','custom':True}
    return list(records.values())


def save_record(record):
    path=index_path();path.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path,timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS city_customizations(id TEXT PRIMARY KEY,data TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS knowledge_gaps(query TEXT PRIMARY KEY,hits INTEGER NOT NULL DEFAULT 0,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO city_customizations VALUES (?,?)',(record['id'],json.dumps(record,ensure_ascii=False)))
        if record.get('city'):
            db.execute('DELETE FROM knowledge_gaps WHERE query LIKE ?',('%'+record['city']+'%',))
    return record


def record_gap(destination):
    """Remember destinations the local index could not answer, without blocking the plan."""
    query=re.sub(r'\s+','',destination or '')[:120]
    if not query:return
    try:
        if query in {r['province'] for r in managed_records()}:return
    except (OSError,ValueError,sqlite3.Error):pass
    stamp=datetime.now(timezone.utc).isoformat()
    path=index_path();path.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path,timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS knowledge_gaps(query TEXT PRIMARY KEY,hits INTEGER NOT NULL DEFAULT 0,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL)')
        db.execute('''INSERT INTO knowledge_gaps(query,hits,first_seen,last_seen) VALUES(?,1,?,?)
            ON CONFLICT(query) DO UPDATE SET hits=hits+1,last_seen=excluded.last_seen''',(query,stamp,stamp))


def list_gaps(limit=20):
    try:
        with sqlite3.connect(index_path(),timeout=5) as db:
            db.execute('CREATE TABLE IF NOT EXISTS knowledge_gaps(query TEXT PRIMARY KEY,hits INTEGER NOT NULL DEFAULT 0,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL)')
            rows=db.execute('SELECT query,hits,first_seen,last_seen FROM knowledge_gaps ORDER BY hits DESC,last_seen DESC LIMIT ?',(limit,)).fetchall()
    except sqlite3.Error:
        return []
    return [dict(query=query,hits=hits,first_seen=first,last_seen=last) for query,hits,first,last in rows]


def retrieve(destination, source=None, index=None):
    source=Path(source or os.getenv('CITY_KNOWLEDGE_FILE') or DEFAULT_SOURCE)
    # Custom changes participate in the digest so the next retrieval sees edits.
    records=managed_records(None if source==Path(os.getenv('CITY_KNOWLEDGE_FILE') or DEFAULT_SOURCE) else source)
    content=json.dumps(records,ensure_ascii=False,sort_keys=True)
    digest=hashlib.sha256(content.encode()).hexdigest()
    text=re.sub(r'\s+','',destination)
    # A province alone must not accidentally resolve to its namesake prefecture.
    if text in {r['province'] for r in records} and not any(text in r['aliases'] for r in records): return []
    matches=[(max((len(a) for a in r['aliases'] if a in text),default=0),r) for r in records]
    matches=[(n,r) for n,r in matches if n]
    if not matches: return []
    # Prefer an explicit full name when city names overlap; keep separate destinations.
    matches.sort(key=lambda pair:-pair[0])
    selected=[]; occupied=set()
    for _,r in matches:
        alias=max((a for a in r['aliases'] if a in text),key=len)
        start=text.index(alias); span=set(range(start,start+len(alias)))
        if not span & occupied:
            selected.append(r); occupied.update(span)
        if len(selected)==3: break
    path=Path(index or Path(os.getenv('TRAVEL_DATA_DIR',Path(__file__).resolve().parents[1]/'data'))/'city_knowledge.sqlite3')
    path.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(path,timeout=5) as db:
        db.execute('CREATE TABLE IF NOT EXISTS knowledge_meta(digest TEXT)')
        db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS city_chunks USING fts5(record_id UNINDEXED, body, tokenize="unicode61")')
        old=db.execute('SELECT digest FROM knowledge_meta').fetchone()
        if not old or old[0]!=digest:
            db.execute('DELETE FROM city_chunks'); db.execute('DELETE FROM knowledge_meta')
            db.executemany('INSERT INTO city_chunks(record_id,body) VALUES (?,?)',[(r['id'],tokens(' '.join([r['city'],r['intro'],*r.get('tags',[]),r.get('practical','')]))) for r in records])
            db.execute('INSERT INTO knowledge_meta VALUES (?)',(digest,))
        term=' OR '.join('"'+t+'"' for t in dict.fromkeys(tokens(text).split()))
        if term:
            ranked=[r[0] for r in db.execute('SELECT record_id FROM city_chunks WHERE body MATCH ? ORDER BY bm25(city_chunks)',(term,))]
            selected.sort(key=lambda r:ranked.index(r['id']) if r['id'] in ranked else len(ranked))
    return [{**r,'source_file':str(index_path() if r.get('custom') else source),'source_revision':digest,'retrieval':'city_identity+fts5_bigrams'} for r in selected]


def city_introduction(destination):
    try: records=retrieve(destination)
    except (OSError,ValueError,sqlite3.Error):
        logging.getLogger(__name__).warning('City knowledge unavailable; keeping the generated report',exc_info=True)
        return {'text':'','records':[]}
    # Extract the curated paragraph directly; never generate unsupported city stories.
    text=''.join(f'\n\n### 城市小记 · {r["city"]}\n\n{r["intro"]}' for r in records)
    return {'text':text,'records':records}


def knowledge_evidence(destination):
    """Turn the local curated index into a schedulable evidence record."""
    from .contracts import Evidence
    from .store import now, uid
    records=[];error=False
    try:
        records=[{key:item.get(key,[] if key=='tags' else '') for key in ('id','province','city','intro','tags','practical','source_revision')} for item in retrieve(destination)]
    except (OSError,ValueError,sqlite3.Error):
        error=True
        logging.getLogger(__name__).warning('Local city knowledge unavailable',exc_info=True)
    missing=['本地静态城市资料，不代表实时开放、价格、天气或库存；缺失内容不补写']
    if error:missing.insert(0,'本地知识库读取失败，保留未知')
    elif not records:
        missing.insert(0,'本地知识库未收录该目的地')
        try:record_gap(destination)
        except sqlite3.Error:logging.getLogger(__name__).warning('Could not record knowledge gap',exc_info=True)
    return Evidence(id=uid(),source_type='real',provider='local-knowledge',queried_at=now(),
        values={'knowledge':{'query':destination,'records':records}},missing=missing)
