"""Create an isolated local demonstration workspace with fictional content."""
import os
from pathlib import Path
import sys
os.environ["METAX_DATA"]=str(Path(os.environ.get("LOCALAPPDATA",Path.home()))/"METAX_Community_Internal_DEMO")
os.environ["METAX_PORT"]="8771"
os.environ["METAX_DEMO"]="1"
os.environ.pop("METAX_BASE_URL",None)
from core import *
from app import new_user,main
def setup_demo():
    init()
    with db() as c:
        if one(c,"SELECT id FROM users LIMIT 1"):return
        c.execute("INSERT INTO orgs(name,created) VALUES(?,?)",("메타엑스 내부 운영팀 (데모)",now()))
        oid=c.execute("SELECT last_insert_rowid()").fetchone()[0]
        new_user(c,None,"demo_platform","DemoPreview123!","platform")
        new_user(c,oid,"demo_agency","DemoPreview123!","admin")
        new_user(c,oid,"demo_staff","DemoPreview123!","editor")
        c.execute("INSERT INTO advertisers(org,name,memo) VALUES(?,?,?)",(oid,"예시 광고주","실제 업체가 아닌 테스트용"))
        aid=c.execute("SELECT last_insert_rowid()").fetchone()[0]
        for plat in ("cafe","band"):
            for k in range(1,4 if plat=="cafe" else 3):
                label=("네이버 운영 " if plat=="cafe" else "밴드 운영 ")+f"{k:02}"
                fake_app={"client_id":"demo-app","client_secret":"demo-only"} if plat=="cafe" else {}
                c.execute("INSERT INTO accounts(org,platform,label,secret,owner) VALUES(?,?,?,?,?)",(oid,plat,label,encrypt(fake_app),"내부팀 데모 담당 "+str(k)))
                acc=c.execute("SELECT last_insert_rowid()").fetchone()[0]
                c.execute("INSERT INTO channels(org,advertiser,account,platform,name,external,menu,evidence,daily) VALUES(?,?,?,?,?,?,?,?,?)",(oid,aid,acc,plat,("테스트 카페 " if plat=="cafe" else "테스트 밴드 ")+str(k),str(100+k),"1" if plat=="cafe" else "","데모용 승인 예시",1))
if __name__=="__main__":
    setup_demo()
    print("DEMO ONLY — login: demo_agency / DemoPreview123!")
    main()
