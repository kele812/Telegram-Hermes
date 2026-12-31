import os,time,sqlite3,json,threading,queue,logging,socketserver,secrets
from contextlib import contextmanager
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import requests,yaml,dotenv
from urllib.parse import urlsplit
home=Path('/home/hermes/.hermes')
root=Path(os.getenv('MAI_DATA','/var/lib/maimai'))
daily=int(os.getenv('DAILY',30))
total=int(os.getenv('TOTAL',300))
enabled=os.getenv('PUBLIC')=='yes'
jobs=queue.Queue(24)
locks=[threading.Lock() for _ in range(128)]
memory={}
nonce=secrets.token_urlsafe(32)
origin='http://127.0.0.1:9135'
@contextmanager
def db():
    c=sqlite3.connect(root/'people.db',timeout=10)
    c.row_factory=sqlite3.Row
    try:
        with c: yield c
    finally:c.close()
def init():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS people(id INTEGER PRIMARY KEY,name TEXT,handle TEXT,first INTEGER,last INTEGER,n INTEGER DEFAULT 0,blocked INTEGER DEFAULT 0,epoch INTEGER DEFAULT 0,day INTEGER DEFAULT 0,used INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS by_day ON people(day);
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS seen(id INTEGER PRIMARY KEY,ts INTEGER);
        """)
        c.execute("INSERT OR IGNORE INTO people(id,name,handle,first,last) VALUES(?, '管理员','',?,?)",(owner,int(time.time()),0))
def settings(c):
    r=c.execute('SELECT body FROM settings WHERE id=1').fetchone()
    if r:return json.loads(r[0])
    return dict(daily=daily,total=total,model=model,
        personal='你今天的 {limit} 次提问额度已用完，北京时间明天 0 点恢复。',
        shared='麦麦今天的访客总额度已用完，北京时间明天 0 点恢复。')
def save_settings(o):
    if set(o)!={'daily','total','model','personal','shared'}:raise ValueError()
    for k in ('daily','total'):
        if type(o[k])!=int or not 0<=o[k]<=1000000:raise ValueError()
    for k in ('personal','shared'):
        if not isinstance(o[k],str) or not 1<=len(o[k].strip())<=300:raise ValueError()
        o[k]=o[k].strip()
    if o['model'] not in models:raise ValueError()
    with db() as c:
        c.execute('INSERT OR REPLACE INTO settings VALUES(1,?)',(json.dumps(o,ensure_ascii=False),))
def block(uid,value):
    if uid==owner:return False
    with db() as c:
        ok=c.execute('UPDATE people SET blocked=?, epoch=epoch+1 WHERE id=?',(int(value),uid)).rowcount
    memory.pop(uid,None)
    return bool(ok)
def permitted(uid,epoch):
    with db() as c:
        return bool(c.execute('SELECT 1 FROM people WHERE id=? AND blocked=0 AND epoch=?',(uid,epoch)).fetchone())
def route(update):
    msg=update.get('message') or {}
    user=msg.get('from') or {}
    chat=msg.get('chat') or {}
    uid=user.get('id')
    if not msg:
        cb=update.get('callback_query',{})
        return cb.get('from',{}).get('id')==owner and cb.get('message',{}).get('chat',{}).get('id')==owner
    if not uid or user.get('is_bot') or chat.get('type')!='private' or chat.get('id')!=uid:return False
    now=int(time.time())
    day=(now+28800)//86400
    name=' '.join(user.get(k,'') for k in ('first_name','last_name')).strip()[:160]
    text=(msg.get('text') or '').strip()
    cmd=(text.split() or [''])[0].split('@')[0].lower()
    reset=cmd in ('/start','/new')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM seen WHERE ts<?',(now-172800,))
        if not c.execute('INSERT OR IGNORE INTO seen VALUES(?,?)',(update['update_id'],now)).rowcount:return uid==owner
        c.execute("""INSERT INTO people(id,name,handle,first,last,n) VALUES(?,?,?,?,?,1)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name,handle=excluded.handle,last=excluded.last,n=n+1""",(uid,name,user.get('username',''),now,now))
        if uid==owner:return True
        row=c.execute('SELECT * FROM people WHERE id=?',(uid,)).fetchone()
        if row['blocked'] or not enabled:return False
        epoch=row['epoch']
        cfg=settings(c)
        reply=None
        if reset:
            c.execute('UPDATE people SET epoch=epoch+1 WHERE id=?',(uid,))
            epoch+=1
            memory.pop(uid,None)
            reply='你好，我是麦麦。已开启新对话，请直接发文字提问。问题会交给第三方 AI 服务处理，请勿发送敏感信息。'
        elif not text or text.startswith('/'):reply='麦麦仅提供文字问答，请直接发问题。'
        elif len(text)>2000:reply='请把问题缩短到 2000 字以内。'
        elif (row['used'] if row['day']==day else 0)>=cfg['daily']:
            reply=cfg['personal'].replace('{limit}',str(cfg['daily']))
        elif c.execute('SELECT coalesce(sum(used),0) FROM people WHERE day=?',(day,)).fetchone()[0]>=cfg['total']:
            reply=cfg['shared'].replace('{limit}',str(cfg['total']))
        elif not jobs.full():
            c.execute('UPDATE people SET used=CASE WHEN day=? THEN used+1 ELSE 1 END,day=? WHERE id=?',(day,day,uid))
        else:return False
    try:jobs.put_nowait((uid,epoch,text,reply,cfg['model']))
    except queue.Full:pass
    return False
def ask(messages,selected):
    r=requests.post(endpoint+'/chat/completions',headers={'Authorization':'Bearer '+key},
        json={'model':selected,'messages':messages,'max_completion_tokens':1024},timeout=(6,70),allow_redirects=False)
    r.raise_for_status()
    answer=r.json()['choices'][0]['message']['content'].strip()
    if not answer:raise ValueError()
    return answer[:3900]
def send(uid,answer):
    r=requests.post(tg+'sendMessage',json={'chat_id':uid,'text':answer,'link_preview_options':{'is_disabled':True}},timeout=12)
    r.raise_for_status()
def process(uid,epoch,text,reply,selected):
    with locks[uid%128]:
        if not permitted(uid,epoch):return
        if reply is None:
            hist=memory.get(uid,(None,0,[]))
            turns=[]
            if hist[0]==epoch and time.time()-hist[1]<1800:
                turns,selected=hist[2],hist[3]
            turns=turns+[{'role':'user','content':text}]
            try:
                reply=ask([{'role':'system','content':'你是麦麦，提供简洁友好的文字问答。跟随用户的语言，默认使用简体中文。你无法操作服务器、管理账号或查看其他会话。'}]+turns,selected)
                if permitted(uid,epoch):memory[uid]=(epoch,time.time(),(turns+[{'role':'assistant','content':reply}])[-6:],selected)
            except Exception as ex:
                logging.warning('model error %s',type(ex).__name__)
                reply='暂时无法回答，请稍后再试。'
        if permitted(uid,epoch):send(uid,reply)
def worker():
    while True:
        try:process(*jobs.get())
        except Exception as ex:logging.warning('delivery error %s',type(ex).__name__)
        finally:jobs.task_done()
class Base(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def response(self,obj,status=200,mime='application/json'):
        buf=obj if isinstance(obj,bytes) else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(buf)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(buf)
class Admin(Base):
    def do_GET(self):
        if self.headers.get('Host')!=origin[7:]:return self.response({},403)
        if self.path=='/':return self.response(Path(__file__).with_name('index.html').read_bytes(),200,'text/html; charset=utf-8')
        if self.path!='/users':return self.response({},404)
        with db() as c:
            cfg=settings(c)
            users=[dict(r) for r in c.execute('SELECT * FROM people ORDER BY last DESC')]
        self.response(dict(users=users,owner=owner,nonce=nonce,enabled=enabled,day=(int(time.time())+28800)//86400,models=models,**cfg))
    def do_POST(self):
        if self.path not in ('/block','/settings') or self.headers.get('Host')!=origin[7:] or self.headers.get('Origin')!=origin or self.headers.get('X-Mai')!=nonce:return self.response({},403)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<8192:raise ValueError()
            o=json.loads(self.rfile.read(n))
            if self.path=='/settings':
                save_settings(o)
                return self.response({'ok':True})
            if type(o['id'])!=int or type(o['blocked'])!=bool:raise ValueError()
            ok=block(o['id'],o['blocked'])
            self.response({'ok':ok},200 if ok else 403)
        except Exception:self.response({},400)
class Relay(Base):
    def do_POST(self):
        if not self.path.startswith('/bot'+token+'/'):return self.response({},403)
        method=self.path.split('/')[-1]
        if not method.isalpha():return self.response({},400)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<=n<=54000000:return self.response({},413)
            body=self.rfile.read(n)
            if method.lower()=='setmycommands':
                return self.response({'ok':True,'result':True})
            r=requests.post(tg+method,data=body,headers={'Content-Type':self.headers.get('Content-Type','')},timeout=(8,85),allow_redirects=False)
            if method.lower()=='getupdates' and r.ok:
                d=r.json()
                for i,u in enumerate(d['result']):
                    if not route(u):d['result'][i]={'update_id':u['update_id']}
                return self.response(d)
            return self.response(r.content,r.status_code)
        except Exception as ex:
            logging.warning('relay error %s',type(ex).__name__)
            self.response({'ok':False,'error_code':502,'description':'temporary service failure'},502)
if __name__=='__main__':
    os.umask(0o077)
    env=dotenv.dotenv_values(home/'.env')
    owner=int(env['TELEGRAM_ALLOWED_USERS'])
    token=env['TELEGRAM_BOT_TOKEN']
    tg='https://api.telegram.org/bot'+token+'/'
    p=yaml.safe_load((home/'config.yaml').read_text())['providers']['storeapi']
    endpoint=p['base_url'].rstrip('/')
    assert urlsplit(endpoint).scheme=='https'
    model=p['model']
    models=list(dict.fromkeys([model,*p.get('models',{})]))
    key=env[p['key_env']]
    init()
    path=Path('/run/maimai/admin.sock')
    path.unlink(missing_ok=True)
    admin=socketserver.ThreadingUnixStreamServer(str(path),Admin)
    threading.Thread(target=admin.serve_forever,daemon=True).start()
    for _ in range(4):threading.Thread(target=worker,daemon=True).start()
    server=ThreadingHTTPServer(('127.0.0.1',9136),Relay)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    while True:
        time.sleep(60)
        for uid,hist in list(memory.items()):
            if time.time()-hist[1]>1800 and memory.get(uid) is hist:memory.pop(uid,None)
