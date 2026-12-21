"""Offline integration tests. No live calls or external posts."""
import os,tempfile,unittest,threading,time,re,http.cookiejar,urllib.request,urllib.error
from urllib.parse import urlencode
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
TMP=tempfile.TemporaryDirectory()
os.environ["METAX_DATA"]=TMP.name
os.environ["METAX_PORT"]="18768"
import app
import core

def browser():return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def get(b,path="/"):
    return b.open(core.BASE+path).read().decode()
def csrf(b):
    return re.search(r'name="csrf" value="([^"]+)"',get(b)).group(1)
def post(b,path,data,auth=True):
    if auth:data={"csrf":csrf(b),**data}
    req=urllib.request.Request(core.BASE+path,data=urlencode(data,doseq=True).encode(),headers={"Origin":core.BASE,"Content-Type":"application/x-www-form-urlencoded"})
    try:
        with b.open(req) as resp:return resp.status,resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:return e.code,e.read().decode()
def login(name,pw):
    b=browser();status,_=post(b,"/login",{"username":name,"password":pw},False)
    assert status==200
    return b
class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        core.init()
        cls.server=app.ThreadingHTTPServer(("127.0.0.1",core.PORT),app.Handler)
        threading.Thread(target=cls.server.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close()
    def test_lifecycle_and_isolation(self):
        pw="StrongPassword123!"
        b=browser()
        with b.open(core.BASE+"/") as response:
            self.assertEqual(response.headers["Referrer-Policy"],"same-origin")
        for origin in (None,"null","https://evil.example",f"http://localhost:{core.PORT}"):
            headers={"Content-Type":"application/x-www-form-urlencoded"}
            if origin is not None:headers["Origin"]=origin
            req=urllib.request.Request(core.BASE+"/setup",data=urlencode({"username":"bad","password":pw}).encode(),headers=headers)
            with self.assertRaises(urllib.error.HTTPError) as err:b.open(req)
            self.assertEqual(err.exception.code,403)
        with core.db() as c:self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0],0)
        self.assertEqual(post(b,"/setup",{"username":"platform","password":pw},False)[0],200)
        superadmin=login("platform",pw)
        for n in ("a","b"):
            self.assertEqual(post(superadmin,"/org/new",{"name":"Agency "+n,"username":"admin_"+n,"password":pw})[0],200)
        a=login("admin_a",pw);b=login("admin_b",pw)
        self.assertIn("Agency a",get(a));self.assertNotIn("Agency b",get(a))
        self.assertEqual(post(a,"/advertiser/new",{"name":"Secret Advertiser","memo":"A only"})[0],200)
        self.assertEqual(post(b,"/advertiser/new",{"name":"B Advertiser","memo":"B only"})[0],200)
        self.assertNotIn("Secret Advertiser",get(b,"/advertisers"))
        self.assertEqual(post(a,"/account/new",{"platform":"band","label":"Test account","access_token":"fake-secret"})[0],200)
        self.assertNotIn("fake-secret",get(a,"/accounts"))
        with core.db() as c:
            aid=c.execute("SELECT id FROM advertisers WHERE name='Secret Advertiser'").fetchone()[0]
            acct=c.execute("SELECT id FROM accounts LIMIT 1").fetchone()[0]
            self.assertNotIn("fake-secret",c.execute("SELECT secret FROM accounts").fetchone()[0])
        self.assertEqual(post(a,"/channel/new",{"advertiser":aid,"account":acct,"name":"Approved test band","external":"test_key","menu":"","daily":1,"evidence":"Owner permission","allowed":"yes"})[0],200)
        self.assertEqual(post(b,"/advertiser/toggle",{"id":aid})[0],403)
        with core.db() as c:ch=c.execute("SELECT id FROM channels").fetchone()[0]
        self.assertEqual(post(a,"/user/new",{"username":"staff_a","password":pw,"role":"editor"})[0],200)
        editor=login("staff_a",pw)
        when=datetime.fromtimestamp(core.now()+30,core.KST).strftime("%Y-%m-%dT%H:%M")
        self.assertEqual(post(editor,"/campaign/new",{"advertiser":aid,"channel":ch,"title":"Test campaign","body":"Test content","scheduled":when,"mode":"test"})[0],200)
        with core.db() as c:cid=c.execute("SELECT id FROM campaigns").fetchone()[0]
        self.assertEqual(post(editor,"/campaign/approve",{"id":cid,"confirm":"yes"})[0],403)
        self.assertEqual(post(a,"/campaign/approve",{"id":cid,"confirm":"yes"})[0],200)
        with core.db() as c:c.execute("UPDATE campaigns SET scheduled=? WHERE id=?",(core.now()-1,cid))
        with patch("core.request_json",side_effect=AssertionError("Dry run must not call API")):
            self.assertTrue(core.run_job())
        with core.db() as c:self.assertEqual(c.execute("SELECT status FROM jobs").fetchone()[0],"test")
        self.assertIn("모의 완료",get(a,"/reports"))
        self.assertNotIn("Test campaign",get(b,"/reports"))
        self.assertIn("Test campaign",get(a,"/report.csv"))
        self.assertEqual(post(a,"/org/live",{"enabled":"1","confirm":"yes"})[0],200)
        self.assertEqual(post(editor,"/campaign/new",{"advertiser":aid,"channel":ch,"title":"Live test","body":"Mock API only","scheduled":when,"mode":"live"})[0],200)
        with core.db() as c:cid=c.execute("SELECT max(id) FROM campaigns").fetchone()[0]
        self.assertEqual(post(a,"/campaign/approve",{"id":cid,"confirm":"yes"})[0],200)
        with core.db() as c:c.execute("UPDATE campaigns SET scheduled=? WHERE id=?",(core.now()-1,cid))
        with patch("core.request_json",return_value={"result_code":1,"result_data":{"post_key":"mock_post"}}) as mocked:
            self.assertTrue(core.run_job());self.assertIn("post/create",mocked.call_args.args[0]);self.assertEqual(mocked.call_args.args[1]["do_push"],"false")
        with core.db() as c:self.assertEqual(c.execute("SELECT status FROM jobs ORDER BY id DESC").fetchone()[0],"sent")
    def test_workspace_platform(self):
        pw="StrongPassword123!"
        root=login("platform",pw)
        page=get(root)
        for label in ("네이버 카페","네이버 밴드","대행사 관리","광고매체 관리","광고계정 연동"):
            self.assertIn(label,page)
        self.assertEqual(post(root,"/advertiser/new",{"name":"HQ only","memo":""})[0],200)
        self.assertIn("HQ only",get(root,"/advertisers"))
        self.assertNotIn("Secret Advertiser",get(root,"/advertisers"))
        a=login("admin_a",pw)
        self.assertNotIn("HQ only",get(a,"/advertisers"))
        self.assertEqual(post(a,"/org/new",{"name":"Unauthorized","username":"baduser","password":pw})[0],403)
        self.assertIn("대행사 신규 개설",get(root,"/agencies"))
        with core.db() as c:
            oid=core.one(c,"SELECT org FROM internal_workspace WHERE id=1")["org"]
        self.assertEqual(post(root,"/org/toggle",{"id":oid})[0],403)
        self.assertIn("HQ only",get(login("platform",pw),"/advertisers"))
    def test_multi_account_isolation(self):
        pw="StrongPassword123!"
        root=login("platform",pw)
        self.assertEqual(post(root,"/org/new",{"name":"Multi Account","username":"multi_admin","password":pw})[0],200)
        b=login("multi_admin",pw)
        self.assertEqual(post(b,"/account/new",{"platform":"cafe","label":"네이버 운영 01","client_id":"mock-app","client_secret":"mock-secret","owner":"영업1팀"})[0],200)
        with core.db() as c:
            org=c.execute("SELECT id FROM orgs WHERE name='Multi Account'").fetchone()[0]
            first=c.execute("SELECT id FROM accounts WHERE org=?",(org,)).fetchone()[0]
        self.assertEqual(post(b,"/account/copy",{"source":first,"label":"네이버 운영 02","owner":"영업2팀"})[0],200)
        with core.db() as c:
            a,z=c.execute("SELECT * FROM accounts WHERE org=? ORDER BY id",(org,)).fetchall()
            self.assertEqual(core.decrypt(z["secret"]),{"client_id":"mock-app","client_secret":"mock-secret"})
            self.assertNotEqual(a["id"],z["id"])
        self.assertEqual(post(b,"/account/copy",{"source":first,"label":"네이버 운영 02"})[0],400)
        one={"client_id":"mock-app","client_secret":"mock-secret","access_token":"token-one","expires":core.now()+3600}
        two={**one,"access_token":"token-two"}
        def fake_profile(url,params=None,headers=None,method="GET"):
            return {"resultcode":"00","response":{"id":headers["Authorization"].split()[-1]}}
        with patch("core.request_json",side_effect=fake_profile):
            with core.db() as c:core.bind_naver_identity(c,a["id"],org,one)
            with self.assertRaises(ValueError):
                with core.db() as c:core.bind_naver_identity(c,z["id"],org,one)
            with core.db() as c:core.bind_naver_identity(c,z["id"],org,two)
            with self.assertRaises(PermissionError):
                with core.db() as c:core.bind_naver_identity(c,a["id"],org,two)
        self.assertIn("auth_type=reauthenticate",core.naver_auth_url(one,"state"))
        self.assertIn("네이버 운영 01",get(b,"/accounts"));self.assertIn("네이버 운영 02",get(b,"/accounts"));self.assertNotIn("token-one",get(b,"/accounts"))
        self.assertEqual(post(b,"/advertiser/new",{"name":"Multi test"})[0],200)
        with core.db() as c:aid=c.execute("SELECT id FROM advertisers WHERE org=?",(org,)).fetchone()[0]
        for i,a_id in enumerate((a["id"],z["id"])):
            self.assertEqual(post(b,"/channel/new",{"advertiser":aid,"account":a_id,"name":f"channel {i}","external":str(1001+i),"menu":"1","daily":1,"evidence":"test permission","allowed":"yes"})[0],200)
        with core.db() as c:chs=[r["id"] for r in c.execute("SELECT id FROM channels WHERE org=? ORDER BY id",(org,))]
        self.assertIn("발행 계정: 네이버 운영 01",get(b,"/campaigns"))
        self.assertEqual(post(b,"/org/live",{"enabled":1,"confirm":"yes"})[0],200)
        when=datetime.fromtimestamp(core.now()+60,core.KST).strftime("%Y-%m-%dT%H:%M")
        self.assertEqual(post(b,"/campaign/new",{"advertiser":aid,"channel":chs,"title":"Distinct account test","body":"test body","scheduled":when,"mode":"live"})[0],200)
        with core.db() as c:cid=c.execute("SELECT max(id) FROM campaigns WHERE org=?",(org,)).fetchone()[0]
        self.assertEqual(post(b,"/campaign/approve",{"id":cid,"confirm":"yes"})[0],200)
        with core.db() as c:c.execute("UPDATE campaigns SET scheduled=? WHERE id=?",(core.now()-1,cid))
        seen=[]
        def fake_post(target,secret,title,body):
            seen.append((target["external"],secret["access_token"]))
            if target["external"]=="1001":raise core.APIError("mock failure")
            return "mock success",""
        with patch("core.post_cafe",side_effect=fake_post):
            self.assertTrue(core.run_job());self.assertTrue(core.run_job())
        self.assertEqual(seen,[("1001","token-one"),("1002","token-two")])
        with core.db() as c:status=[r["status"] for r in c.execute("SELECT status FROM jobs WHERE org=? ORDER BY id",(org,))]
        self.assertEqual(status,["failed","sent"])
        self.assertIn("네이버 운영 01",get(b,"/report.csv"));self.assertIn("네이버 운영 02",get(b,"/report.csv"))
    def test_cafe_encoding(self):
        from urllib.parse import unquote_plus
        with patch("core.request_json",return_value={"message":{"status":"200","result":{"articleId":5,"articleUrl":"https://cafe.naver.com/test/5"}}}) as mocked:
            result,url=core.post_cafe({"external":"123","menu":"1"},{"access_token":"test"},"한글 제목","내용\n<tag>")
            self.assertEqual(unquote_plus(mocked.call_args.args[1]["subject"]),"한글 제목")
            self.assertEqual(unquote_plus(mocked.call_args.args[1]["content"]),"내용<br>&lt;tag&gt;")
            self.assertEqual(url,"https://cafe.naver.com/test/5")
if __name__=="__main__":unittest.main(verbosity=2)
