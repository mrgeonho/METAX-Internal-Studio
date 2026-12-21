from email.parser import BytesParser
from email.policy import default as email_policy
from PIL import Image
import csv, io, sys, threading, webbrowser, getpass, time, re, secrets, html, json, os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, urlencode
from http.cookies import SimpleCookie
from core import *

STATIC=Path(__file__).parent/"static"
LOGIN_LOCK=threading.Lock()
LOGIN_TRIES=[]
STATUS={"approved":"승인 완료","draft":"승인 대기","queued":"예약 완료","sending":"전송 중","sent":"발행 완료","test":"모의 완료","blocked":"보류","unknown":"확인 필요","failed":"실패","cancelled":"취소"}
ROLES={"platform":"총괄 관리자","admin":"대행사 관리자","editor":"운영 직원","viewer":"조회 전용"}
PLATS={"cafe":"네이버 카페","band":"네이버 밴드"}
def h(v):return html.escape(str(v if v is not None else ""),quote=True)
def tag(s):return '<span class="status '+("ok" if s in ("sent","test","approved") else "bad" if s in ("failed","unknown") else "warn" if s in ("blocked","queued","draft") else "")+'">'+h(STATUS.get(s,s))+'</span>'
def field(label,name,value="",typ="text",hint="",required=True):
    return f'<div class="field"><label for="{h(name)}">{h(label)}</label><input id="{h(name)}" name="{h(name)}" type="{h(typ)}" value="{h(value)}" {"required" if required else ""} autocomplete="off">{("<small>"+h(hint)+"</small>") if hint else ""}</div>'
def select(label,name,options,chosen=""):
    return f'<div class="field"><label>{h(label)}</label><select name="{h(name)}" required>'+''.join(f'<option value="{h(k)}" {"selected" if str(k)==str(chosen) else ""}>{h(v)}</option>' for k,v in options)+'</select></div>'
def textarea(label,name,value="",placeholder=""):
    return f'<div class="field"><label>{h(label)}</label><textarea name="{h(name)}" required placeholder="{h(placeholder)}">{h(value)}</textarea></div>'
def card(title,body):return f'<section class="card"><h2>{h(title)}</h2>{body}</section>'
def table(headers,values):
    if not values:return '<div class="empty">등록된 데이터가 없습니다.</div>'
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+h(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(v)+'</td>' for v in row)+'</tr>' for row in values)+'</tbody></table></div>'
def notice(msg,kind=""): return f'<div class="notice {h(kind)}">{h(msg)}</div>' if msg else ''
def layout(title,description,body,user=None,active="",msg=""):
    brand='<div class="brand"><span class="mark">M</span><div>METAX<small>INTERNAL STUDIO</small></div></div>'
    if not user:
        content='<main class="login">'+brand+notice(msg,"warn")+card(title,body)+'</main>'
    else:
        links=[("/","▦","대시보드"),("/campaigns","✎","캠페인"),("/channels","▤","광고매체 관리"),("/advertisers","◉","광고주"),("/accounts","⌘","광고계정 연동"),("/reports","≡","발행 내역"),("/team","⚙","권한·설정")] if user["role"]!="platform" else [("/","▦","대행사 관리")]
        if user["role"]!="admin":links=[i for i in links if i[0] not in ("/accounts","/team")]
        if isinstance(user,dict) and user.get("is_platform",False):links.append(("/agencies","▦","대행사 관리"))
        links.append(("/profile","◎","내 계정"))
        def nav(i):return f'<a href="{i[0]}" class="{"active" if i[0]==active else ""}"><span class="ico">{i[1]}</span>{i[2]}</a>'
        content='<div class="shell"><aside class="sidebar">'+brand+'<nav class="nav">'+''.join(map(nav,links))+'</nav><div class="sidebottom">META X MARKETING<br>Internal Studio · V1.5.1<br>공식 API 기반 운영</div></aside><main class="main"><header class="topbar"><div class="heading"><h1>'+h(title)+'</h1><p>'+h(description)+'</p></div><div class="account"><span class="chip green">'+h(user["orgname"] or "METAX 총괄")+'</span><span>'+h(user["username"])+' · '+h("총괄 관리자" if isinstance(user,dict) and user.get("is_platform") else ROLES[user["role"]])+'</span>'+form(user,"/logout",'<button class="secondary">로그아웃</button>')+'</div></header>'+notice(msg,"warn")+body+'<p class="foot">METAX Community Studio · 예약 시간 KST · 비공식 매크로/자동 가입 미지원</p></main></div>'
    return '<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+h(title)+' | METAX</title><link rel="stylesheet" href="/style.css"><script src="/editor.js?v=151" defer></script></head><body>'+content+'</body></html>'
def hidden(k,v):return f'<input type="hidden" name="{h(k)}" value="{h(v)}">'
def form(u,url,body):return '<form method="post" action="'+h(url)+'">'+hidden("csrf",u["csrf"])+body+'</form>'
def action(u,url,id,label,cls="secondary"):return form(u,url,hidden("id",id)+f'<button class="{h(cls)}">{h(label)}</button>')
def require(role,u):
    if u["role"] not in role:raise PermissionError("해당 작업 권한이 없습니다.")
def getlist(f,k):return f.get(k,[])
def value(f,k,d=""):return f.get(k,[d])[0]
def num(f,k):return int(value(f,k))
def scope(c,table,id,org):
    if table not in ("advertisers","accounts","channels","campaigns","users"):raise ValueError("잘못된 조회")
    r=one(c,f"SELECT * FROM {table} WHERE id=? AND org=?",(id,org))
    if not r:raise PermissionError("소속 대행사의 데이터가 아닙니다.")
    return r
def org(c,u):return one(c,"SELECT * FROM orgs WHERE id=?",(u["org"],))
def campaign_rows(c,u):
    return rows(c,"""SELECT c.*,a.name advertiser_name,u.username creator_name,
    (SELECT count(*) FROM jobs j WHERE j.campaign=c.id) n FROM campaigns c JOIN advertisers a ON a.id=c.advertiser LEFT JOIN users u ON u.id=c.creator
    WHERE c.org=? ORDER BY c.created DESC,c.id DESC""",(u["org"],))
def jrows(c,u):
    return rows(c,"""SELECT j.*,c.title,c.scheduled,c.mode,t.name channel_name,t.platform,ac.label account_name,a.name advertiser_name FROM jobs j JOIN campaigns c ON c.id=j.campaign JOIN channels t ON t.id=j.channel JOIN accounts ac ON ac.id=t.account JOIN advertisers a ON a.id=c.advertiser WHERE j.org=? ORDER BY j.id DESC""",(u["org"],))
def job_table(c,u,limit=None):
    rr=jrows(c,u)
    if limit:rr=rr[:limit]
    return table(["광고주","발행 계정","채널","게시글","예약 일시","상태","결과"],[[h(j["advertiser_name"]),h(j["account_name"]),h(j["channel_name"])+"<br><small>"+h(PLATS[j["platform"]])+"</small>",h(j["title"]),h(stamp(j["scheduled"]))+"<br><small>"+("실발행" if j["mode"]=="live" else "모의")+"</small>",tag(j["status"]),h(j["result"])+(f' <a href="{h(j["url"])}" rel="noopener noreferrer" target="_blank">게시글</a>' if j["url"] else "")] for j in rr])
def dashboard(c,u):
    if u["role"]=="platform":
        rr=rows(c,"SELECT o.*, (SELECT count(*) FROM users WHERE org=o.id) n FROM orgs o WHERE o.id NOT IN (SELECT org FROM internal_workspace) ORDER BY o.id")
        content=card("대행사 현황",table(["대행사","계정","실발행","상태","관리"],[[h(x["name"]),h(x["n"]),("허용" if x["live"] else "모의 전용"),("운영 중" if x["active"] else "정지"),action(u,"/org/toggle",x["id"],"정지" if x["active"] else "복구")] for x in rr]))
        content+=card("대행사 신규 개설",notice("대행사별 독립 공간과 첫 관리자 계정을 동시에 생성합니다.")+form(u,"/org/new",field("대행사명","name")+field("관리자 로그인 ID","username",hint="영문·숫자·점·밑줄·하이픈")+field("초기 관리자 비밀번호","password",typ="password",hint="12자 이상. 안전한 방법으로 전달하세요.")+'<div class="actions"><button>대행사 개설</button></div>'))
        return layout("대행사 관리","플랫폼 총괄 · 대행사별 서비스 운영",'<p><a class="linkbutton" href="/">본사 광고 운영으로 돌아가기</a></p>'+content,dict(u,is_platform=True),"/agencies")
    o=org(c,u)
    vals=[one(c,"SELECT count(*) n FROM channels WHERE org=? AND active=1",(u["org"],))["n"]]
    for st in ["status='queued'","status='sent'","status IN ('failed','unknown','blocked')"]:
        vals.append(one(c,f"SELECT count(*) n FROM jobs WHERE org=? AND {st}",(u["org"],))["n"])
    metrics='<div class="stats">'+''.join(f'<div class="stat"><span>{label}</span><strong>{n}</strong></div>' for label,n in zip(["등록 채널","예약 발행","발행 완료","확인 필요"],vals))+'</div>'
    steps='<div class="listcard">1. 광고주 등록 → 채널 권한 확인<br><span class="sub">관리자는 공식 API 계정과 허용된 채널을 등록합니다.</span></div><div class="listcard">2. 캠페인 작성 → 관리자 승인<br><span class="sub">콘텐츠·대상·예약 시각을 최종 확인합니다.</span></div><div class="listcard">3. 예약 발행 → 성과 보고<br><span class="sub">결과를 기록하고 CSV로 내려받습니다.</span></div>'
    active_accounts=one(c,"SELECT count(*) n FROM accounts WHERE org=? AND active=1 AND platform='cafe'",(u["org"],))["n"]
    if u["role"]=="admin":metrics+=card("네이버 다계정 운영",f'<div class="inline"><span class="chip green">등록된 활성 네이버 계정 {active_accounts}개</span><a class="linkbutton" href="/accounts">계정 연결·상태 확인</a></div><p class="sub">각 계정에 고정 채널을 배정하고, 예약 및 발행 결과를 계정별로 기록합니다.</p>')
    body=metrics+card("광고매체",'<div class="columns"><div class="listcard"><h3>네이버 카페</h3><p>공식 API 계정 연결 및 승인 게시판 관리</p><a class="linkbutton" href="/accounts">계정 연동</a> <a class="linkbutton" href="/channels">채널 관리</a></div><div class="listcard"><h3>네이버 밴드</h3><p>공식 API 계정 연결 및 승인 밴드 관리</p><a class="linkbutton" href="/accounts">계정 연동</a> <a class="linkbutton" href="/channels">채널 관리</a></div></div>')+'<div class="columns">'+card("운영 시작",steps+'<a class="linkbutton" href="/campaigns">캠페인 관리</a>')+card("발행 정책",notice("실발행 허용" if o["live"] else "모의 발행 전용 · 외부 API 전송 안 함")+f'<p>대행사 일일 최대 {MAX_DAY}건(내부 제한)</p><p>계정별 일일 최대 {MAX_ACCOUNT_DAY}건(내부 제한)</p><p>캠페인 최대 {MAX_BATCH}개 승인 채널</p><p class="sub">예약마다 관리자 승인 필요. 채널별 기준 및 발행 권한을 우선 준수합니다.</p>')+'</div>'+card("최근 발행 활동",job_table(c,u,8))
    return layout("통합 배포 관리","카페·밴드 캠페인과 채널 운영 현황",body,u,"/")
def advertisers(c,u):
    rr=rows(c,"SELECT * FROM advertisers WHERE org=? ORDER BY id DESC",(u["org"],))
    body=card("광고주 목록",table(["광고주","비고","상태","관리"],[[h(r["name"]),h(r["memo"]),("활성" if r["active"] else "중지"),action(u,"/advertiser/toggle",r["id"],"중지" if r["active"] else "활성") if u["role"]=="admin" else "-"] for r in rr]))
    if u["role"]=="admin":body+=card("신규 광고주",form(u,"/advertiser/new",field("광고주명","name")+field("비고","memo",required=False)+'<button>등록</button>'))
    return layout("광고주 관리","대행사 내부 광고주와 발행 채널을 구분합니다.",body,u,"/advertisers")
def accounts(c,u):
    require(("admin",),u)
    start,end=day_bounds()
    rr=rows(c,"""SELECT ac.*,(SELECT count(*) FROM channels WHERE account=ac.id AND active=1) n,
       (SELECT count(*) FROM jobs j JOIN channels t ON t.id=j.channel WHERE t.account=ac.id AND j.started>=? AND j.started<? AND j.status IN ('sending','sent','failed','unknown')) attempts
       FROM accounts ac WHERE ac.org=? ORDER BY ac.platform,ac.id""",(start,end,u["org"]))
    result=[];naver=[]
    for r in rr:
        v=decrypt(r["secret"])
        linked=bool(v.get("access_token") or v.get("refresh_token"))
        if r["platform"]=="cafe":
            if r["active"]:naver.append(r)
            if DEMO:label="모의 계정"
            elif not r["provider_fp"]:label="인증 필요"
            elif v.get("expires",0)>now()+60:label="인증 확인"
            elif v.get("refresh_token"):label="갱신 예정"
            else:label="재인증 필요"
        else:label="토큰 등록" if linked else "인증 필요"
        controls=action(u,"/account/toggle",r["id"],"중지" if r["active"] else "활성")
        if r["active"]:
            if r["platform"]=="cafe":controls+=action(u,"/oauth/start",r["id"],"재인증" if r["provider_fp"] else "계정 인증","secondary")
            elif linked:controls+=f'<a class="linkbutton" href="/band/list?id={r["id"]}">가입 밴드 조회</a>'
        result.append([h(r["label"])+"<br><small>"+h(r["owner"] or "담당 미지정")+"</small>",h(PLATS[r["platform"]]),h(label)+"<br><small>"+h(stamp(r["verified_at"]))+"</small>",h(r["n"]),f'{r["attempts"]} / {MAX_ACCOUNT_DAY}',"활성" if r["active"] else "중지",'<div class="inline">'+controls+'</div>'])
    summary='<div class="stats">'+''.join(f'<div class="stat"><span>{h(k)}</span><strong>{v}</strong></div>' for k,v in [("네이버 계정",sum(r["platform"]=="cafe" for r in rr)),("밴드 계정",sum(r["platform"]=="band" for r in rr)),("활성 계정",sum(r["active"] for r in rr)),("오늘 실발행 시도",sum(r["attempts"] for r in rr))])+'</div>'
    body=summary+card("계정별 연결·운영 현황",notice("각 계정은 별도 인증합니다. 한 앱에서 같은 네이버 계정을 중복 연결할 수 없으며, 발행 실패 시 다른 계정으로 자동 교체하지 않습니다.")+table(["계정 / 담당","플랫폼","인증 상태 / 확인일","연결 채널","오늘 사용량","운영","관리"],result))
    new_naver=card("네이버 앱 최초 등록",'<p><a href="https://developers.naver.com/" target="_blank" rel="noopener">NAVER Developers</a>에서 네이버 로그인 및 카페 글쓰기 권한의 웹 앱을 등록합니다.</p><p>Callback URL: <code>'+h(CALLBACK)+'</code></p>'+form(u,"/account/new",hidden("platform","cafe")+field("계정 표시명","label",hint="예: 본사 운영 01")+field("담당자·용도","owner",required=False)+field("Client ID","client_id")+field("Client Secret","client_secret",typ="password")+'<button>앱 등록</button>'))
    if naver:
        extra=card("기존 앱으로 네이버 계정 추가",notice("Client ID/Secret은 기존 앱 설정만 재사용하며 액세스 토큰은 복사하지 않습니다.")+form(u,"/account/copy",select("기준 앱","source",[(r["id"],r["label"]) for r in naver])+field("새 계정 표시명","label")+field("담당자·용도","owner",required=False)+'<button>새 계정 슬롯 추가</button>'))
    else:extra=card("다계정 추가","<p>최초 네이버 앱을 등록하면 이곳에 같은 앱으로 새 계정을 추가하는 항목이 활성화됩니다.</p>")
    band=card("네이버 밴드 계정 연동",'<p><a href="https://developers.band.us/" target="_blank" rel="noopener">BAND Developers</a>에서 앱 등록 후 계정 연결로 발급된 토큰을 사용합니다.</p>'+form(u,"/account/new",hidden("platform","band")+field("계정 표시명","label")+field("담당자·용도","owner",required=False)+field("Access Token","access_token",typ="password",hint="본인이 권한을 가진 계정 토큰만 입력")+'<button>밴드 연결 등록</button>'))
    body+='<div class="columns">'+new_naver+extra+'</div>'+band
    return layout("다계정 관리","내부 운영팀 · 네이버 계정별 인증 및 채널 배정",body,u,"/accounts")
def channels(c,u):
    rr=rows(c,"""SELECT t.*,a.name advertiser_name,ac.label account_name FROM channels t JOIN advertisers a ON a.id=t.advertiser JOIN accounts ac ON ac.id=t.account WHERE t.org=? ORDER BY t.id DESC""",(u["org"],))
    body=card("승인 채널",table(["광고주","채널","연동 계정","권한 근거","일일 한도","상태","관리"],[[h(x["advertiser_name"]),h(x["name"])+"<br><small>"+h(PLATS[x["platform"]])+"</small>",h(x["account_name"]),h(x["evidence"]),h(x["daily"]),"활성" if x["active"] else "중지",action(u,"/channel/toggle",x["id"],"중지" if x["active"] else "활성") if u["role"]=="admin" else "-"] for x in rr]))
    if u["role"]=="admin":
        aa=rows(c,"SELECT * FROM advertisers WHERE org=? AND active=1",(u["org"],));ac=rows(c,"SELECT * FROM accounts WHERE org=? AND active=1",(u["org"],))
        if aa and ac:
            body+=card("신규 채널 등록",notice("게시판 글쓰기·광고 홍보 허용을 운영자가 확인한 뒤 등록하세요. 가입 및 등업을 자동화하지 않습니다.")+form(u,"/channel/new",select("광고주","advertiser",[(x["id"],x["name"]) for x in aa])+select("연동 계정","account",[(x["id"],x["label"]+" · "+PLATS[x["platform"]]) for x in ac])+field("채널 표시명","name")+field("카페 clubid / 밴드 band_key","external",hint="카페는 숫자 ID, 밴드는 공식 가입 목록에 표시된 키")+field("카페 menuid","menu",hint="카페만 숫자 게시판 ID 입력, 밴드는 비워둠",required=False)+field("광고 게시 허용 근거","evidence",hint="운영자 허락 또는 게시판 규정 등 확인 근거")+select("채널별 일일 최대 발행","daily",[(1,"1건 (기본)"),(2,"2건"),(3,"3건")])+'<div class="checkrow"><input type="checkbox" name="allowed" value="yes" required><label>이 광고주의 홍보 콘텐츠 게시가 허용됨을 확인했습니다.</label></div><div class="actions"><button>채널 등록</button></div>'))
        else:body+=notice("광고주와 연동 계정을 먼저 등록하세요.")
    return layout("광고매체 관리","홍보 허용 카페 및 밴드를 광고주별로 등록합니다.",body,u,"/channels")
def campaigns(c,u,q):
    rr=campaign_rows(c,u)
    body=card("캠페인 목록",table(["광고주","제목","채널","예약","모드","상태","관리"],[[h(x["advertiser_name"]),h(x["title"]),h(x["n"]),h(stamp(x["scheduled"])),("실발행" if x["mode"]=="live" else "모의"),tag(x["state"]),f'<a class="linkbutton" href="/campaign?id={x["id"]}">상세</a>'] for x in rr]))
    if u["role"] in ("admin","editor"):
        aa=rows(c,"SELECT * FROM advertisers WHERE org=? AND active=1 ORDER BY name",(u["org"],))
        if aa:
            selected=int(q.get("adv",[aa[0]["id"]])[0])
            adv=scope(c,"advertisers",selected,u["org"])
            if not adv["active"]:raise ValueError("중지 광고주입니다.")
            tt=rows(c,"""SELECT t.*,a.label account_name FROM channels t JOIN accounts a ON a.id=t.account WHERE t.org=? AND t.advertiser=? AND t.active=1 AND a.active=1 ORDER BY t.name""",(u["org"],selected))
            check=''.join(f'<label class="checkrow"><input name="channel" value="{x["id"]}" type="checkbox"><span class="details">{h(x["name"])}<small>{h(PLATS[x["platform"]])} · 발행 계정: {h(x["account_name"])} · {h(x["evidence"])}</small></span><span class="chip green">허용 확인</span></label>' for x in tt) or '<div class="empty">승인 채널을 먼저 등록하세요.</div>'
            selector='<form method="get" action="/campaigns"><div class="inline"><div class="grow">'+select("광고주 선택","adv",[(x["id"],x["name"]) for x in aa],selected)+'</div><button class="secondary">선택</button></div></form>'
            when=datetime.fromtimestamp(now()+180,KST).strftime("%Y-%m-%dT%H:%M")
            compose=hidden("advertiser",selected)+'<div class="columns">'+card("새 캠페인",'<p class="sub">광고주: '+h(adv["name"])+'</p>'+field("게시글 제목","title")+'<div class="editor-toolbar"><button type="button" id="photo-button">▧ 사진</button><button type="button" id="link-button">↗ 링크</button><span>본문 작성</span></div>'+textarea("게시글 내용","body",placeholder="내용을 입력해주세요") + '<div class="photo-zone"><label for="photos">사진 첨부 · JPG / PNG · 최대 30장, 합계 30MB</label><input id="photos" name="photos" type="file" accept="image/jpeg,image/png" multiple><div id="photo-preview"></div><p class="sub">카페 전용 사진 첨부 · 본문 내 위치는 네이버에서 결정합니다.</p></div>')+'<div>'+card("배포 대상",check)+card("예약 설정",field("예약 일시 (KST)","scheduled",when,"datetime-local")+select("발행 방식","mode",[("test","모의 발행 (기본)"),("live","실발행 · 관리자 승인 필요")])+'<div class="actions"><button>승인 요청 / 저장</button></div>')+'</div></div>'
            body=card("캠페인 작성",selector)+form(u,"/campaign/new",compose).replace('method="post"','method="post" enctype="multipart/form-data"',1)+body
        else:body=notice("광고주를 먼저 등록하세요.")+body
    return layout("캠페인 관리","광고주별 게시글 작성·대상 선택·예약",body,u,"/campaigns")
def campaign(c,u,id):
    x=scope(c,"campaigns",id,u["org"])
    adv=scope(c,"advertisers",x["advertiser"],u["org"])
    jj=rows(c,"SELECT j.*,t.name,t.evidence,t.platform,ac.label account_name FROM jobs j JOIN channels t ON t.id=j.channel JOIN accounts ac ON ac.id=t.account WHERE j.campaign=? AND j.org=?",(id,u["org"]))
    body=card("게시글 검토",f'<p class="sub">{h(adv["name"])} · {h(stamp(x["scheduled"]))} KST · {("실제 외부 게시" if x["mode"]=="live" else "모의 발행")}</p><h3>{h(x["title"])}</h3><div class="body-preview">{h(x["body"])}</div>'+table(["대상","발행 계정","플랫폼","권한 근거","상태","결과"],[[h(j["name"]),h(j["account_name"]),h(PLATS[j["platform"]]),h(j["evidence"]),tag(j["status"]),h(j["result"])] for j in jj]))
    body+=card("첨부 사진",'<div class="photo-preview">'+''.join(f'<img alt="첨부 사진" src="/campaign/image?id={id}&amp;pos={im["position"]}">' for im in rows(c,"SELECT position FROM campaign_images WHERE campaign=? ORDER BY position",(id,)))+'</div>')
    if x["state"]=="draft" and u["role"]=="admin":
        body+=card("관리자 최종 승인",notice("대상·문구·일시·권한을 확인하세요. 모의 발행은 외부에 글을 올리지 않습니다.")+form(u,"/campaign/approve",hidden("id",id)+'<div class="checkrow"><input type="checkbox" name="confirm" value="yes" required><label>위 콘텐츠와 대상에 대한 발행을 승인합니다.</label></div><div class="actions"><button>승인 및 예약</button></div>'))
    if x["state"] in ("draft","approved") and u["role"]=="admin":
        body+=card("예약 취소",action(u,"/campaign/cancel",id,"미발행 작업 취소","danger"))
    return layout("캠페인 상세","발행 전 검토 및 결과 확인",body,u,"/campaigns")
def team(c,u):
    require(("admin",),u)
    us=rows(c,"SELECT * FROM users WHERE org=? ORDER BY id",(u["org"],))
    o=org(c,u)
    body=card("직원 계정",table(["로그인 ID","역할","상태","관리"],[[h(x["username"]),h(ROLES[x["role"]]),"활성" if x["active"] else "정지",action(u,"/user/toggle",x["id"],"정지" if x["active"] else "활성") if x["id"]!=u["id"] and x["role"]!="admin" else "-"] for x in us]))
    body+='<div class="columns">'+card("직원 계정 추가",form(u,"/user/new",field("로그인 ID","username")+field("초기 비밀번호","password",typ="password",hint="12자 이상")+select("역할","role",[("editor","운영 직원 (작성·승인 요청)"),("viewer","조회 전용")])+'<button>직원 생성</button>'))+card("실발행 제어",notice("실제 발행이 활성화되어 있습니다." if o["live"] else "현재 모의 발행 전용")+form(u,"/org/live",hidden("enabled",0 if o["live"] else 1)+('<div class="checkrow"><input type="checkbox" name="confirm" value="yes" required><label>실발행은 각 캠페인의 최종 승인 후 진행됨을 확인합니다.</label></div>' if not o["live"] else '')+'<div class="actions"><button class="'+("danger" if o["live"] else "")+'">'+("실발행 즉시 중지" if o["live"] else "실발행 허용")+'</button></div>'))+'</div>'
    logs=rows(c,"SELECT a.*,u.username FROM audit a LEFT JOIN users u ON u.id=a.actor WHERE a.org=? ORDER BY a.id DESC LIMIT 25",(u["org"],))
    body+=card("관리 이력",table(["일시","사용자","업무","상세"],[[h(stamp(x["at"])),h(x["username"]),h(x["action"]),h(x["detail"])] for x in logs]))
    return layout("권한·설정","직원 역할, 실발행 제어, 업무 기록",body,u,"/team")
def reports(c,u):return layout("발행 내역","모의 발행·실제 발행·오류를 구분하여 기록합니다.",card("발행 결과",'<p><a class="linkbutton" href="/report.csv">CSV 다운로드 (엑셀 호환)</a></p>'+job_table(c,u)),u,"/reports")
def new_user(c,org_id,username,pw,role):
    username=clean(username,50)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,50}",username):raise ValueError("로그인 ID는 영문·숫자·점·밑줄·하이픈 3~50자입니다.")
    c.execute("INSERT INTO users(org,username,passhash,role,created) VALUES(?,?,?,?,?)",(org_id,username,password_hash(pw),role,now()))
class Handler(BaseHTTPRequestHandler):
    server_version="METAX"
    def log_message(self,*args):pass
    def out(self,body,status=200,typ="text/html; charset=utf-8",headers=()):
        if isinstance(body,str):body=body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type",typ)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        if PUBLIC:self.send_header("Strict-Transport-Security","max-age=31536000")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","same-origin")
        self.send_header("Content-Security-Policy","default-src 'self'; img-src 'self' blob:; style-src 'self'; form-action 'self' https://nid.naver.com; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        for k,v in headers:self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)
    def redirect(self,url,headers=()):
        self.out("",303,headers=[("Location",url),*headers])
    def fail(self,e):
        if isinstance(e,PermissionError):status=403;msg=str(e)
        elif isinstance(e,sqlite3.IntegrityError):status=400;msg="이미 같은 정보가 등록되어 있거나 입력값을 확인해야 합니다."
        elif isinstance(e,(ValueError,APIError)):status=400;msg=str(e)
        else:status=500;msg="처리 오류가 발생했습니다. 설정과 실행 로그를 확인하세요."
        self.out(layout("처리 안내","",notice(msg,"bad")+'<a href="/">홈으로 돌아가기</a>'),status)
    def host_ok(self):return self.headers.get("Host","") in ((urlparse(BASE).netloc,) if PUBLIC else (f"127.0.0.1:{PORT}",f"localhost:{PORT}"))
    def session(self,c):
        cookie=SimpleCookie(self.headers.get("Cookie",""))
        key=cookie.get("mxsid")
        if not key:return None
        return one(c,"""SELECT u.*,s.csrf,s.id session_id,o.name orgname FROM sessions s JOIN users u ON u.id=s.user LEFT JOIN orgs o ON o.id=u.org
          WHERE s.id=? AND s.expires>? AND u.active=1 AND (u.role='platform' OR o.active=1)""",(digest(key.value),now()))
    def operating_user(self,c,u):
        if u["role"]!="platform":return u
        c.execute("BEGIN IMMEDIATE")
        r=one(c,"SELECT o.* FROM internal_workspace w JOIN orgs o ON o.id=w.org WHERE w.id=1")
        if not r:
            name="메타엑스마케팅 본사 (내부 운영)"
            while one(c,"SELECT id FROM orgs WHERE name=?",(name,)):name+=" · 본사"
            oid=c.execute("INSERT INTO orgs(name,created) VALUES(?,?)",(name,now())).lastrowid
            c.execute("INSERT INTO internal_workspace(id,org) VALUES(1,?)",(oid,))
            r=one(c,"SELECT * FROM orgs WHERE id=?",(oid,))
        c.commit()
        if not r["active"]:raise PermissionError("본사 운영 공간이 정지되었습니다.")
        return dict(u,role="admin",org=r["id"],orgname=r["name"],is_platform=True)
    def login_screen(self,msg=""):
        with db() as c:exists=one(c,"SELECT id FROM users LIMIT 1")
        if not exists and PUBLIC:return layout("초기 설정 필요","","서버에서 총괄 관리자를 먼저 생성해야 합니다.")
        if not exists:
            body='<p>첫 총괄 관리자 계정을 생성하세요. 초기 설정은 이 PC에서만 가능합니다.</p><form method="post" action="/setup">'+field("총괄 관리자 ID","username","metaxadmin")+field("비밀번호","password",typ="password",hint="12자 이상")+'<button>초기 설정</button></form>'
            return layout("최초 관리자 설정","",body,msg=msg)
        body='<p>총괄 관리자 또는 대행사에서 발급한 계정으로 로그인하세요.</p><form method="post" action="/login">'+field("로그인 ID","username")+field("비밀번호","password",typ="password")+'<button>로그인</button></form>'
        return layout("서비스 로그인","",body,msg=msg)
    def do_GET(self):
        if not self.host_ok():return self.out("Forbidden",403)
        p=urlparse(self.path);q=parse_qs(p.query);path=p.path
        try:
            if path=="/editor.js":return self.out((STATIC/"editor.js").read_bytes(),typ="application/javascript; charset=utf-8")
            if path=="/style.css":return self.out((STATIC/"style.css").read_bytes(),typ="text/css; charset=utf-8")
            if path=="/favicon.ico":return self.out("",404)
            with db() as c:
                u=self.session(c)
                if not u:return self.out(self.login_screen())
                if path=="/agencies":
                    require(("platform",),u)
                    return self.out(dashboard(c,u))
                if path!="/profile":u=self.operating_user(c,u)
                if path=="/campaign/image":
                    cid=int(q.get("id",["0"])[0]);scope(c,"campaigns",cid,u["org"])
                    im=one(c,"SELECT mime,data FROM campaign_images WHERE campaign=? AND position=?",(cid,int(q.get("pos",["0"])[0])))
                    if not im:return self.out("Not found",404)
                    return self.out(im["data"],typ=im["mime"])
                if path=="/oauth/naver":
                    require(("admin",),u)
                    state=q.get("state",[""])[0]
                    s=one(c,"SELECT * FROM oauth_states WHERE state=? AND org=? AND user=? AND expires>?",(digest(state),u["org"],u["id"],now()))
                    if not s:raise PermissionError("유효하지 않은 인증 요청입니다.")
                    c.execute("DELETE FROM oauth_states WHERE state=?",(digest(state),));c.commit()
                    code=q.get("code",[""])[0]
                    if not code:raise ValueError("인증이 취소되었거나 코드가 없습니다.")
                    a=scope(c,"accounts",s["account"],u["org"])
                    if not a["active"]:raise ValueError("중지 계정입니다.")
                    obj=naver_exchange(decrypt(a["secret"]),grant_type="authorization_code",code=code,state=state,redirect_uri=CALLBACK)
                    bind_naver_identity(c,a["id"],u["org"],obj)
                    audit(c,u,"네이버 인증","계정 "+str(a["id"]))
                    return self.redirect("/accounts")
                if path=="/":
                    return self.out(dashboard(c,u))
                if path=="/profile":
                    return self.out(layout("내 계정","초기 비밀번호를 변경하세요.",card("비밀번호 변경",form(u,"/profile/password",field("현재 비밀번호","old",typ="password")+field("새 비밀번호","new",typ="password",hint="12자 이상")+'<button>변경 후 다시 로그인</button>')),u,"/profile"))
                if u["role"]=="platform":raise PermissionError("총괄 관리자는 대행사 내부 콘텐츠에 접근하지 않습니다.")
                if path=="/advertisers":page=advertisers(c,u)
                elif path=="/accounts":page=accounts(c,u)
                elif path=="/channels":page=channels(c,u)
                elif path=="/campaigns":page=campaigns(c,u,q)
                elif path=="/campaign":page=campaign(c,u,int(q.get("id",["0"])[0]))
                elif path=="/team":page=team(c,u)
                elif path=="/reports":page=reports(c,u)
                elif path=="/band/list":
                    require(("admin",),u)
                    a=scope(c,"accounts",int(q.get("id",["0"])[0]),u["org"])
                    if a["platform"]!="band" or not a["active"]:raise ValueError("활성 밴드 계정이 필요합니다.")
                    rr=band_bands(decrypt(a["secret"]))
                    page=layout("가입 밴드 조회","가입 여부가 광고 게시 허용을 의미하지는 않습니다.",card("조회 결과",table(["밴드명","band_key","멤버 수"],[[h(r.get("name")),h(r.get("band_key")),h(r.get("member_count"))] for r in rr])),u,"/accounts")
                elif path=="/report.csv":
                    out=io.StringIO();w=csv.writer(out);w.writerow(["광고주","플랫폼","발행 계정","채널","제목","예약(KST)","모드","상태","결과","URL"])
                    def safe(v):
                        s=str(v or "")
                        return "'"+s if s.lstrip().startswith(("=","+","-","@")) else s
                    for j in jrows(c,u):w.writerow(map(safe,[j["advertiser_name"],PLATS[j["platform"]],j["account_name"],j["channel_name"],j["title"],stamp(j["scheduled"]),j["mode"],STATUS.get(j["status"]),j["result"],j["url"]]))
                    return self.out(out.getvalue().encode("utf-8-sig"),typ="text/csv; charset=utf-8",headers=[("Content-Disposition",'attachment; filename="metax_publish_report.csv"')])
                else:return self.out("Not found",404)
                return self.out(page)
        except Exception as e:return self.fail(e)
    def do_POST(self):
        if not self.host_ok():return self.out("Forbidden",403)
        origin=self.headers.get("Origin")
        expected=BASE if PUBLIC else "http://"+self.headers.get("Host","")
        # same-origin referrer policy preserves Origin on browser form POSTs.
        # Never accept null/missing Origin or a different host, even on loopback.
        if origin != expected or self.headers.get("Sec-Fetch-Site") in ("cross-site","same-site"):
            return self.out(layout("접근 요청 차단","",notice("정상적인 접속 주소에서 다시 시도해 주세요. 브라우저 주소창에서 프로그램을 다시 열어 주세요.","bad")+'<a href="/">처음 화면으로 돌아가기</a>'),403)
        try:
            n=int(self.headers.get("Content-Length","0"))
            p=urlparse(self.path).path; ct=self.headers.get("Content-Type",""); images=[]
            if p=="/campaign/new" and ct.startswith("multipart/form-data"):
                if not 0<n<=31*1024*1024:raise ValueError("사진 합계 30MB 제한")
                msg=BytesParser(policy=email_policy).parsebytes(b"Content-Type: "+ct.encode()+b"\r\nMIME-Version: 1.0\r\n\r\n"+self.rfile.read(n));f={}
                for part in msg.iter_parts():
                    name=part.get_param("name",header="content-disposition"); raw=part.get_payload(decode=True) or b""
                    if name=="photos":
                        if not raw:continue
                        if len(images)>=30 or sum(len(x[1]) for x in images)+len(raw)>30*1024*1024:raise ValueError("사진 최대 30장, 합계 30MB")
                        try:
                            with Image.open(io.BytesIO(raw)) as im:
                                if im.format not in ("JPEG","PNG") or im.width*im.height>20000000:raise ValueError()
                                im.verify()
                                mime="image/jpeg" if im.format=="JPEG" else "image/png"
                        except Exception:raise ValueError("정상 JPG/PNG 사진만 허용합니다 (최대 2천만 픽셀).")
                        images.append((mime,raw))
                    elif name:f.setdefault(name,[]).append(raw.decode("utf-8"))
            else:
                if n<0 or n>150000:raise ValueError("요청 크기 제한")
                if not ct.startswith("application/x-www-form-urlencoded"):raise ValueError("지원하지 않는 양식")
                f=parse_qs(self.rfile.read(n).decode("utf-8"),keep_blank_values=True)
            with db() as c:
                if p=="/setup":
                    if PUBLIC:raise PermissionError("서버의 CLI 초기 설정이 필요합니다.")
                    c.execute("BEGIN IMMEDIATE")
                    if one(c,"SELECT id FROM users LIMIT 1"):raise PermissionError("설정이 이미 완료되었습니다.")
                    new_user(c,None,value(f,"username"),value(f,"password"),"platform")
                    c.commit();return self.redirect("/")
                if p=="/login":
                    # Fixed delay mitigates rapid password guesses on this local-only service.
                    with LOGIN_LOCK:
                        LOGIN_TRIES[:]=[x for x in LOGIN_TRIES if x>now()-60]
                        if len(LOGIN_TRIES)>=30:return self.out(self.login_screen("로그인 요청이 많습니다. 잠시 후 다시 시도하세요."),429)
                        LOGIN_TRIES.append(now())
                    time.sleep(.5)
                    username=value(f,"username").strip();pw=value(f,"password")
                    u=one(c,"SELECT * FROM users WHERE username=? AND active=1",(username,))
                    if not u or len(pw)>128 or not verify_password(pw,u["passhash"]):return self.out(self.login_screen("로그인 정보가 올바르지 않습니다."),401)
                    if u["role"]!="platform" and not one(c,"SELECT id FROM orgs WHERE id=? AND active=1",(u["org"],)):return self.out(self.login_screen("대행사 계정이 중지되었습니다."),403)
                    token=secrets.token_urlsafe(32)
                    c.execute("DELETE FROM sessions WHERE expires<?",(now(),))
                    c.execute("INSERT INTO sessions VALUES(?,?,?,?)",(digest(token),u["id"],secrets.token_urlsafe(24),now()+8*3600))
                    c.commit();return self.redirect("/",[("Set-Cookie",f"mxsid={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=28800"+("; Secure" if PUBLIC else ""))])
                u=self.session(c)
                if not u or not hmac.compare_digest(value(f,"csrf"),u["csrf"]):raise PermissionError("다시 로그인 후 요청하세요.")
                if p=="/logout":
                    c.execute("DELETE FROM sessions WHERE id=?",(u["session_id"],))
                    c.commit();return self.redirect("/",[("Set-Cookie","mxsid=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"+("; Secure" if PUBLIC else ""))])
                if p=="/profile/password":
                    if not verify_password(value(f,"old"),u["passhash"]):raise PermissionError("현재 비밀번호가 일치하지 않습니다.")
                    c.execute("UPDATE users SET passhash=? WHERE id=?",(password_hash(value(f,"new")),u["id"]))
                    c.execute("DELETE FROM sessions WHERE user=?",(u["id"],))
                    c.commit();return self.redirect("/")
                if u["role"]=="platform" and p in ("/org/new","/org/toggle"):
                    if p=="/org/new":
                        c.execute("INSERT INTO orgs(name,created) VALUES(?,?)",(clean(value(f,"name")),now()))
                        oid=c.execute("SELECT last_insert_rowid()").fetchone()[0]
                        new_user(c,oid,value(f,"username"),value(f,"password"),"admin");audit(c,u,"대행사 개설",oid,oid)
                    elif p=="/org/toggle":
                        oid=num(f,"id")
                        if one(c,"SELECT id FROM internal_workspace WHERE org=?",(oid,)):raise PermissionError("본사 운영 공간은 정지할 수 없습니다.")
                        c.execute("UPDATE orgs SET active=1-active, live=0 WHERE id=?",(oid,))
                        c.execute("UPDATE jobs SET status='blocked',finished=?,result='대행사 운영 설정 변경' WHERE org=? AND status='queued'",(now(),oid))
                        audit(c,u,"대행사 상태 변경",oid,oid)
                    else:raise PermissionError("총괄 전용 관리 기능만 사용할 수 있습니다.")
                    c.commit();return self.redirect("/agencies")
                if p in ("/org/new","/org/toggle"):raise PermissionError("총괄 관리자 전용 기능입니다.")
                u=self.operating_user(c,u)
                oid=u["org"]
                if p=="/campaign/new":
                    require(("admin","editor"),u)
                    adv=scope(c,"advertisers",num(f,"advertiser"),oid)
                    if not adv["active"]:raise ValueError("광고주가 비활성 상태입니다.")
                    channels=list(set(map(int,getlist(f,"channel"))))
                    if not 1<=len(channels)<=MAX_BATCH:raise ValueError(f"승인 채널을 1~{MAX_BATCH}개 선택하세요.")
                    seen=set()
                    for tid in channels:
                        t=scope(c,"channels",tid,oid)
                        a=scope(c,"accounts",t["account"],oid)
                        if not t["active"] or not a["active"] or t["advertiser"]!=adv["id"]:raise PermissionError("해당 광고주에 등록된 활성 채널만 선택할 수 있습니다.")
                        if images and t["platform"]!="cafe":raise ValueError("사진은 카페 채널만 지원합니다.")
                        key=(t["platform"],t["external"],t["menu"])
                        if key in seen:raise ValueError("동일 게시판은 한 번만 선택하세요.")
                        seen.add(key)
                    title=clean(value(f,"title"),200);body=clean(value(f,"body"),15000)
                    when=parse_time(value(f,"scheduled"));mode=value(f,"mode")
                    if not now()-60<=when<=now()+365*86400:raise ValueError("예약 시간은 현재부터 1년 이내로 지정하세요.")
                    if mode not in ("test","live"):raise ValueError("모드 확인")
                    c.execute("INSERT INTO campaigns(org,advertiser,title,body,scheduled,mode,creator,created) VALUES(?,?,?,?,?,?,?,?)",(oid,adv["id"],title,body,when,mode,u["id"],now()))
                    cid=c.execute("SELECT last_insert_rowid()").fetchone()[0];fp=digest(title.strip()+"\n"+body.strip())
                    c.executemany("INSERT INTO campaign_images(campaign,position,mime,data) VALUES(?,?,?,?)",[(cid,i,m,d) for i,(m,d) in enumerate(images)])
                    c.executemany("INSERT INTO jobs(org,campaign,channel,fingerprint) VALUES(?,?,?,?)",[(oid,cid,t,fp) for t in channels])
                    audit(c,u,"캠페인 작성",cid)
                    c.commit();return self.redirect(f"/campaign?id={cid}")
                require(("admin",),u)
                if p=="/advertiser/new":
                    c.execute("INSERT INTO advertisers(org,name,memo) VALUES(?,?,?)",(oid,clean(value(f,"name")),value(f,"memo")[:500]));audit(c,u,"광고주 등록",value(f,"name"));c.commit();return self.redirect("/advertisers")
                if p=="/advertiser/toggle":
                    r=scope(c,"advertisers",num(f,"id"),oid);c.execute("UPDATE advertisers SET active=1-active WHERE id=?",(r["id"],));audit(c,u,"광고주 상태 변경",r["id"]);c.commit();return self.redirect("/advertisers")
                if p in ("/account/new","/account/copy"):
                    platform=value(f,"platform") if p=="/account/new" else "cafe"
                    label=clean(value(f,"label"))
                    if one(c,"SELECT id FROM accounts WHERE org=? AND lower(label)=lower(?)",(oid,label)):raise ValueError("동일한 계정 표시명이 이미 등록되어 있습니다.")
                    owner=value(f,"owner")[:200]
                    if p=="/account/copy":
                        source=scope(c,"accounts",num(f,"source"),oid)
                        if source["platform"]!="cafe" or not source["active"]:raise ValueError("활성 네이버 앱을 선택하세요.")
                        template=decrypt(source["secret"])
                        secret={"client_id":template["client_id"],"client_secret":template["client_secret"]}
                    elif platform=="cafe":secret={"client_id":clean(value(f,"client_id"),250),"client_secret":clean(value(f,"client_secret"),500)}
                    elif platform=="band":secret={"access_token":clean(value(f,"access_token"),2000)}
                    else:raise ValueError("지원하지 않는 API")
                    c.execute("INSERT INTO accounts(org,platform,label,secret,owner) VALUES(?,?,?,?,?)",(oid,platform,label,encrypt(secret),owner));audit(c,u,"계정 연결 등록",platform+" · "+label);c.commit();return self.redirect("/accounts")
                if p=="/account/toggle":
                    r=scope(c,"accounts",num(f,"id"),oid);c.execute("UPDATE accounts SET active=1-active WHERE id=?",(r["id"],));audit(c,u,"계정 상태 변경",r["id"]);c.commit();return self.redirect("/accounts")
                if p=="/oauth/start":
                    a=scope(c,"accounts",num(f,"id"),oid)
                    if DEMO:raise PermissionError("데모에서는 외부 인증이 차단됩니다.")
                    if a["platform"]!="cafe" or not a["active"]:raise ValueError("활성 카페 계정이 필요합니다.")
                    state=secrets.token_urlsafe(32)
                    c.execute("DELETE FROM oauth_states WHERE expires<?",(now(),))
                    c.execute("INSERT INTO oauth_states VALUES(?,?,?,?,?)",(digest(state),oid,u["id"],a["id"],now()+600))
                    c.commit();return self.redirect(naver_auth_url(decrypt(a["secret"]),state))
                if p=="/channel/new":
                    adv=scope(c,"advertisers",num(f,"advertiser"),oid);a=scope(c,"accounts",num(f,"account"),oid)
                    if not adv["active"] or not a["active"] or value(f,"allowed")!="yes":raise PermissionError("활성 광고주 및 계정과 홍보 허용 확인이 필요합니다.")
                    external=clean(value(f,"external"),200);menu=value(f,"menu").strip()
                    if a["platform"]=="cafe":
                        if not re.fullmatch(r"[0-9]{1,15}",external) or not re.fullmatch(r"[0-9]{1,15}",menu):raise ValueError("카페 ID와 게시판 ID는 숫자입니다.")
                    else:
                        if menu or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}",external):raise ValueError("밴드 키를 확인하고 카페 메뉴 ID를 비워주세요.")
                    daily=num(f,"daily")
                    if daily not in (1,2,3):raise ValueError("채널 일일 제한은 1~3건")
                    c.execute("INSERT INTO channels(org,advertiser,account,platform,name,external,menu,evidence,daily) VALUES(?,?,?,?,?,?,?,?,?)",(oid,adv["id"],a["id"],a["platform"],clean(value(f,"name")),external,menu,clean(value(f,"evidence"),500),daily));audit(c,u,"채널 승인 등록",value(f,"name"));c.commit();return self.redirect("/channels")
                if p=="/channel/toggle":
                    r=scope(c,"channels",num(f,"id"),oid);c.execute("UPDATE channels SET active=1-active WHERE id=?",(r["id"],));audit(c,u,"채널 상태 변경",r["id"]);c.commit();return self.redirect("/channels")
                if p=="/campaign/approve":
                    x=scope(c,"campaigns",num(f,"id"),oid)
                    if x["state"]!="draft" or value(f,"confirm")!="yes":raise ValueError("승인 대기 캠페인과 확인 체크가 필요합니다.")
                    if x["scheduled"]<now()-60:raise ValueError("예약 시각이 지났습니다. 새 캠페인을 등록하세요.")
                    if x["mode"]=="live" and not org(c,u)["live"]:raise ValueError("실발행 허용 설정을 먼저 확인하세요.")
                    if x["mode"]=="live" and one(c,"SELECT j.id FROM jobs j JOIN channels t ON t.id=j.channel JOIN accounts a ON a.id=t.account WHERE j.campaign=? AND t.platform='cafe' AND a.provider_fp='' LIMIT 1",(x["id"],)):
                        raise ValueError("선택한 네이버 계정의 개별 인증을 완료한 후 승인하세요.")
                    c.execute("UPDATE campaigns SET state='approved',approver=? WHERE id=? AND state='draft'",(u["id"],x["id"]))
                    c.execute("UPDATE jobs SET status='queued' WHERE campaign=? AND status='draft'",(x["id"],))
                    audit(c,u,"캠페인 승인",x["id"]);c.commit();return self.redirect(f"/campaign?id={x['id']}")
                if p=="/campaign/cancel":
                    x=scope(c,"campaigns",num(f,"id"),oid)
                    c.execute("UPDATE campaigns SET state='cancelled' WHERE id=?",(x["id"],))
                    c.execute("UPDATE jobs SET status='cancelled',finished=?,result='관리자 취소' WHERE campaign=? AND status IN ('draft','queued')",(now(),x["id"]));audit(c,u,"캠페인 취소",x["id"]);c.commit();return self.redirect(f"/campaign?id={x['id']}")
                if p=="/user/new":
                    role=value(f,"role")
                    if role not in ("editor","viewer"):raise PermissionError("직원 역할 확인")
                    new_user(c,oid,value(f,"username"),value(f,"password"),role);audit(c,u,"직원 추가",value(f,"username"));c.commit();return self.redirect("/team")
                if p=="/user/toggle":
                    r=scope(c,"users",num(f,"id"),oid)
                    if r["role"]=="admin":raise PermissionError("관리자 계정은 정지할 수 없습니다.")
                    c.execute("UPDATE users SET active=1-active WHERE id=?",(r["id"],));c.execute("DELETE FROM sessions WHERE user=?",(r["id"],));audit(c,u,"직원 상태 변경",r["id"]);c.commit();return self.redirect("/team")
                if p=="/org/live":
                    enabled=num(f,"enabled")
                    if DEMO and enabled:raise PermissionError("데모는 모의 발행 전용입니다.")
                    if enabled not in (0,1) or (enabled and value(f,"confirm")!="yes"):raise ValueError("실발행 확인이 필요합니다.")
                    c.execute("UPDATE orgs SET live=? WHERE id=?",(enabled,oid))
                    if not enabled:c.execute("UPDATE jobs SET status='blocked',finished=?,result='관리자 실발행 중지' WHERE org=? AND status='queued' AND campaign IN (SELECT id FROM campaigns WHERE mode='live')",(now(),oid))
                    audit(c,u,"실발행 설정",enabled);c.commit();return self.redirect("/team")
                raise ValueError("지원하지 않는 요청")
        except Exception as e:return self.fail(e)
def scheduler():
    while True:
        try:busy=run_job()
        except Exception:
            # Never dump credentials or remote URLs into logs.
            print("Scheduler error; inspect database state.",flush=True);busy=False
        time.sleep(1 if busy else 4)
def recover_platform_admin():
    # Operator-only recovery via Railway environment, never an HTTP endpoint.
    request=os.environ.get("METAX_ADMIN_RESET_ID", "")
    if not request:return
    if not CLOUD:raise SystemExit("Admin reset requires Railway environment.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}",request):raise SystemExit("Invalid admin reset ID.")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("CREATE TABLE IF NOT EXISTS admin_recovery(id TEXT PRIMARY KEY, applied INTEGER NOT NULL)")
        if one(c,"SELECT id FROM admin_recovery WHERE id=?",(request,)):
            print("METAX V1.5.1: recovery ID already used; use a new ID.",flush=True)
            return
        username=os.environ.get("METAX_BOOTSTRAP_USER", "metaxadmin")
        pw=os.environ.get("METAX_BOOTSTRAP_PASSWORD", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,50}",username):raise SystemExit("Invalid recovery username.")
        if not 12<=len(pw)<=128:raise SystemExit("Recovery password must be 12–128 characters.")
        u=one(c,"SELECT * FROM users WHERE username=? AND role='platform'",(username,))
        if not u:
            candidates=rows(c,"SELECT * FROM users WHERE role='platform'")
            if len(candidates)!=1 or one(c,"SELECT id FROM users WHERE username=?",(username,)):
                raise SystemExit("Recovery target ambiguous or username already occupied.")
            u=candidates[0]
            c.execute("UPDATE users SET username=? WHERE id=?",(username,u["id"]))
        c.execute("UPDATE users SET passhash=?,active=1 WHERE id=?",(password_hash(pw),u["id"]))
        c.execute("DELETE FROM sessions WHERE user=?",(u["id"],))
        audit(c,u,"Platform administrator recovery","Operator-authorized password reset")
        c.execute("INSERT INTO admin_recovery VALUES(?,?)",(request,now()))
    with db() as c:
        check=one(c,"SELECT * FROM users WHERE username=? AND role='platform' AND active=1",(username,))
        if not check or not verify_password(pw,check["passhash"]):raise SystemExit("Recovery verification failed.")
    print("METAX V1.5.1: administrator credential verification PASS",flush=True)
    print("Platform administrator recovery applied. Remove reset ID and bootstrap password from Railway Variables.",flush=True)

def main():
    if CLOUD and (not PUBLIC or os.environ.get("METAX_DATA") != "/data" or not os.path.ismount("/data")):
        raise SystemExit("Railway requires HTTPS public domain and persistent volume mounted at /data.")
    init()
    if "--init-admin" in sys.argv:
        with db() as c:
            if one(c,"SELECT id FROM users LIMIT 1"):raise SystemExit("Administrator already exists.")
            name=input("Platform admin username: ")
            pw=getpass.getpass("Password (12+ characters): ")
            new_user(c,None,name,pw,"platform")
        print("Created platform administrator.")
        return
    if PUBLIC:
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if CLOUD and not one(c,"SELECT id FROM users LIMIT 1"):
                pw=os.environ.get("METAX_BOOTSTRAP_PASSWORD", "")
                if not 12<=len(pw)<=128: raise SystemExit("Set METAX_BOOTSTRAP_PASSWORD (12–128 characters).")
                new_user(c,None,os.environ.get("METAX_BOOTSTRAP_USER","metaxadmin"),pw,"platform")
            if not one(c,"SELECT id FROM users WHERE role='platform' LIMIT 1"):
                raise SystemExit("Run python app.py --init-admin before enabling public HTTPS mode.")
    print("METAX V1.5.1 starting",flush=True)
    recover_platform_admin()
    server=ThreadingHTTPServer(("0.0.0.0" if CLOUD else "127.0.0.1",PORT),Handler)
    print(f"METAX Community Studio: {BASE}\nLocal data: {ROOT}\nKeep this window open for reservations.",flush=True)
    threading.Thread(target=scheduler,daemon=True).start()
    if not CLOUD and "--no-browser" not in sys.argv:
        try:webbrowser.open(BASE)
        except Exception:pass
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=="__main__":main()
