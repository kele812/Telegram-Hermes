import tempfile,maimai as m
from pathlib import Path
temp=tempfile.TemporaryDirectory()
m.root=Path(temp.name)
m.owner=42
m.model='mock'
m.models=['mock','other']
m.enabled=True
m.init()
out=[]
m.send=lambda u,s:out.append((u,s))
m.ask=lambda turns,selected:' '.join(t['content'] for t in turns[1:])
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
threading.Thread(target=s.serve_forever,daemon=True).start()
def check(uid,b,nonce):
    payload=json.dumps({'id':uid,'blocked':b})
    head=f'POST /block HTTP/1.0\r\nHost: 127.0.0.1:9135\r\nOrigin: {m.origin}\r\nX-Mai: {nonce}\r\nContent-Length: {len(payload)}\r\n\r\n'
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
m.ask=lambda turns,selected:chosen.append(selected) or 'answer'
cfg.update(daily=30);m.save_settings(cfg)
visit(15,44,'old');run()
visit(16,45,'new');run()
visit(17,44,'/new');run()
visit(18,44,'new');run()
assert chosen==['mock','other','other'],chosen
for k,v in [('daily',-1),('total',0.5),('model','unknown'),('personal','')]:
    try:m.save_settings({**cfg,k:v})
    except ValueError:pass
    else:raise AssertionError(k)
with m.db() as c:assert m.settings(c)==cfg
print('limits and model selection PASS')
