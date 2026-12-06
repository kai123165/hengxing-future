import json, sqlite3, threading, uuid
from datetime import datetime, timezone
from pathlib import Path


def uid(): return uuid.uuid4().hex

def now(): return datetime.now(timezone.utc).isoformat()

def encode(value): return json.dumps(value, ensure_ascii=False, default=str)

class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db=sqlite3.connect(path, check_same_thread=False)
        self.lock=threading.RLock()
        self.db.row_factory=sqlite3.Row
        self.db.executescript('''PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;
        CREATE TABLE IF NOT EXISTS records(kind TEXT, id TEXT, data TEXT, PRIMARY KEY(kind,id));
        CREATE TABLE IF NOT EXISTS events(run_id TEXT, sequence INTEGER, data TEXT, PRIMARY KEY(run_id,sequence));
        PRAGMA user_version=1;''')
    def get(self, kind, id):
        with self.lock:
            row=self.db.execute('SELECT data FROM records WHERE kind=? AND id=?',(kind,id)).fetchone()
            if row is None: raise KeyError(id)
            return json.loads(row[0])
    def list(self, kind):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute('SELECT data FROM records WHERE kind=? ORDER BY rowid DESC',(kind,))]
    def roadbook_summaries(self, plan_ids):
        if not plan_ids:
            return {}
        with self.lock:
            rows = self.db.execute("""
                SELECT id, json_extract(data, '$.plan.requirements.origin') AS origin,
                       json_extract(data, '$.plan.requirements.destination') AS destination,
                       json_extract(data, '$.plan.requirements.destination_location.city') AS city,
                       json_extract(data, '$.plan.requirements.departure') AS departure,
                       json_extract(data, '$.plan.requirements.returning') AS return_date,
                       json_extract(data, '$.plan.requirements.transport_mode') AS transport_mode,
                       json_extract(data, '$.status') AS status
                FROM records WHERE kind='plans' AND id IN (SELECT value FROM json_each(?))
            """, (encode(list(plan_ids)),))
            return {row['id']: dict(row) for row in rows}
    def put(self, kind, value):
        with self.lock, self.db:
            self.db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)',(kind,value['id'],encode(value)))
        return value
    def delete(self, kind, id):
        with self.lock, self.db:
            self.db.execute('DELETE FROM records WHERE kind=? AND id=?',(kind,id))
    def session_records(self,session_id):
        with self.lock:
            records=[(r['kind'],r['id'],json.loads(r['data'])) for r in self.db.execute('SELECT kind,id,data FROM records')]
            run_ids={id for kind,id,data in records if kind=='runs' and data.get('session_id')==session_id}
            owned=[(kind,id) for kind,id,data in records if (kind=='sessions' and id==session_id) or data.get('session_id')==session_id or data.get('run_id') in run_ids or (kind in ('tasks','task_attempts') and any(id.startswith(r+':') for r in run_ids))]
            threads=[id for kind,id in owned if kind=='task_attempts']
            return run_ids,owned,threads
    def delete_session(self,session_id):
        with self.lock:
            self.get('sessions',session_id)
            run_ids,owned,threads=self.session_records(session_id)
            with self.db:
                self.db.executemany('DELETE FROM events WHERE run_id=?',[(id,) for id in run_ids])
                self.db.executemany('DELETE FROM records WHERE kind=? AND id=?',owned)
            return threads
    def events(self, run, after=0):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute('SELECT data FROM events WHERE run_id=? AND sequence>? ORDER BY sequence',(run,after))]
    def emit(self, run_id, event_type, node, status, summary, **payload):
        with self.lock:
            run=self.get('runs',run_id)
            run.update(payload.pop('run_patch',{}))
            sequence=self.db.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM events WHERE run_id=?',(run_id,)).fetchone()[0]
            event=dict(schema_version=1,event_id=f'{run_id}:{sequence}',sequence=sequence,session_id=run['session_id'],run_id=run_id,event_type=event_type,timestamp=now(),node=node,agent_id=node,status=status,summary=summary,run_status=run['status'],requirement_version=(run.get('requirements') or run.get('query') or {}).get('version',1),dag_revision=1,**payload)
            run['last_sequence']=sequence
            with self.db:
                self.db.execute('INSERT INTO events VALUES (?,?,?)',(run_id,sequence,encode(event)))
                self.db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)',('runs',run_id,encode(run)))
            return event
    def message(self, session, role, text, **extra):
        with self.lock:
            s=self.get('sessions',session)
            m=dict(id=uid(),role=role,text=text,created_at=now(),**extra)
            s['messages'].append(m)
            if role=='user' and s['title']=='新的旅行对话': s['title']=text[:30]
            self.put('sessions',s)
            return m
