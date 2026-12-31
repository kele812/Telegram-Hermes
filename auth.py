"""Single administrator. Account creation is limited to the private SSH socket."""
import hashlib,secrets,hmac,time,threading,json
from http.cookies import SimpleCookie
from pathlib import Path
class Login:
    def __init__(self,root):
        self.file=Path(root)/'admin.json'
        self.lock=threading.Lock()
        self.sessions={}
        self.failures=[]
    def digest(self,password,salt):
        return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=32768,r=8,p=3,maxmem=67108864).hex()
    def login(self,o,setup=False):
        with self.lock:
            now=time.monotonic()
            self.failures=[t for t in self.failures if now-t<60]
            if len(self.failures)>=8:return 429,None
            user=o['username'].strip()
            password=o['password']
            if not 1<=len(user)<=64 or not isinstance(password,str) or not 12<=len(password)<=256:return 400,None
            if setup:
                if self.file.exists():return 409,None
                salt=secrets.token_hex(16)
                with self.file.open('x') as f:
                    json.dump(dict(username=user,salt=salt,digest=self.digest(password,salt)),f)
                self.file.chmod(0o600)
            else:
                if not self.file.exists():return 403,None
                info=json.loads(self.file.read_text())
                check=self.digest(password,info['salt'])
                if not hmac.compare_digest(check,info['digest']) or user!=info['username']:
                    self.failures.append(now)
                    return 401,None
            self.failures.clear()
            sid=secrets.token_urlsafe(32)
            self.sessions={s:t for s,t in list(self.sessions.items())[-9:] if t>now}
            self.sessions[sid]=now+28800
            return 200,sid
    def sid(self,header):
        cookie=SimpleCookie()
        try:
            cookie.load(header)
            return cookie['mai_session'].value
        except Exception:return ''
    def authorized(self,header):
        return self.sessions.get(self.sid(header),0)>time.monotonic()
    def logout(self,header):
        with self.lock:self.sessions.pop(self.sid(header),None)
