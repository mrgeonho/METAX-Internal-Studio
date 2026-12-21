import os, sqlite3, json, time, secrets, hashlib, hmac, re, html
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote_plus, urlparse
from cryptography.fernet import Fernet
from contextlib import contextmanager

ROOT = Path(os.environ.get("METAX_DATA", Path(os.environ.get("LOCALAPPDATA", Path.home())) / "METAX_Community_Internal"))
DB=ROOT/"data.db"
KST=timezone(timedelta(hours=9))
CLOUD=bool(os.environ.get("RAILWAY_ENVIRONMENT_ID"))
PORT=int(os.environ.get("PORT",os.environ.get("METAX_PORT","8770")))
BASE=os.environ.get("METAX_BASE_URL",("https://"+os.environ["RAILWAY_PUBLIC_DOMAIN"]) if CLOUD and os.environ.get("RAILWAY_PUBLIC_DOMAIN") else f"http://127.0.0.1:{PORT}").rstrip("/")
_BASE_PARTS=urlparse(BASE)
PUBLIC=_BASE_PARTS.scheme=="https"
if (not _BASE_PARTS.netloc or _BASE_PARTS.path or _BASE_PARTS.query or _BASE_PARTS.fragment or _BASE_PARTS.username or
    (not PUBLIC and BASE!=f"http://127.0.0.1:{PORT}")):
    raise RuntimeError("METAX_BASE_URL must be the local default or an HTTPS origin.")
CALLBACK=BASE+"/oauth/naver"
DEMO=os.environ.get("METAX_DEMO")=="1"
MAX_BATCH=10
MAX_DAY=20
MAX_ACCOUNT_DAY=5
def now(): return int(time.time())
def stamp(t): return datetime.fromtimestamp(t,KST).strftime("%Y-%m-%d %H:%M") if t else "-"
def parse_time(s):
    try: return int(datetime.strptime(s,"%Y-%m-%dT%H:%M").replace(tzinfo=KST).timestamp())
    except ValueError: raise ValueError("예약 날짜와 시간을 확인하세요.")
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def clean(v,n=100):
    v=str(v or "").strip()
    if not v or len(v)>n: raise ValueError(f"필수 항목을 1~{n}자로 입력하세요.")
    return v
def password_hash(password):
    if len(password)<12 or len(password)>128: raise ValueError("비밀번호는 12~128자로 설정하세요.")
    salt=secrets.token_hex(16)
    return salt+":"+hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),310000).hex()
def verify_password(password,stored):
    try:
        salt,expected=stored.split(":")
        return hmac.compare_digest(expected,hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),310000).hex())
    except Exception:return False
@contextmanager
def db():
    c=sqlite3.connect(DB,timeout=30)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=30000")
    try:
        yield c
        c.commit()
    except: c.rollback(); raise
    finally:c.close()
def rows(c,sql,args=()):return c.execute(sql,args).fetchall()
def one(c,sql,args=()):return c.execute(sql,args).fetchone()
def init():
    ROOT.mkdir(parents=True,exist_ok=True)
    if os.name!="nt": os.chmod(ROOT,0o700)
    key=ROOT/"vault.key"
    if not key.exists():
        with os.fdopen(os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as fp: fp.write(Fernet.generate_key())
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS orgs(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL, active INTEGER NOT NULL DEFAULT 1, live INTEGER NOT NULL DEFAULT 0,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS internal_workspace(id INTEGER PRIMARY KEY CHECK(id=1),org INTEGER UNIQUE NOT NULL REFERENCES orgs(id));
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,org INTEGER REFERENCES orgs(id),username TEXT UNIQUE NOT NULL,passhash TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN ('platform','admin','editor','viewer')),active INTEGER NOT NULL DEFAULT 1,created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,user INTEGER REFERENCES users(id),csrf TEXT NOT NULL,expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS advertisers(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES orgs(id),name TEXT NOT NULL,memo TEXT NOT NULL DEFAULT '',active INTEGER NOT NULL DEFAULT 1,UNIQUE(org,name));
        CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES orgs(id),platform TEXT NOT NULL,label TEXT NOT NULL,secret TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS oauth_states(state TEXT PRIMARY KEY,org INTEGER REFERENCES orgs(id),user INTEGER REFERENCES users(id),account INTEGER REFERENCES accounts(id),expires INTEGER);
        CREATE TABLE IF NOT EXISTS channels(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES orgs(id),advertiser INTEGER NOT NULL REFERENCES advertisers(id),account INTEGER NOT NULL REFERENCES accounts(id),platform TEXT NOT NULL,name TEXT NOT NULL,external TEXT NOT NULL,menu TEXT NOT NULL DEFAULT '',evidence TEXT NOT NULL,daily INTEGER NOT NULL DEFAULT 1,active INTEGER NOT NULL DEFAULT 1,UNIQUE(org,advertiser,platform,external,menu));
        CREATE TABLE IF NOT EXISTS campaigns(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES orgs(id),advertiser INTEGER NOT NULL REFERENCES advertisers(id),title TEXT NOT NULL,body TEXT NOT NULL,scheduled INTEGER NOT NULL,mode TEXT NOT NULL CHECK(mode IN ('test','live')),state TEXT NOT NULL DEFAULT 'draft',creator INTEGER REFERENCES users(id),approver INTEGER REFERENCES users(id),created INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS campaign_images(campaign INTEGER NOT NULL REFERENCES campaigns(id), position INTEGER NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY(campaign,position));
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY,org INTEGER NOT NULL REFERENCES orgs(id),campaign INTEGER NOT NULL REFERENCES campaigns(id),channel INTEGER NOT NULL REFERENCES channels(id),fingerprint TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'draft',started INTEGER,finished INTEGER,result TEXT NOT NULL DEFAULT '',url TEXT NOT NULL DEFAULT '',UNIQUE(campaign,channel));
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,org INTEGER REFERENCES orgs(id),actor INTEGER REFERENCES users(id),action TEXT NOT NULL,detail TEXT NOT NULL,at INTEGER NOT NULL);
        """)
        # Upgrade older databases without removing agency data.
        existing={r["name"] for r in rows(c,"PRAGMA table_info(accounts)")}
        if "owner" not in existing:c.execute("ALTER TABLE accounts ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
        if "provider_fp" not in existing:c.execute("ALTER TABLE accounts ADD COLUMN provider_fp TEXT NOT NULL DEFAULT ''")
        if "verified_at" not in existing:c.execute("ALTER TABLE accounts ADD COLUMN verified_at INTEGER NOT NULL DEFAULT 0")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_naver_identity ON accounts(org,platform,provider_fp) WHERE provider_fp<>''")
        # A process interrupted mid-request cannot safely retry an external write.
        c.execute("UPDATE jobs SET status='unknown',finished=?,result='프로그램 중단: 실제 발행 여부를 직접 확인하세요.' WHERE status='sending'",(now(),))
def encrypt(obj):return Fernet((ROOT/"vault.key").read_bytes()).encrypt(json.dumps(obj).encode()).decode()
def decrypt(s):return json.loads(Fernet((ROOT/"vault.key").read_bytes()).decrypt(s.encode()))
def audit(c,u,action,detail,org=None):
    c.execute("INSERT INTO audit(org,actor,action,detail,at) VALUES(?,?,?,?,?)",(org if org is not None else u["org"],u["id"],action,str(detail)[:500],now()))
def request_json(url,params=None,headers=None,method="POST"):
    # API endpoints are fixed in the adapters below; don't log URL or raw payload.
    if DEMO:raise APIError("데모에서는 외부 API 호출이 차단됩니다.")
    headers=dict(headers or {})
    if params is not None:
        data=urlencode(params).encode("ascii")
        if method=="GET":url+="?"+data.decode();data=None
        else:headers["Content-Type"]="application/x-www-form-urlencoded"
    else:data=None
    req=Request(url,data=data,headers=headers,method=method)
    try:
        with urlopen(req,timeout=15) as resp:
            return json.loads(resp.read(1024*1024))
    except HTTPError as e:
        raise APIError(f"API HTTP {e.code} — 권한, 계정 상태, 호출 제한을 확인하세요.", unknown=e.code>=500)
    except (URLError,TimeoutError,OSError,ValueError):
        raise APIError("응답을 확인하지 못했습니다. 실제 발행 여부를 확인하세요.",unknown=True)
class APIError(Exception):
    def __init__(self,message,unknown=False):super().__init__(message);self.unknown=unknown
def naver_auth_url(account,state):
    q={"response_type":"code","client_id":account["client_id"],"redirect_uri":CALLBACK,"state":state,"auth_type":"reauthenticate"}
    return "https://nid.naver.com/oauth2.0/authorize?"+urlencode(q)
def naver_exchange(account,**params):
    payload=request_json("https://nid.naver.com/oauth2.0/token",{"client_id":account["client_id"],"client_secret":account["client_secret"],**params})
    if not payload.get("access_token"):raise APIError("네이버 인증에 실패했습니다. 앱 및 로그인 권한을 확인하세요.")
    result=dict(account)
    result.update(access_token=payload["access_token"],refresh_token=payload.get("refresh_token",account.get("refresh_token","") if params.get("grant_type")=="refresh_token" else ""),expires=now()+int(payload.get("expires_in",3600)))
    return result
def naver_identity(account):
    """Read only the opaque provider ID; never store profile fields or raw ID."""
    data=request_json("https://openapi.naver.com/v1/nid/me",headers={"Authorization":"Bearer "+account["access_token"]},method="GET")
    profile=data.get("response",{})
    if str(data.get("resultcode"))!="00" or not profile.get("id"):
        raise APIError("네이버 계정 식별자 조회 실패. 로그인 앱 권한을 확인하세요.")
    value=account["client_id"]+"\0"+str(profile["id"])
    return hmac.new((ROOT/"vault.key").read_bytes(),value.encode(),hashlib.sha256).hexdigest()
def bind_naver_identity(c,account_id,org_id,obj):
    """Prevent same identity in one app being registered twice, or swapped into another slot."""
    fp=naver_identity(obj)
    a=one(c,"SELECT * FROM accounts WHERE id=? AND org=? AND platform='cafe' AND active=1",(account_id,org_id))
    if not a:raise PermissionError("활성 네이버 계정이 아닙니다.")
    if a["provider_fp"] and a["provider_fp"]!=fp:
        raise PermissionError("기존 연결과 다른 네이버 계정입니다. 별도 계정으로 등록하세요.")
    if one(c,"SELECT id FROM accounts WHERE org=? AND platform='cafe' AND provider_fp=? AND id<>?",(org_id,fp,account_id)):
        raise ValueError("이미 같은 네이버 앱에서 연결된 계정입니다. 다른 계정으로 인증하세요.")
    c.execute("UPDATE accounts SET secret=?,provider_fp=?,verified_at=? WHERE id=? AND org=?",(encrypt(obj),fp,now(),account_id,org_id))
def naver_token(account):
    if account.get("access_token") and account.get("expires",0)>now()+60:return account
    if not account.get("refresh_token"):raise APIError("네이버 계정 인증이 필요합니다.")
    return naver_exchange(account,grant_type="refresh_token",refresh_token=account["refresh_token"])
def band_bands(secret):
    if not secret.get("access_token"):raise APIError("밴드 인증이 필요합니다.")
    data=request_json("https://openapi.band.us/v2.1/bands",{"access_token":secret["access_token"]},method="GET")
    if data.get("result_code")!=1:raise APIError("밴드 목록 조회 실패. 앱 권한과 토큰 확인이 필요합니다.")
    return data.get("result_data",{}).get("bands",[])
def post_cafe(target,secret,title,body,images=()):
    # Applying URL encoding twice matches the official Java example.
    body=html.escape(body).replace("\n","<br>")
    params={"subject":quote_plus(title),"content":quote_plus(body),"openyn":"false","searchopen":"false"}
    endpoint=f"https://openapi.naver.com/v1/cafe/{target['external']}/menu/{target['menu']}/articles"
    headers={"Authorization":"Bearer "+secret["access_token"]}
    if images:
        if DEMO:raise APIError("데모 외부 호출 차단")
        boundary=secrets.token_hex(24); chunks=[]
        for k,v in params.items():
            chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for i,img in enumerate(images):
            ext='jpg' if img['mime']=='image/jpeg' else 'png'
            chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="photo{i}.{ext}"\r\nContent-Type: {img["mime"]}\r\n\r\n'.encode(),img['data'],b'\r\n'])
        chunks.append(f'--{boundary}--\r\n'.encode());headers['Content-Type']='multipart/form-data; boundary='+boundary
        try:
            with urlopen(Request(endpoint,data=b''.join(chunks),headers=headers),timeout=45) as resp:data=json.loads(resp.read(1024*1024))
        except HTTPError as e:raise APIError(f"카페 이미지 발행 HTTP {e.code}",unknown=e.code>=500)
        except (URLError,TimeoutError,OSError,ValueError):raise APIError("이미지 발행 결과 확인 필요",unknown=True)
    else:data=request_json(endpoint,params,headers)
    m=data.get("message",{})
    result=m.get("result",{})
    if str(m.get("status"))!="200" or not result.get("articleId"):raise APIError("카페 글쓰기 응답에서 성공을 확인하지 못했습니다. 게시판 권한 및 결과 확인 필요.",unknown=True)
    url=str(result.get("articleUrl",""))
    if not url.startswith("https://cafe.naver.com/"):url=""
    return f"카페 게시글 ID: {result['articleId']}",url
def post_band(target,secret,title,body):
    data=request_json("https://openapi.band.us/v2.2/band/post/create",{"access_token":secret["access_token"],"band_key":target["external"],"content":title+"\n\n"+body,"do_push":"false"})
    if data.get("result_code")!=1:raise APIError("밴드 발행 권한 또는 게시 조건 오류. 결과 코드 "+str(data.get("result_code","?"))[:20])
    key=data.get("result_data",{}).get("post_key")
    if not key:raise APIError("밴드 게시글 식별자를 확인하지 못했습니다.",unknown=True)
    return "밴드 게시글 ID: "+str(key),""
def day_bounds():
    midnight=datetime.now(KST).replace(hour=0,minute=0,second=0,microsecond=0)
    return int(midnight.timestamp()),int((midnight+timedelta(days=1)).timestamp())
def run_job():
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        j=one(c,"""SELECT j.id,j.org,j.channel,j.campaign,j.fingerprint,c.title,c.body,c.mode,c.scheduled, t.active AS target_active,t.platform,t.external,t.menu,t.daily,t.evidence,t.account,a.secret,a.provider_fp,a.active AS account_active,o.active AS org_active,o.live,adv.active AS advertiser_active
        FROM jobs j JOIN campaigns c ON c.id=j.campaign AND c.org=j.org JOIN channels t ON t.id=j.channel AND t.org=j.org
        JOIN accounts a ON a.id=t.account AND a.org=j.org JOIN orgs o ON o.id=j.org JOIN advertisers adv ON adv.id=c.advertiser AND adv.org=j.org
        WHERE j.status='queued' AND c.state='approved' AND c.scheduled<=? ORDER BY c.scheduled,j.id LIMIT 1""",(now(),))
        if not j:return False
        def stop(status,msg):
            c.execute("UPDATE jobs SET status=?,finished=?,result=? WHERE id=?",(status,now(),msg,j["id"]))
        if not j["org_active"] or not j["target_active"] or not j["account_active"] or not j["advertiser_active"] or not j["evidence"]:
            stop("blocked","비활성 채널·계정·광고주");return True
        if now()-j["scheduled"]>600:
            stop("blocked","예약 시각 10분 경과 — 재승인 필요");return True
        if j["mode"]=="test":
            stop("test","모의 발행 완료 (외부 전송 없음)");return True
        if DEMO or not j["live"]:
            stop("blocked","대행사 실발행 설정이 꺼져 있습니다.");return True
        if j["platform"]=="cafe" and not j["provider_fp"]:
            stop("blocked","네이버 계정 식별 인증이 완료되지 않았습니다.");return True
        start,end=day_bounds()
        sent="('sending','sent','unknown','failed')"
        count=one(c,f"SELECT count(*) AS n FROM jobs WHERE org=? AND started>=? AND started<? AND status IN {sent}",(j["org"],start,end))["n"]
        targetcount=one(c,f"""SELECT count(*) AS n FROM jobs x JOIN channels y ON y.id=x.channel
          WHERE x.org=? AND y.platform=? AND y.external=? AND y.menu=? AND x.started>=? AND x.started<? AND x.status IN {sent}""",(j["org"],j["platform"],j["external"],j["menu"],start,end))["n"]
        accountcount=one(c,f"""SELECT count(*) AS n FROM jobs x JOIN channels y ON y.id=x.channel
          WHERE x.org=? AND y.account=? AND x.started>=? AND x.started<? AND x.status IN {sent}""",(j["org"],j["account"],start,end))["n"]
        dup=one(c,"""SELECT x.id FROM jobs x JOIN channels y ON y.id=x.channel WHERE x.org=? AND y.platform=? AND y.external=? AND y.menu=?
          AND x.fingerprint=? AND x.status IN ('sent','unknown','sending') AND x.id!=? LIMIT 1""",(j["org"],j["platform"],j["external"],j["menu"],j["fingerprint"],j["id"]))
        if dup or count>=MAX_DAY or targetcount>=j["daily"] or accountcount>=MAX_ACCOUNT_DAY:
            stop("blocked","동일 콘텐츠 또는 일일 운영 제한에 도달");return True
        c.execute("UPDATE jobs SET status='sending',started=? WHERE id=?",(now(),j["id"]))
    status="sent";result="";url=""
    try:
        secret=decrypt(j["secret"])
        if j["platform"]=="cafe":
            updated=naver_token(secret)
            if updated!=secret:
                if naver_identity(updated)!=j["provider_fp"]:raise APIError("갱신 토큰의 계정 식별자가 일치하지 않습니다. 발행을 중지했습니다.")
                with db() as c:c.execute("UPDATE accounts SET secret=? WHERE id=? AND org=?",(encrypt(updated),j["account"],j["org"]))
            with db() as c:images=rows(c,"SELECT mime,data FROM campaign_images WHERE campaign=? ORDER BY position",(j["campaign"],))
            result,url=post_cafe(j,updated,j["title"],j["body"],images)
        elif j["platform"]=="band":
            if not secret.get("access_token"):raise APIError("밴드 연결 필요")
            result,url=post_band(j,secret,j["title"],j["body"])
        else:raise APIError("지원하지 않는 채널")
    except APIError as e:status="unknown" if e.unknown else "failed";result=str(e)
    except Exception:status="unknown";result="처리 결과 불명확. 게시판에서 직접 확인하세요."
    with db() as c:c.execute("UPDATE jobs SET status=?,finished=?,result=?,url=? WHERE id=?",(status,now(),result,url,j["id"]))
    return True
