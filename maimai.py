import os,time,sqlite3,json,threading,queue,logging,socketserver,secrets
from contextlib import contextmanager
from pathlib import Path
from auth import Login
from visitor_web import respond
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import requests,yaml,dotenv,socket,ipaddress,re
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
        CREATE TABLE IF NOT EXISTS overrides(uid INTEGER PRIMARY KEY, day INTEGER NOT NULL, cap INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS usage_days(day INTEGER PRIMARY KEY, questions INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS providers(id TEXT PRIMARY KEY,name TEXT UNIQUE,url TEXT,secret TEXT,models TEXT);
        CREATE TABLE IF NOT EXISTS access_gate(id INTEGER PRIMARY KEY, revision INTEGER NOT NULL);
        INSERT OR IGNORE INTO access_gate VALUES(1,0);
        CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS seen(id INTEGER PRIMARY KEY,ts INTEGER);
        """)
        today=(int(time.time())+28800)//86400
        c.execute("INSERT OR IGNORE INTO usage_days SELECT ?,coalesce(sum(used),0) FROM people WHERE day=?",(today,today))
        c.execute("INSERT OR IGNORE INTO people(id,name,handle,first,last) VALUES(?, '管理员','',?,?)",(owner,int(time.time()),0))
welcome='你好，已开启新对话，请直接发文字提问。问题会交给第三方 AI 服务处理，请勿发送敏感信息。'
NEWS_PROMPT="""默认使用简体中文回答，用户指定其他语言时按要求切换。
遇到新闻、最新进展或其他时效性问题时，优先联网搜索并核对原文。优先参考官方机构、原始公告和可靠媒体，重要信息尽量交叉核实。
先概括最新进展，再补充必要背景。区分事件发生时间、报道发布时间和信息截止时间，尽量写出具体日期，避免把旧闻当作新消息。
把已核实事实、当事方说法、未经证实的传闻和个人观点分开。报道有冲突时指出分歧，说明哪些信息仍待确认。
在相关事实旁标注来源编号，并附上实际查阅的原文链接。无法联网或证据不足时明确说明，不编造消息、时间或来源。"""
def settings(c):
    r=c.execute('SELECT body FROM settings WHERE id=1').fetchone()
    if r:return {'system_prompt':NEWS_PROMPT,'search':True,'identity':'','welcome':welcome,'idle':30,'auto_reset':True,'provider':'storeapi',**json.loads(r[0])}
    return dict(system_prompt=NEWS_PROMPT,search=True,identity='',welcome=welcome,idle=30,auto_reset=True,provider="storeapi",daily=daily,total=total,model=model,
        personal='你今天的 {limit} 次提问额度已用完，北京时间明天 0 点恢复。',
        shared='今天的访客总额度已用完，北京时间明天 0 点恢复。')
def public_url(url):
    if not isinstance(url,str) or len(url)>500 or not re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::443)?(?:/[a-zA-Z0-9._~/-]*)?',url):
        raise ValueError()
    host=urlsplit(url).hostname
    addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not addresses or not all(ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError()
    return url.rstrip('/')

def catalog(c):
    base=[dict(id='storeapi',name='StoreAPI',url=endpoint,models=models)]
    for r in c.execute('SELECT id,name,url,models FROM providers ORDER BY rowid'):
        base.append(dict(r,models=json.loads(r['models'])))
    return base

def add_provider(o):
    name=o['name'].strip()
    secret=o['secret'].strip()
    if not 1<=len(name)<=48 or name.casefold()=='storeapi' or not re.fullmatch(r'[!-~]{5,512}',secret):raise ValueError()
    url=public_url(o['url'].strip())
    result=requests.get(url+'/models',headers={'Authorization':'Bearer '+secret},timeout=(5,15),allow_redirects=False)
    if result.status_code!=200:raise ValueError()
    ids=list(dict.fromkeys(x['id'] for x in result.json()['data'] if isinstance(x,dict) and isinstance(x.get('id'),str) and 0<len(x['id'])<=160))[:500]
    if not ids:raise ValueError()
    pid=secrets.token_hex(12)
    with db() as c:
        c.execute('INSERT INTO providers VALUES(?,?,?,?,?)',(pid,name,url,secret,json.dumps(ids)))
    return dict(id=pid,name=name,url=url,models=ids)

def save_settings(o):
    if type(o.get('idle'))!=int or not 1<=o['idle']<=10080 or type(o.get('auto_reset'))!=bool:raise ValueError()
    if not isinstance(o.get('identity'),str) or len(o['identity'])>500:raise ValueError()
    if type(o.get('search'))!=bool:raise ValueError()
    if not isinstance(o.get('system_prompt'),str) or len(o['system_prompt'])>3000:raise ValueError()
    if set(o)!={'system_prompt','search','identity','welcome','idle','auto_reset','provider','daily','total','model','personal','shared'}:raise ValueError()
    for k in ('daily','total'):
        if type(o[k])!=int or not 0<=o[k]<=1000000:raise ValueError()
    for k in ('personal','shared','welcome'):
        if not isinstance(o[k],str) or not 1<=len(o[k].strip())<=300:raise ValueError()
        o[k]=o[k].strip()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        prev=settings(c)
        allowed=next((p['models'] for p in catalog(c) if p['id']==o['provider']),[])
        if o['model'] not in allowed:raise ValueError()
        changed=any(o[k]!=prev[k] for k in ('provider','model','identity'))
        if changed:
            c.execute('UPDATE people SET epoch=epoch+1 WHERE id!=?',(owner,))
            memory.clear()
        c.execute('INSERT OR REPLACE INTO settings VALUES(1,?)',(json.dumps(o,ensure_ascii=False),))
    return changed
def change_quota(o):
    uid,action,amount=o['id'],o['action'],o.get('amount',0)
    day=(int(time.time())+28800)//86400
    if type(uid)!=int or uid==owner or o['day']!=day or action not in ('add','set','reset','clear_today'):raise ValueError()
    if type(amount)!=int or not 0<=amount<=1000000 or (action=='add' and not amount):raise ValueError()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT used,day FROM people WHERE id=?',(uid,)).fetchone()
        if not row:raise ValueError()
        used=row['used'] if row['day']==day else 0
        c.execute('DELETE FROM overrides WHERE day<>?',(day,))
        if action in ('reset','clear_today'):
            if action=='clear_today':
                c.execute('UPDATE people SET used=0,day=? WHERE id=?',(day,uid))
            c.execute('DELETE FROM overrides WHERE uid=?',(uid,))
            return
        current=c.execute('SELECT cap FROM overrides WHERE uid=?',(uid,)).fetchone()
        cap=current[0] if current else settings(c)['daily']
        remaining=amount if action=='set' else max(0,cap-used)+amount
        if remaining>1000000:raise ValueError()
        c.execute('INSERT OR REPLACE INTO overrides VALUES(?,?,?)',(uid,day,used+remaining))

def block(uid,value):
    if uid==owner:return False
    with db() as c:
        ok=c.execute('UPDATE people SET blocked=?, epoch=epoch+1 WHERE id=?',(int(value),uid)).rowcount
    memory.pop(uid,None)
    return bool(ok)
PAUSED='访客问答暂时关闭，请稍后再试。本次不扣除提问次数。'
def gate(c):
    # Even revisions allow guests. A toggle invalidates earlier queued replies.
    return c.execute('SELECT revision FROM access_gate WHERE id=1').fetchone()[0]
def permitted(uid,epoch,revision):
    with db() as c:
        return enabled and gate(c)==revision and bool(c.execute('SELECT 1 FROM people WHERE id=? AND blocked=0 AND epoch=?',(uid,epoch)).fetchone())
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
        override=c.execute('SELECT cap FROM overrides WHERE uid=? AND day=?',(uid,day)).fetchone()
        personal=override[0] if override and cfg['daily'] else cfg['daily']
        reply=None
        revision=gate(c)
        if revision%2:reply=PAUSED
        elif reset:
            c.execute('UPDATE people SET epoch=epoch+1 WHERE id=?',(uid,))
            epoch+=1
            memory.pop(uid,None)
            reply=cfg['welcome']
        elif not text or text.startswith('/'):reply='本机器人仅提供文字问答，请直接发问题。'
        elif len(text)>2000:reply='请把问题缩短到 2000 字以内。'
        elif (row['used'] if row['day']==day else 0)>=personal:
            reply=cfg['personal'].replace('{limit}',str(personal))
        elif c.execute('SELECT coalesce((SELECT questions FROM usage_days WHERE day=?),0)',(day,)).fetchone()[0]>=cfg['total']:
            reply=cfg['shared'].replace('{limit}',str(cfg['total']))
        elif not jobs.full():
            c.execute("INSERT INTO usage_days VALUES(?,1) ON CONFLICT(day) DO UPDATE SET questions=questions+1",(day,))
            c.execute('UPDATE people SET used=CASE WHEN day=? THEN used+1 ELSE 1 END,day=? WHERE id=?',(day,day,uid))
        else:return False
    try:jobs.put_nowait((uid,epoch,text,reply,cfg['model'],cfg['provider'],revision))
    except queue.Full:pass
    return False
def ask(messages,selected,provider):
    if provider=='storeapi':
        url,secret=endpoint,key
    else:
        with db() as c:
            url,secret=c.execute('SELECT url,secret FROM providers WHERE id=?',(provider,)).fetchone()
        url=public_url(url)
    with db() as c:enabled_search=settings(c)['search']
    def complete(turns,tools,force):
        body={'model':selected,'messages':turns,'max_completion_tokens':4096}
        if tools:
            body['tools']=tools
            if force:body['tool_choice']={'type':'function','function':{'name':'web_search'}}
        r=requests.post(url+'/chat/completions',headers={'Authorization':'Bearer '+secret},
            json=body,timeout=(6,90),allow_redirects=False)
        r.raise_for_status()
        return r.json()['choices'][0]['message']
    return respond(messages,complete,enabled_search)[:11600]

def split_reply(text):
    while len(text)>3900:
        pos=text.rfind('\n',1600,3900)
        if pos<0:pos=3900
        yield text[:pos]
        text=text[pos:].lstrip()
    if text:yield text

def send(uid,answer):
    r=requests.post(tg+'sendMessage',json={'chat_id':uid,'text':answer,'link_preview_options':{'is_disabled':True}},timeout=12)
    r.raise_for_status()
def fresh(hist,cfg):
    return not cfg['auto_reset'] or time.time()-hist[1]<60*cfg['idle']
def process(uid,epoch,text,reply,selected,provider,revision):
    with locks[uid%128]:
        if not permitted(uid,epoch,revision):return
        if reply is None:
            hist=memory.get(uid,(None,0,[]))
            turns=[]
            with db() as c:cfg=settings(c)
            if hist[0]==epoch and fresh(hist,cfg):
                turns=hist[2]
            while turns and sum(len(t["content"]) for t in turns)>24000:turns=turns[2:]
            turns=turns+[{'role':'user','content':text}]
            try:
                prompt='提供简洁友好的文字问答。跟随用户的语言，默认使用简体中文。不要自行取名，不透露或猜测模型名称、版本或接口信息。你无法操作服务器或查看其他会话。'
                if cfg['system_prompt'].strip():
                    prompt+='\n每轮回答遵循以下规则：\n'+cfg['system_prompt'].strip()
                if cfg['identity'].strip():
                    prompt+='\n被问及身份时使用以下介绍：'+cfg['identity'].strip()
                reply=ask([{'role':'system','content':prompt}]+turns,selected,provider)
                if permitted(uid,epoch,revision):memory[uid]=(epoch,time.time(),(turns+[{'role':'assistant','content':reply}])[-20:],selected)
            except Exception as ex:
                logging.warning('model error %s',type(ex).__name__)
                reply='暂时无法回答，请稍后再试。'
        for part in split_reply(reply):
            if not permitted(uid,epoch,revision):break
            send(uid,part)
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
        if hasattr(self,'session_cookie'):
            self.send_header('Set-Cookie',self.session_cookie)
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(buf)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(buf)
path_lock=threading.Lock()
class Admin(Base):
    def resolve(self):
        pathfile=root/'admin-path'
        self.prefix=pathfile.read_text().strip() if pathfile.exists() else self.server.prefix
        if self.path=='/' and self.server.private:
            self.send_response(302)
            self.send_header('Location',self.prefix)
            self.end_headers()
            return False
        if self.command=='GET' and self.path==self.prefix.rstrip('/'):
            self.path='/'
            return True
        if not self.path.startswith(self.prefix):
            self.response({},404)
            return False
        self.path='/'+self.path[len(self.prefix):]
        return True
    def valid_host(self):
        host=self.headers.get('Host','')
        if self.server.private:return host==urlsplit(self.server.origin).netloc
        return bool(re.fullmatch(r'[a-zA-Z0-9.-]+(:[0-9]{1,5})?',host))
    def cookie(self):
        return self.headers.get('Cookie','')
    def do_GET(self):
        if not self.valid_host():return self.response({},403)
        if not self.resolve():return
        if self.path=='/':return self.response(Path(__file__).with_name('index.html').read_bytes(),200,'text/html; charset=utf-8')
        if self.path=='/session':
            return self.response(dict(auth=login.authorized(self.cookie()),setup=not login.file.exists(),local=self.server.private))
        if not login.authorized(self.cookie()):return self.response({},401)
        if self.path!='/users':return self.response({},404)
        with db() as c:
            cfg=settings(c)
            today=(int(time.time())+28800)//86400
            guests_open=gate(c)%2==0
            providers=catalog(c)
            trend=dict(c.execute('SELECT day,questions FROM usage_days WHERE day>=?',(today-29,)))
            since=c.execute('SELECT min(day) FROM usage_days').fetchone()[0]
            users=[dict(r) for r in c.execute('SELECT p.*,q.cap FROM people p LEFT JOIN overrides q ON q.uid=p.id AND q.day=? ORDER BY p.last DESC',(today,))]
        for u in users:
            session=memory.get(u['id'])
            if session and session[0]==u['epoch'] and fresh(session,cfg):
                u['session_model']=session[3]
        self.response(dict(providers=providers,trend=trend,since=since,users=users,owner=owner,nonce=nonce,enabled=enabled,guests_open=guests_open,day=today,models=models,**cfg))
    def do_POST(self):
        if not self.resolve():return
        if not self.valid_host() or self.headers.get('Origin')!=(self.server.origin if self.server.private else 'https://'+self.headers.get('Host','')) or self.headers.get_content_type()!='application/json':
            return self.response({},403)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<(32768 if self.path=='/settings' else 8192):raise ValueError()
            o=json.loads(self.rfile.read(n))
            if self.path in ('/login','/setup','/logout'):
                if self.path=='/setup' and not self.server.private:
                    if not bootstrap.exists() or not secrets.compare_digest(bootstrap.read_text().strip(),o.get('code','')):return self.response({},403)
                if self.path=='/logout':
                    login.logout(self.cookie())
                    sid=''
                else:
                    code,sid=login.login(o,self.path=='/setup')
                    if not sid:return self.response({},code)
                    if self.path=='/setup':bootstrap.unlink(missing_ok=True)
                self.session_cookie='mai_session='+sid+'; HttpOnly; Path='+self.prefix+'; SameSite=Strict; Max-Age='+('28800' if sid else '0')+('' if self.server.private else '; Secure')
                return self.response({'ok':True})
            if self.path not in ('/block','/settings','/provider','/path','/quota','/access') or not login.authorized(self.cookie()) or self.headers.get('X-Mai')!=nonce:return self.response({},403)
            if self.path=='/access':
                if not enabled or type(o.get('open'))!=bool:raise ValueError()
                with db() as c:
                    c.execute('BEGIN IMMEDIATE')
                    if (gate(c)%2==0)!=o['open']:
                        c.execute('UPDATE access_gate SET revision=revision+1 WHERE id=1')
                return self.response({'ok':True})
            if self.path=='/quota':
                change_quota(o)
                return self.response({'ok':True})
            if self.path=='/path':
                new=o['path'].strip().strip('/')
                if len(new)>96 or not re.fullmatch(r'[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*',new):
                    return self.response({},400)
                new='/'+new+'/'
                if new==self.prefix:return self.response({'path':new})
                with path_lock:
                    f=root/'admin-path'
                    if f.exists() and f.read_text().strip()!=self.prefix:return self.response({},409)
                    tmp=f.with_suffix('.tmp')
                    tmp.write_text(new)
                    tmp.chmod(0o600)
                    tmp.replace(f)
                    with login.lock:login.sessions.clear()
                self.session_cookie='mai_session=; HttpOnly; Path='+self.prefix+'; SameSite=Strict; Max-Age=0'+('' if self.server.private else '; Secure')
                return self.response({'path':new})
            if self.path=='/provider':
                return self.response(add_provider(o))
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
    login=Login(root)
    path=Path('/run/maimai/admin.sock')
    path.unlink(missing_ok=True)
    admin=socketserver.ThreadingUnixStreamServer(str(path),Admin)
    routefile=root/'admin-path'
    bootstrap=root/'setup-code'
    if not routefile.exists():routefile.write_text('/admin/'+secrets.token_urlsafe(16)+'/')
    if not login.file.exists() and not bootstrap.exists():bootstrap.write_text(secrets.token_urlsafe(32))
    admin.prefix=routefile.read_text().strip()
    admin.origin=origin
    admin.private=True
    if os.getenv('ADMIN_PROXY','yes')=='yes':
        web=ThreadingHTTPServer(('127.0.0.1',9137),Admin)
        web.prefix=admin.prefix
        web.private=False
        web.origin=''
        threading.Thread(target=web.serve_forever,daemon=True).start()
    threading.Thread(target=admin.serve_forever,daemon=True).start()
    for _ in range(4):threading.Thread(target=worker,daemon=True).start()
    server=ThreadingHTTPServer(('127.0.0.1',9136),Relay)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    while True:
        time.sleep(60)
        with db() as c:cfg=settings(c)
        for uid,hist in list(memory.items()):
            if not fresh(hist,cfg) and memory.get(uid) is hist:memory.pop(uid,None)
