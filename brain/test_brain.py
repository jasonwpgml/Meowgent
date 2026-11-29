"""구간 나누기 점검 (DB·Clef 없이): python3 -I test_brain.py"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import actlog_brain as B

CFG = {**B.DEFAULT_CONFIG}
failed = 0
checks = []
def check(name, ok, detail=""):
    global failed
    checks.append((name, bool(ok), detail))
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
q = json.loads((B.INBOX / "brain-ep-1.json").read_text())
check("질문 형식", q["kind"] == "ask" and q["level"] == "yellow" and q["choices"][0] == {"id": "meowgent", "label": "Meowgent 만들기"} and "질문1" in q["detail"], q)
(B.INBOX / "done").mkdir()
q.update(answer="meowgent", resolved=now)
(B.INBOX / "done" / "brain-ep-1.json").write_text(json.dumps(q))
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
q = json.loads((B.INBOX / "brain-ep-70.json").read_text())
check("민감 구간 질문에는 창 제목·입력 글 없음", "KB" not in json.dumps(q, ensure_ascii=False) and "계좌번호" not in q["detail"], q["detail"])

# 보존 기간
b.wiki = B.INBOX.parent / "wiki"
(b.wiki / "timeline").mkdir(parents=True)
for d in ("2020-01-01", "2999-01-01"):
    (b.wiki / "timeline" / f"{d}.md").write_text("x")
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
cfg.write_text('{"contentRetentionDays": 0, "retentionDays": 7}')
check("보존 기간 설정 읽기", B.retention(cfg) == (0, 7) and B.retention(B.INBOX.parent / "없음.json") == (30, 180))

# Hardening: only missing configs may enable default retention.
from unittest.mock import patch
with tempfile.TemporaryDirectory() as temp:
    data = Path(temp)
    (data / "wiki" / "timeline").mkdir(parents=True)
    hard = B.Brain.__new__(B.Brain)
    hard.db = sqlite3.connect(":memory:")
    hard.db.executescript(B.SCHEMA)
    hard.wiki = data / "wiki"
    for eid, age in ((1, 250), (2, 200)):
        hard.db.execute("INSERT INTO episodes(id,start,end,summary) VALUES(?,?,?,'{}')", (eid, now-age*86400, now-age*86400+60))
    hard.db.commit()
    config = data / "config.json"
    with patch.object(B, "DATA", data), patch.object(B.archive, "run") as run_archive:
        for broken in ('{broken', '[]'):
            config.write_text(broken)
            check("손상 config: 보관·삭제 건너뜀", hard.tidy() == 0 and not run_archive.called
                  and hard.db.execute("SELECT count(*) FROM episodes").fetchone()[0] == 2)
            check("손상 config: 원문 보존·retention 비활성", config.read_text() == broken and B.retention(config) == (0, 0))
        config.unlink()
        config.mkdir()  # Existing but unreadable as a file, even when running as root.
        check("읽을 수 없는 config 삭제 금지", hard.tidy() == 0 and not run_archive.called)
        config.rmdir()
        config.write_text(json.dumps({"archiveTo": "fake:/archive"}))
        (data / "archive.json").write_text(json.dumps({"through": now-220*86400}))
        check("설정 복구: 보관 상한까지만 삭제", hard.tidy() > 0 and hard.db.execute("SELECT id,summary FROM episodes").fetchall() == [(2, '{}')])
    for invalid in (float("inf"), float("nan"), -1, True, now+2*86400):
        check("잘못된 purge 상한 거부", hard.purge(now, (1, 1), limit=invalid) == 0
              and hard.db.execute("SELECT count(*) FROM episodes").fetchone()[0] == 1)
    hard.db.close()

# Initial old-only DBs must persist the skipped cursor, even with an empty batch.
hard = B.Brain.__new__(B.Brain)
hard.db = sqlite3.connect(":memory:")
hard.db.executescript(B.SCHEMA)
hard.ev = sqlite3.connect(":memory:")
hard.ev.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, ts REAL, source TEXT, app TEXT, bundle TEXT, window TEXT, url TEXT, payload TEXT, privacy TEXT)")
hard.seg = B.Segmenter(CFG, lambda ep: None)
hard.open_row = None
hard._save = lambda *args: 1
hard.ev.execute("INSERT INTO events VALUES(1,1,'browser','Chrome',?,'old','https://old.example','{}','none')", (CH,))
check("초기 old-only 이벤트 건너뜀", hard.ingest() == 0 and hard.get("cursor") == '1' and hard.seg.ep is None)
for eid, port in ((2, "abc"), (3, "65536"), (4, "8080")):
    hard.ev.execute("INSERT INTO events VALUES(?,?,'browser','Chrome',?,'local',?,'{}','none')", (eid, now, CH, 'http://localhost:'+port))
check("잘못된 포트 다음 정상 이벤트까지 커서 이동", hard.ingest() == 3 and hard.get("cursor") == '4')
check("포트 유효성·정상 로컬 분류", B.url_context('http://localhost:abc') is None
      and B.url_context('http://localhost:65536') is None and B.url_context('http://localhost:8080') == 'local:8080')
hard.ev.close()
hard.db.close()

print("\n모두 통과" if not failed else f"\n실패 {failed}건")
def load_tests(loader, tests, pattern):
    import unittest
    suite = unittest.TestSuite()
    for name, ok, detail in checks:
        def verify(ok=ok, detail=detail):
            if not ok:
                raise AssertionError(str(detail))
        suite.addTest(unittest.FunctionTestCase(verify, description=name))
    return suite


if __name__ == "__main__":
    sys.exit(1 if failed else 0)
