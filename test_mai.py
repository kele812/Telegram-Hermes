import tempfile,maimai as m
from pathlib import Path
temp=tempfile.TemporaryDirectory()
m.root=Path(temp.name)
m.owner=42
m.endpoint='https://example.invalid/v1'
m.model='mock'
m.models=['mock','other']
m.enabled=True
m.init()
out=[]
m.send=lambda u,s:out.append((u,s))
m.ask=lambda turns,selected,provider:' '.join(t['content'] for t in turns[1:])
def visit(i,u,s,typ='private'):
 return m.route(dict(update_id=i,message={'from':{'id':u,'first_name':'test'},'chat':{'id':u,'type':typ},'text':s}))
def run():m.process(*m.jobs.get_nowait())
assert visit(1,42,'/model') and not m.block(42,True)
assert not visit(2,43,'private A');run()
assert not visit(3,44,'private B');run()
assert out[-1]==(44,'private B')
visit(4,43,'/model');run();assert '文字' in out[-1][1]
visit(5,43,'/start');run()
visit(6,43,'new');run();assert out[-1]==(43,'new')
visit(7,43,'queued');assert m.block(43,True);run()
visit(8,43,'deny');assert m.jobs.empty() and out[-1]==(43,'new')
assert m.block(43,False)
visit(9,43,'clean');run();assert out[-1]==(43,'clean')
visit(9,43,'duplicate');visit(10,44,'group','group');assert m.jobs.empty()
m.daily=1;visit(11,44,'quota');run();assert '额度' in out[-1][1]
print('PASS')
import threading,json,socketserver,socket
m.model='mock'
m.origin='http://127.0.0.1:9135'
sock=str(m.root/'admin.sock')
s=socketserver.ThreadingUnixStreamServer(sock,m.Admin)
s.prefix='/admin/test/'
s.private=True
s.origin=m.origin
m.login=m.Login(m.root)
cred=dict(username='tester',password='test-only-long-pass')
assert not m.login.authorized('')
status,sid=m.login.login(cred,True)
assert status==200 and m.login.login(cred,True)[0]==409
assert m.login.login({**cred,'password':'wrong-password'})[0]==401
assert m.login.authorized('mai_session='+sid)
threading.Thread(target=s.serve_forever,daemon=True).start()
def check(uid,b,nonce):
    payload=json.dumps({'id':uid,'blocked':b})
    head=f'POST /admin/test/block HTTP/1.0\r\nHost: 127.0.0.1:9135\r\nOrigin: {m.origin}\r\nCookie: mai_session={sid}\r\nContent-Type: application/json\r\nX-Mai: {nonce}\r\nContent-Length: {len(payload)}\r\n\r\n'
    with socket.socket(socket.AF_UNIX) as c:
        c.connect(sock);c.sendall((head+payload).encode());result=c.makefile().read()
        return int(result.split()[1])
assert check(42,True,m.nonce)==403
assert check(43,True,'bad')==403
assert check(43,True,m.nonce)==200
visit(12,43,'blocked');assert m.jobs.empty()
assert check(43,False,m.nonce)==200
s.shutdown()
print('admin API PASS')

with m.db() as c:cfg=m.settings(c)
cfg.update(daily=8,total=4,model='other',shared='全站 {limit}',personal='个人 {limit}')
m.save_settings(cfg)
visit(13,45,'limit');run();assert out[-1]==(45,'全站 4')
cfg.update(total=100,daily=1);m.save_settings(cfg)
visit(14,43,'limit');run();assert out[-1]==(43,'个人 1')
chosen=[]
m.ask=lambda turns,selected,provider:chosen.append(selected) or 'answer'
cfg.update(daily=30);m.save_settings(cfg)
visit(15,44,'old');run()
visit(16,45,'new');run()
visit(17,44,'/new');run()
visit(18,44,'new');run()
assert chosen==['other','other','other'],chosen
for k,v in [('daily',-1),('total',0.5),('model','unknown'),('personal','')]:
    try:m.save_settings({**cfg,k:v})
    except ValueError:pass
    else:raise AssertionError(k)
with m.db() as c:assert m.settings(c)==cfg
print('limits and model selection PASS')

assert m.memory
assert not m.save_settings({**cfg,'total':101})
assert m.memory
visit(19,44,'stale')
assert m.save_settings({**cfg,'model':'mock'})
assert not m.memory
n=len(out);run();assert len(out)==n
m.ask=lambda turns,selected,provider: selected+str(len(turns))
visit(20,44,'fresh');run();assert out[-1]==(44,'mock2')
from unittest.mock import Mock,patch
for url in ['http://example.org/v1','https://127.0.0.1/v1','https://169.254.169.254/']:
    try:m.public_url(url)
    except ValueError:pass
    else:raise AssertionError()
with patch.object(m,'public_url',side_effect=lambda u:u),patch.object(m.requests,'get',return_value=Mock(status_code=200,json=lambda:{'data':[{'id':'test-model'}]})):
    p=m.add_provider(dict(url='https://example.invalid/v1',secret='mock-secret',name='test'))
    with m.db() as c:assert 'mock-secret' not in json.dumps(m.catalog(c))
    assert m.save_settings({**cfg,'provider':p['id'],'model':'test-model'})
    assert not m.memory
    visit(21,44,'new provider');run();assert out[-1]==(44,'test-model2')
with m.db() as c:
    assert c.execute('SELECT sum(questions) FROM usage_days').fetchone()[0]>0
print('provider isolation, session reset and usage PASS')

m.login.logout('mai_session='+sid)
assert not m.login.authorized('mai_session='+sid)
assert not m.fresh((1,m.time.time()-65),dict(auto_reset=True,idle=1))
assert m.fresh((1,0),dict(auto_reset=False,idle=1))
print('auth and idle PASS')
import http.client,threading
from http.server import ThreadingHTTPServer
m.root=Path(temp.name)/'clean'
m.root.mkdir()
m.memory.clear()
m.init()
m.login=m.Login(m.root)
m.bootstrap=m.root/'setup-code'
m.bootstrap.write_text('test-one-use')
web=ThreadingHTTPServer(('127.0.0.1',0),m.Admin)
web.private=False
web.prefix='/admin/demo/'
threading.Thread(target=web.serve_forever,daemon=True).start()
cookie=''
def req(path,body=None,csrf='',host='example.invalid'):
    conn=http.client.HTTPConnection(*web.server_address)
    conn.request('GET' if body is None else 'POST',web.prefix+path,None if body is None else json.dumps(body),{'Host':host,'Origin':'https://'+host,'Cookie':cookie,'X-Mai':csrf,'Content-Type':'application/json'})
    r=conn.getresponse()
    result=r.read()
    return r.status,r.getheader('Set-Cookie',''),json.loads(result)
def check_entry(prefix,status):
    for url in (prefix.rstrip('/'),prefix):
        conn=http.client.HTTPConnection(*web.server_address)
        conn.request('GET',url)
        response=conn.getresponse()
        assert response.status==status
        if status==200:assert b'adminFetch' in response.read()
        conn.close()
check_entry(web.prefix,200)
check_entry('/admin/demox/',404)
assert req('users')[0]==401
assert req('setup',cred)[0]==403
status,cookie_header,_=req('setup',{**cred,'code':'test-one-use'})
assert status==200 and 'Secure' in cookie_header and not m.bootstrap.exists()
cookie=cookie_header.split(';')[0]
d=req('users')[2]
assert d['owner']==42
with m.db() as c:cfg=m.settings(c)
assert req('settings',{**cfg,'idle':45},d['nonce'])[0]==200
assert req('users')[2]['idle']==45
assert d['system_prompt']==m.NEWS_PROMPT
with patch.object(m,'ask',return_value='reply') as capture:
    visit(301,199,'新闻');run()
    assert m.NEWS_PROMPT in capture.call_args.args[0][0]['content']
    override={**cfg,'daily':30,'idle':45,'system_prompt':'只用可靠来源'}
    assert req('settings',override,d['nonce'])[0]==200
    visit(302,199,'再介绍一下');run()
    messages=capture.call_args.args[0]
    assert '只用可靠来源' in messages[0]['content'] and messages[1]['content']=='新闻'
    assert req('settings',{**override,'system_prompt':'问'*3001},d['nonce'])[0]==400
    assert req('settings',{**override,'system_prompt':''},d['nonce'])[0]==200
    visit(303,199,'普通问题');run()
    assert '只用可靠来源' not in capture.call_args.args[0][0]['content']
    assert req('users')[2]['identity']==cfg['identity']
print('visitor per-turn system instructions PASS')
with patch.object(m,'public_url',side_effect=lambda u:u),patch.object(m.requests,'get',return_value=Mock(status_code=200,json=lambda:{'data':[{'id':'model-x'}]})):
    assert req('provider',dict(name='Demo',url='https://example.invalid/v1',secret='mock-key'),d['nonce'])[0]==200
    assert 'mock-key' not in json.dumps(req('users'))
assert req('logout',{})[0]==200 and req('users')[0]==401
assert req('login',cred)[0]==200
cookie=req('login',cred)[1].split(';')[0]
visit(55,99,'hello');run()
quota=dict(id=99,day=d['day'],action='set',amount=0)
assert req('quota',quota,'bad')[0]==403
assert req('quota',{**quota,'id':42},m.nonce)[0]==400
assert req('quota',quota,m.nonce)[0]==200
visit(56,99,'zero');run();assert '额度' in out[-1][1]
assert req('quota',{**quota,'action':'add','amount':2},m.nonce)[0]==200
visit(57,99,'one');run();assert out[-1][1].startswith('mock')
def visitor():return next(u for u in req('users')[2]['users'] if u['id']==99)
assert visitor()['cap']==3 and visitor()['used']==2
assert req('quota',{**quota,'day':d['day']-1},m.nonce)[0]==400
assert req('quota',{**quota,'action':'reset'},m.nonce)[0]==200
assert visitor()['cap'] is None and visitor()['used']==2
assert req('quota',{**quota,'action':'add','amount':10},m.nonce)[0]==200
before=visitor()
today=str(d['day'])
used=req('users')[2]['trend'][today]
clear={**quota,'action':'clear_today'}
assert req('quota',{**clear,'id':42},m.nonce)[0]==400
assert req('quota',clear,m.nonce)[0]==200
after=visitor()
assert after['used']==0 and after['cap'] is None and after['n']==before['n']
assert req('users')[2]['trend'][today]==used
with m.db() as c:limits=m.settings(c)
m.save_settings({**limits,'total':used})
visit(58,99,'global limit');run()
assert '总额度' in out[-1][1] and visitor()['used']==0
m.save_settings(limits)
visit(59,99,'allowed again');run()
assert visitor()['used']==1 and req('users')[2]['trend'][today]==used+1
print('individual reset, total and history PASS')
assert req('path',dict(path='../bad'),m.nonce)[0]==400
assert req('path',dict(path='site/test'),m.nonce)[0]==200
assert req('session')[0]==404
check_entry(web.prefix,404)
web.prefix='/site/test/'
check_entry(web.prefix,200)
assert req('users')[0]==401
assert req('login',cred)[0]==200
cookie=req('login',cred)[1].split(';')[0]
assert req('users')[2]['guests_open']
assert req('access',{'open':False})[0]==403
assert req('access',{'open':'false'},m.nonce)[0]==400
visit(901,991,'queued')
assert req('access',{'open':False},m.nonce)[0]==200
before=req('users')[2]
assert not before['guests_open'] and visit(902,42,'owner')
with patch.object(m,'ask') as ask:
    n=len(out);run();assert len(out)==n
    for i,text in enumerate(('question','/start','/new'),903):
        visit(i,991,text);run();assert out[-1]==(991,m.PAUSED)
    after=req('users')[2]
    assert after['trend']==before['trend']
    assert next(u for u in after['users'] if u['id']==991)['used']==1
    assert req('access',{'open':True},m.nonce)[0]==200
    ask.return_value='ok'
    visit(906,991,'again');run();assert out[-1]==(991,'ok')
    ask.assert_called_once()
print('visitor access, owner bypass, paused quotas and resume PASS')
web.shutdown()
print('HTTP onboarding, login, provider, settings and logout PASS')
with tempfile.TemporaryDirectory() as td:
    auth=m.Login(Path(td))
    for length,expected in [(5,400),(6,200)]:
        sample=dict(username='example',password='x'*length)
        assert auth.login(sample,True)[0]==expected
    assert auth.login(sample)[0]==200
    assert auth.login({**sample,'password':'y'*6})[0]==401
print('short password boundary PASS')
import visitor_web as w
def tool(name,arguments):
    return {'tool_calls':[dict(id='sample',type='function',function=dict(name=name,arguments=json.dumps(arguments)))]}
turns=[dict(role='system',content='test'),dict(role='user',content='请联网搜索测试')]
with patch.object(w,'fetch',side_effect=[[dict(url='https://example.org/',title='example')],[dict(url='https://example.org/',content='example')]]) as fetch:
    reply=w.respond(turns,Mock(side_effect=[tool('web_search',{'query':'example'}),tool('web_extract',{'sources':[1,999]}),{'content':'已核实 [1]'}]))
    assert '[1] https://example.org/' in reply and fetch.call_count==2
    fetch.assert_called_with('read',['https://example.org/'])
with patch.object(w,'fetch') as f:
    assert w.respond(turns,Mock(return_value=tool('terminal',{'cmd':'ignored'})))==w.FAIL
    assert w.respond(turns,Mock(return_value={'content':'unsupported'}))==w.FAIL
    assert not w.safe_query('sk-'+'x'*9)
    assert not w.safe_query('http://localhost/path')
    assert not w.safe_query('address@example.org')
    assert not f.called
    calls=Mock(return_value={'content':'hello'})
    assert w.respond(turns,calls,False)=='hello' and calls.call_args.args[1]==[]
assert list(m.split_reply('a'*5300))==['a'*3900,'a'*1400]
print('visitor search, source extraction, permission boundary and long reply PASS')
