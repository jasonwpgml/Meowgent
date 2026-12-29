"""구간 나누기 점검 (DB·Clef 없이): python3 -I test_brain.py"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import actlog_brain as B

CFG = {**B.DEFAULT_CONFIG}
failed = 0
def check(name, ok, detail=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  → {detail}"))
    failed += 0 if ok else 1

class Feed:
    def __init__(self):
        self.closed = []
        self.s = B.Segmenter(CFG, self.closed.append)
        self.id = 0
    def ev(self, t, source, app, bundle, window=None, url=None, **p):
        self.id += 1
        self.s.feed((self.id, 1000.0 + t, source, app, bundle, window, url, p))

CH, CL = "com.google.Chrome", "com.anthropic.claudefordesktop"

# 1) 잠깐 다른 앱 갔다 오면 한 구간
f = Feed()
f.ev(0, "app", "Chrome", CH, "교안 v57", "file:///Users/me/Documents/work/lectures/01_basic/lecture/v57.html")
f.ev(0, "browser", "Chrome", CH, "교안 v57", "file:///Users/me/Documents/work/lectures/01_basic/lecture/v57.html", title="교안 v57")
f.ev(30, "click", "Chrome", CH, "교안 v57", role="AXButton", label="다음")
f.ev(60, "app", "Claude", CL, "Claude")
f.ev(68, "text", "Claude", CL, "Claude", text="이거 맞아?")
f.ev(70, "app", "Chrome", CH, "교안 v57", "file:///Users/me/Documents/work/lectures/01_basic/lecture/v57.html")
f.ev(200, "click", "Chrome", CH, "교안 v57", role="AXButton", label="다음")
check("잠깐 들른 앱은 흡수", len(f.closed) == 0 and f.s.ep and f.s.ep.brief == [("Claude", 8)], f"closed={len(f.closed)} brief={f.s.ep.brief if f.s.ep else None}")
check("들른 곳의 입력도 보존", any(t[1] == "이거 맞아?" for t in f.s.ep.texts))

# 2) 오래 머물면 새 구간
f.ev(300, "app", "Claude", CL, "Claude")
f.ev(330, "text", "Claude", CL, "Claude", text="설계 다시 보자", kind="ai_prompt", ai="claude")
f.ev(340, "click", "Claude", CL, "Claude", role="AXButton", label="보내기")
check("20초 넘게 머물면 앞 구간 닫힘", len(f.closed) == 1 and f.closed[0].app == "Chrome", [c.app for c in f.closed])
check("새 구간은 Claude", f.s.ep.app == "Claude" and f.s.ep.start == 1300.0)

# 3) 같은 브라우저라도 사이트가 바뀌면 다른 맥락
f2 = Feed()
f2.ev(0, "browser", "Chrome", CH, "GitHub", "https://github.com/a/b", title="GitHub")
f2.ev(5, "app", "Chrome", CH, "GitHub", "https://github.com/a/b")
f2.ev(40, "browser", "Chrome", CH, "YouTube", "https://www.youtube.com/watch?v=1", title="YouTube")
f2.s.tick(1000 + 100)
check("사이트 변경 → 새 구간", len(f2.closed) == 1 and f2.s.ep.ctx == (CH, "youtube.com"), f"{[c.ctx for c in f2.closed]} / {f2.s.ep.ctx}")

# 4) 자리 비움은 구간을 닫고, 돌아와서 입력하면 같은 앱으로 새 구간
f3 = Feed()
f3.ev(0, "app", "Claude", CL, "Claude")
f3.ev(10, "text", "Claude", CL, "Claude", text="hi")
f3.ev(15, "afk", None, None, status="afk")
f3.ev(600, "afk", None, None, status="active")
f3.ev(605, "text", "Claude", CL, "Claude", text="다시 왔어")
check("자리 비움에 닫힘", len(f3.closed) == 1)
check("돌아오면 새 구간", f3.s.ep and f3.s.ep.start == 1605.0 and f3.s.ep.app == "Claude")

# 5) 너무 긴 구간은 나눈다
f4 = Feed()
f4.ev(0, "app", "Claude", CL, "Claude")
for t in range(60, 2000, 60):
    f4.ev(t, "text", "Claude", CL, "Claude", text=f"t{t}")
check("30분 넘으면 나눔", len(f4.closed) == 1 and 1790 <= f4.closed[0].duration <= 1810, [c.duration for c in f4.closed])

# 6) Clef 입력 요약: 숫자는 이름으로
st = f.closed[0].state(previous="13:00-13:20 Claude · agent_chat · actlog")
check("요약에 활동량 이름", st["활동량"] in ("거의 없음 (보기만 함)", "낮음", "보통", "높음"), st)
check("요약에 잠깐 들른 곳", st.get("잠깐 들른 곳") == ["Claude 8초"], st.get("잠깐 들른 곳"))
check("파일 맥락은 폴더", f.closed[0].ctx[1] == "file:/Users/me/Documents/work/lectures/01_basic", f.closed[0].ctx)

# 7) 모르는 긴 구간은 inbox 에 질문으로 (실제 DB·폴더 대신 메모리 DB와 임시 폴더)
import json, sqlite3, tempfile, time
from pathlib import Path
B.INBOX = Path(tempfile.mkdtemp()) / "inbox"
B.LOG = B.INBOX.parent / "brain.log"
b = B.Brain.__new__(B.Brain)
b.cfg, b.projects, b.next_ask = CFG, {"meowgent": "Meowgent 만들기: 수집기"}, 0
b.db = sqlite3.connect(":memory:")
b.db.executescript(B.SCHEMA)
now = time.time()
def episode(eid, minutes, answer, conf):
    b.db.execute("INSERT INTO episodes(id,start,end,status,app,title,summary,summary_hash,judged_hash) VALUES(?,?,?,'closed','Claude','Claude',?,'h','h')",
                 (eid, now - 7200, now - 7200 + minutes * 60, json.dumps({"AI에게 한 질문": [f"질문{eid}"]})))
    b.db.execute("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?)", (eid, B.QSET, "project", answer, conf, "{}", now, 0, 1))
episode(1, 20, "none", 0.2)      # 길고 모름 → 묻는다
episode(2, 5, "none", 0.2)       # 짧다
episode(3, 20, "meowgent", 0.9)  # 안다
episode(4, 20, "other", 0.8)     # 새 작업 → 묻는다
b.ask_unclear(now)
asked = sorted(f.name for f in B.INBOX.glob("*.json"))
check("길고 모르는 구간만 질문", asked == ["brain-ep-1.json", "brain-ep-4.json"], asked)
q = json.loads((B.INBOX / "brain-ep-1.json").read_text(encoding="utf-8"))
check("질문 형식", q["kind"] == "ask" and q["level"] == "yellow" and q["choices"][0] == {"id": "meowgent", "label": "Meowgent 만들기"} and "질문1" in q["detail"], q)
(B.INBOX / "done").mkdir()
q.update(answer="meowgent", resolved=now)
(B.INBOX / "done" / "brain-ep-1.json").write_text(json.dumps(q), encoding="utf-8")
(B.INBOX / "brain-ep-1.json").unlink()
b.ask_unclear(now + 61)
check("답은 labels 로", b.db.execute("SELECT answer FROM labels WHERE episode_id=1").fetchall() == [("meowgent",)])
check("답한 구간은 다시 안 묻는다", not (B.INBOX / "brain-ep-1.json").exists())

# 민감한 곳: 구간에 표시가 남고, inbox 질문(Grok Bot 으로도 감)에는 내용을 안 넣는다
seg = B.Segment(("bank", "kbstar.com"), "Chrome", CH, 100.0)
seg.add((1, 100.0, "browser", "Chrome", CH, "KB 계좌조회", "https://kbstar.com/x", {"title": "KB 계좌조회"}))
check("보통 기록이면 민감 아님", not seg.sensitive)
seg.add((2, 110.0, "text", "Chrome", CH, "KB 계좌조회", "https://kbstar.com/x", {"text": "계좌번호 메모"}, "sensitive"))
check("민감 기록이 섞이면 구간도 민감", seg.sensitive)
other = B.Segment(("x", None), "Notes", "com.apple.Notes", 90.0)
other.absorb(seg)
check("잠깐 들른 민감 구간을 흡수하면 민감", other.sensitive)
sg = B.Segmenter({**CFG, "max_episode_s": 60}, lambda x: None)
sg.feed((1, 0.0, "browser", "Chrome", CH, "KB", "https://kbstar.com/x", {"title": "KB"}, "sensitive"))
sg.feed((2, 70.0, "activity", "Chrome", CH, None, None, {"keys": 1}))
check("길어서 나눈 다음 구간도 민감", sg.ep.sensitive)
sg.feed((3, 80.0, "afk", None, None, None, None, {"status": "afk"}))
sg.feed((4, 900.0, "click", "Chrome", CH, None, None, {"role": "AXButton"}))
check("자리 비움 뒤 같은 곳에서 다시 시작해도 민감", sg.ep is not None and sg.ep.sensitive)
seg.row = None
row = b._save(seg, "closed") if hasattr(b, "_prev_line") else None
check("brain.db 에 sensitive 저장", b.db.execute("SELECT sensitive FROM episodes WHERE id=?", (row,)).fetchone() == (1,))
b.db.execute("INSERT INTO episodes(id,start,end,status,app,title,summary,summary_hash,judged_hash,sensitive) VALUES(70,?,?,'closed','Chrome','KB 계좌조회',?,'h','h',1)",
             (now - 3600, now - 3600 + 1500, json.dumps({"입력한 글": {"예시": ["계좌번호 메모"]}})))
b.db.execute("INSERT INTO decisions VALUES(70,?,?,?,?,?,?,?,?)", (B.QSET, "project", "none", 0.1, "{}", now, 0, 1))
for f in B.INBOX.glob("brain-ep-*.json"):
    f.unlink()
b.next_ask = 0
b.ask_unclear(now + 120)
q = json.loads((B.INBOX / "brain-ep-70.json").read_text(encoding="utf-8"))
check("민감 구간 질문에는 창 제목·입력 글 없음", "KB" not in json.dumps(q, ensure_ascii=False) and "계좌번호" not in q["detail"], q["detail"])

# 보존 기간
b.wiki = B.INBOX.parent / "wiki"
(b.wiki / "timeline").mkdir(parents=True)
for d in ("2020-01-01", "2999-01-01"):
    (b.wiki / "timeline" / f"{d}.md").write_text("x", encoding="utf-8")
b.db.execute("INSERT INTO episodes(id,start,end,status,summary) VALUES(90,?,?,'closed','{}')", (now - 40 * 86400, now - 40 * 86400 + 60))
b.db.execute("INSERT INTO episodes(id,start,end,status,summary) VALUES(91,?,?,'closed','{}')", (now - 200 * 86400, now - 200 * 86400 + 60))
b.db.execute("INSERT INTO decisions VALUES(91,?,?,?,?,?,?,?,?)", (B.QSET, "project", "x", 1, "{}", now, 0, 1))
b.purge(now, (30, 180), limit=now - 41 * 86400)
check("보관이 끝난 데까지만 지움", b.db.execute("SELECT summary FROM episodes WHERE id=90").fetchone() == ("{}",)
      and b.db.execute("SELECT count(*) FROM episodes WHERE id=91").fetchone() == (0,)
      and sorted(f.stem for f in (b.wiki / "timeline").glob("*.md")) == ["2999-01-01"])
b.purge(now, (30, 180), limit=0)
check("보관한 게 없으면 안 지움", b.db.execute("SELECT summary FROM episodes WHERE id=90").fetchone() == ("{}",))
b.purge(now, (30, 180))
check("보존 기간: 30일 지난 요약은 비움", b.db.execute("SELECT summary FROM episodes WHERE id=90").fetchone() == (None,))
check("보존 기간: 최근 요약은 그대로", b.db.execute("SELECT summary FROM episodes WHERE id=1").fetchone()[0] is not None)
check("보존 기간: 180일 지난 구간·판단은 지움", b.db.execute("SELECT count(*) FROM episodes WHERE id=91").fetchone() == (0,)
      and b.db.execute("SELECT count(*) FROM decisions WHERE episode_id=91").fetchone() == (0,))
check("보존 기간: 오래된 타임라인만 지움", sorted(f.stem for f in (b.wiki / "timeline").glob("*.md")) == ["2999-01-01"])
cfg = B.INBOX.parent / "config.json"
cfg.write_text('{"contentRetentionDays": 0, "retentionDays": 7}', encoding="utf-8")
check("보존 기간 설정 읽기", B.retention(cfg) == (0, 7) and B.retention(B.INBOX.parent / "없음.json") == (30, 180))

# 깨진 입력: payload 가 객체가 아니어도(null·목록·글자) ingest 가 죽지 않고 커서가 끝까지 간다
tmpd = Path(tempfile.mkdtemp())
ev = sqlite3.connect(tmpd / "actlog.db")
ev.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, source TEXT, app TEXT, bundle TEXT, window TEXT, url TEXT, payload TEXT, privacy TEXT)")
for i, (src, payload) in enumerate([("app", "null"), ("afk", "[1]"), ("text", '"글자"'), ("text", "{깨짐"), ("activity", "3"),
                                    ("text", json.dumps({"text": "정상 입력"}))], 1):
    ev.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?)", (i, now + i, src, "Claude", CL, "Claude", None, payload, "none"))
ev.commit()
b2 = B.Brain.__new__(B.Brain)
b2.cfg, b2.projects, b2.open_row, b2.dirty = CFG, {}, None, False
b2.db = sqlite3.connect(":memory:")
b2.db.executescript(B.SCHEMA)
b2.ev = ev
b2.seg = B.Segmenter(CFG, b2._closed)
try:
    n = b2.ingest()
    check("payload 가 객체가 아니어도 ingest 가 안 죽음", n == 6 and b2.get("cursor") == "6" and any(t[1] == "정상 입력" for t in b2.seg.ep.texts),
          (n, b2.get("cursor")))
except Exception as e:  # noqa: BLE001
    check("payload 가 객체가 아니어도 ingest 가 안 죽음", False, f"{type(e).__name__}: {e}")

# 설정 파일: BOM 이 붙어도 읽고, 숫자가 아닌 값(NaN·무한대·true)은 기본값
cfg.write_bytes(b"\xef\xbb\xbf" + '{"contentRetentionDays": 3, "retentionDays": 9, "archiveTo": "집:/보관"}'.encode("utf-8"))
check("BOM 붙은 config.json 도 읽음 (보관 설정이 빠지면 보관 없이 지운다)",
      B.retention(cfg) == (3, 9) and B.collector_config(cfg).get("archiveTo") == "집:/보관", B.collector_config(cfg))
cfg.write_text('{"contentRetentionDays": NaN, "retentionDays": Infinity}', encoding="utf-8")
check("보존 기간이 NaN·무한대면 기본값", B.retention(cfg) == (30, 180))
check("보존 기간이 true 면 기본값", B.retention(cfg={"contentRetentionDays": True, "retentionDays": "7"}) == (30, 180))
cfg.write_bytes(b"\xff\xfe{\x00")
check("UTF-8 이 아닌 config.json 은 빈 설정", B.collector_config(cfg) == {})

# brain.json·projects.json: 깨졌거나 모양이 달라도 기본값으로 뜬다 (전에는 UTF-8 이 아니면 죽었다)
pj = B.INBOX.parent / "projects.json"
for name, raw in (("UTF-8 아님", b"\xff\xfe\x00"), ("목록", b"[1, 2]"), ("null", b"null"), ("깨진 JSON", b"{")):
    pj.write_bytes(raw)
    try:
        got = B.load_json(pj, {"a": "b"})
    except Exception as e:  # noqa: BLE001
        got = f"{type(e).__name__}: {e}"
    check(f"projects.json 이 {name}이어도 기본값", got == {"a": "b"}, got)
pj.write_bytes(b"\xef\xbb\xbf" + '{"고양이": "묘전트: 설명"}'.encode("utf-8"))
check("BOM 붙은 projects.json 도 읽음", B.load_json(pj, {}) == {"고양이": "묘전트: 설명"})
pj.unlink()
B.load_json(pj, {"한글": "값"})
check("처음 만드는 설정 파일은 UTF-8", json.loads(pj.read_bytes().decode("utf-8")) == {"한글": "값"})
B.write_atomic(pj, "❓ 한글 — 줄표")
check("write_atomic 은 UTF-8 (cp949 에 없는 글자도)", pj.read_bytes().decode("utf-8") == "❓ 한글 — 줄표")

# inbox 답 파일이 깨졌거나 BOM 이 붙어도: 깨진 건 건너뛰고 BOM 은 읽는다
dn = B.INBOX / "done"
(dn / "brain-ep-4.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"episode_id": 4, "answer": "meowgent"}).encode())
(dn / "brain-ep-900.json").write_bytes(b"\xff\xfe")
(dn / "brain-ep-901.json").write_text("[1]", encoding="utf-8")
(dn / "brain-ep-902.json").write_text('{"episode_id": "x", "answer": "a"}', encoding="utf-8")
b.next_ask = 0
try:
    b.ask_unclear(now + 300)
    check("깨진 답 파일은 건너뛰고 BOM 붙은 답은 읽음", b.db.execute("SELECT answer FROM labels WHERE episode_id=4").fetchall() == [("meowgent",)]
          and b.db.execute("SELECT count(*) FROM labels").fetchone() == (2,))
except Exception as e:  # noqa: BLE001
    check("깨진 답 파일은 건너뛰고 BOM 붙은 답은 읽음", False, f"{type(e).__name__}: {e}")

# 민감 구간: now.md·타임라인에 창 제목·입력·검색어가 안 나간다 (진행 중인 구간도)
b3 = B.Brain.__new__(B.Brain)
b3.cfg, b3.projects, b3.dirty = CFG, {}, True
b3.db = sqlite3.connect(":memory:")
b3.db.executescript(B.SCHEMA)
b3.wiki = tmpd / "wiki"
b3.seg = B.Segmenter(CFG, lambda s: None)
t_now = time.time()
secret = json.dumps({"AI에게 한 질문": ["비밀질문"], "검색어": ["비밀검색"], "입력한 글": {"예시": ["비밀입력"]}, "사이트/폴더": "kbstar.com"}, ensure_ascii=False)
b3.db.execute("INSERT INTO episodes(id,start,end,status,app,title,summary,sensitive) VALUES(1,?,?,'closed','Chrome','비밀제목 닫힘',?,1)", (t_now - 600, t_now - 300, secret))
b3.db.execute("INSERT INTO episodes(id,start,end,status,app,title,summary,sensitive) VALUES(2,?,?,'open','Chrome','비밀제목 열림',?,1)", (t_now - 200, t_now - 1, secret))
b3.db.execute("INSERT INTO episodes(id,start,end,status,app,title,summary,sensitive) VALUES(3,?,?,'closed','Notes','공개 제목','{}',0)", (t_now - 900, t_now - 700))
b3.render()
out = (b3.wiki / "now.md").read_text(encoding="utf-8") + "".join(f.read_text(encoding="utf-8") for f in (b3.wiki / "timeline").glob("*.md"))
check("민감 구간은 now.md·타임라인에 내용 없음", "비밀" not in out and "kbstar" not in out and "민감한 곳(내용 숨김)" in out and "공개 제목" in out, out)

print("\n모두 통과" if not failed else f"\n실패 {failed}건")
if __name__ == "__main__":
    sys.exit(1 if failed else 0)

import unittest  # noqa: E402


class Checks(unittest.TestCase):
    """python -m unittest discover -s brain 으로도 돌게: 위 점검이 하나라도 실패하면 실패"""

    def test_checks(self):
        self.assertEqual(failed, 0, f"실패 {failed}건 (위 FAIL 줄)")
