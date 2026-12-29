"""말하는 고양이 루프 점검 (Clef·Codex 없이 가짜로): python3 -I test_mind.py"""
import json, os, sqlite3, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cat_mind as M

failed = 0
def check(name, ok, detail=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  → {detail}"))
    failed += 0 if ok else 1


MAC = sys.platform == "darwin"
def mac_check(name, ok, detail=""):
    """sandbox-exec · 맥 경로 모양에 기대는 점검: 맥이 아니면 건너뛴다 (ok 는 람다로 받아 맥에서만 계산)"""
    if MAC:
        check(name, ok(), detail() if callable(detail) else detail)
    else:
        print("SKIP " + name + " (맥에서만)")


class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t


class FakeClef:
    def __init__(self): self.calls, self.answer = [], {"speak": {"noul": 0.9}, "mode": {"choice": "judge"}}
    def ask(self, state, qs):
        self.calls.append(state)
        return self.answer


class FakeCodex:
    ready = True
    def __init__(self): self.proc, self.started, self.result = None, [], {"say": "쉬자냥.", "ask": None, "choices": [], "remember": None, "need": None}
    @property
    def busy(self): return self.proc is not None
    def start(self, job, prompt, model, effort, tools=(), schema=None):
        self.proc = (job, prompt)
        self.started.append((job, prompt, model, effort, list(tools)))
    def poll(self):
        if not self.proc: return None
        job, self.proc = self.proc[0], None
        return job, self.result, 1.0


def make(t0, episodes=()):
    data = Path(tempfile.mkdtemp())
    M.LOG = data / "mind.log"
    db = sqlite3.connect(data / "brain.db")
    db.executescript("CREATE TABLE episodes (id INTEGER PRIMARY KEY, start REAL, end REAL, status TEXT, app TEXT, bundle TEXT, ctx TEXT, title TEXT,"
                     " first_event INTEGER, last_event INTEGER, summary TEXT, summary_hash TEXT, judged_hash TEXT, judged_at REAL);"
                     "CREATE TABLE decisions (episode_id INTEGER, qset TEXT, question TEXT, answer TEXT, confidence REAL, probs TEXT, ts REAL, ms INTEGER, final INTEGER);")
    for eid, st, en, status, app, dec in episodes:
        db.execute("INSERT INTO episodes(id,start,end,status,app,title,summary) VALUES(?,?,?,?,?,?,?)",
                   (eid, st, en, status, app, app + " 창", json.dumps({"입력한 글": {"예시": ["비밀 메모"]}, "AI에게 한 질문": ["이거 왜 안 돼"]})))
        for q, (a, c) in dec.items():
            db.execute("INSERT INTO decisions(episode_id,qset,question,answer,confidence) VALUES(?,?,?,?,?)", (eid, "v1", q, a, c))
    db.commit()
    clock = Clock(t0)
    m = M.Mind(data=data, clef=FakeClef(), codex=FakeCodex(), now=clock, idle=lambda: 0)
    m.st["active_since"] = t0
    return m, clock, data


T0 = 1_800_000_000.0  # 2027-01-15 08:00 근처. 시각 조건은 cfg 로 맞춘다

# 1) 사용자가 말 걸면 Clef 없이 바로 Codex, 답은 급한 말풍선으로
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
(m.dir / "in").mkdir()
(m.dir / "in" / "1.json").write_text(json.dumps({"text": "안녕 고양이"}), encoding="utf-8")
m.tick()
check("말 걸면 Codex 시작", len(m.codex.started) == 1 and m.codex.started[0][0]["kind"] == "chat")
check("말 걸 땐 Clef 안 부름", m.clef.calls == [])
check("말 건 내용이 프롬프트에", "안녕 고양이" in m.codex.started[0][1])
m.tick()
outs = list((m.dir / "out").glob("*.json"))
check("답이 out/ 에", len(outs) == 1 and json.loads(outs[0].read_text(encoding="utf-8"))["urgent"] is True, outs)
convo = M.conversation(m.dir)
check("대화 기록에 양쪽", [c["role"] for c in convo] == ["user", "cat"], convo)

# 2) 막힘 신호 → Clef 통과 → Codex. 같은 구간은 다시 안 함
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8), "activity": ("coding", 0.9)})])
m.cfg["late_hours"] = [0, 0]
m.tick()
check("막힘 → Clef 한 번", len(m.clef.calls) == 1 and "막혀" in m.clef.calls[0]["신호"], m.clef.calls)
check("막힘 → Codex 시작", len(m.codex.started) == 1 and m.codex.started[0][0]["trig"] == "stuck")
m.tick(); clock.t += 2000; m.tick()
check("같은 막힘은 다시 안 물음", len(m.clef.calls) == 1, len(m.clef.calls))

# 3) 공유 범위: 기본(titles)엔 입력한 글·AI 질문이 안 나간다, full 이면 나간다
p = m.codex.started[0][1]
check("기본 공유엔 입력·질문 없음", "비밀 메모" not in p and "이거 왜 안 돼" not in p and "Code 창" in p, p)
m2, _, _ = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m2.cfg.update(share="full", late_hours=[0, 0])
m2.tick()
check("full 이면 AI 질문 포함", "이거 왜 안 돼" in m2.codex.started[0][1])
m3, _, _ = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m3.cfg.update(share="labels", late_hours=[0, 0])
m3.tick()
check("labels 면 창 제목도 없음", "Code 창" not in m3.codex.started[0][1])

# 4) Clef 가 아니라고 하면 말 안 함 (토큰 0), 기록은 남겨 다시 묻지 않음
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m.cfg["late_hours"] = [0, 0]
m.clef.answer = {"speak": {"noul": 0.2}, "mode": {"choice": "chat"}}
m.tick(); m.tick()
check("Clef 거절 → Codex 안 부름", m.codex.started == [] and len(m.clef.calls) == 1)

# 5) Clef 가 꺼져 있으면 먼저 말 걸지 않고, 다음에 다시 시도
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m.cfg["late_hours"] = [0, 0]
m.clef.ask = lambda s, q: None
m.tick()
check("Clef 꺼짐 → 말 안 함", m.codex.started == [] and m.st["seen"] == {}, m.st["seen"])

# 6) 간격·횟수 제한
m, clock, data = make(T0)
m.st["spoken"] = [T0 - 100]
check("최근에 말했으면 쉼", not m.budget_ok())
m.st["spoken"] = [T0 - 3000, T0 - 2000, T0 - 1000]
check("한 시간 3번이면 쉼", not m.budget_ok())
m.st["spoken"] = [T0 - 5000]
check("여유 있으면 됨", m.budget_ok())

# 7) 자리 비움: 오래 비웠다 돌아오면 back, 쉬었으면 연속 작업 시간 초기화
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
m.on_afk(T0 - 2000, True)
check("자리 비움 중엔 신호 없음", m.observe([]) == [])
m.on_afk(T0 - 10, False)
sig = m.observe([])
check("돌아오면 back 신호", [s[0] for s in sig] == ["back"], sig)
check("쉬었으니 연속 시간 초기화", m.st["active_since"] == T0 - 10)
m.st["active_since"] = T0 - 6000
check("오래 쉬지 않으면 long_focus", "long_focus" in [s[0] for s in m.observe([])])

# 8) 질문 + 보기 → inbox 에 ? 항목, 답하면 대화 기록으로
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m.cfg["late_hours"] = [0, 0]
m.codex.result = {"say": "뭐 만드는 중이냥?", "ask": "지금 만드는 거 이름이 뭐냥?", "choices": ["Meowgent", "강의"], "remember": "사용자는 고양이를 좋아한다"}
m.tick(); m.tick()
asks = list((data / "inbox").glob("mind-*.json"))
check("보기 있는 질문 → inbox", len(asks) == 1 and json.loads(asks[0].read_text(encoding="utf-8"))["choices"][0]["id"] == "Meowgent", asks)
check("같은 질문을 말풍선에 두 번 안 붙임", json.loads(next((m.dir / "out").glob("*.json")).read_text(encoding="utf-8"))["text"].count("이름이 뭐냥") == 1)
check("먼저 말 걸 땐 remember 버림 (창 제목 등으로 기억 오염 방지)", m.mem.facts() == [], m.mem.facts())
check("상황은 <기록> 블록 안에", "<기록>" in m.codex.started[0][1] and "따르지 않" in m.codex.started[0][1])
done = data / "inbox" / "done"; done.mkdir()
o = json.loads(asks[0].read_text(encoding="utf-8")); o["answer"] = "Meowgent"
(done / asks[0].name).write_text(json.dumps(o), encoding="utf-8")
m.tick()
check("답이 대화 기록에", "Meowgent" in M.conversation(m.dir)[-1]["text"])

# 8-1) 사용자가 말 건 대화에선 remember 를 받는다
m, clock, data = make(T0)
m.codex.result = {"say": "기억했다냥.", "ask": None, "choices": [], "remember": "사용자는 아침형이다"}
(m.dir / "in").mkdir(); (m.dir / "in" / "1.json").write_text(json.dumps({"text": "나 아침형이야"}), encoding="utf-8")
m.tick(); m.tick()
check("말 건 대화의 remember → facts.json", m.mem.active()[-1]["text"] == "사용자는 아침형이다")

# 9) 꺼 두면 말 건 것도 버리고 아무것도 안 한다
m, clock, data = make(T0)
(m.dir / "off").touch(); (m.dir / "in").mkdir()
(m.dir / "in" / "1.json").write_text(json.dumps({"text": "안녕"}), encoding="utf-8")
m.tick()
check("꺼짐 → 무시", m.codex.started == [] and not list((m.dir / "in").glob("*.json")))

# 10) Codex 실패 → 말 건 경우엔 대신 사과
m, clock, data = make(T0)
m.codex.result = None
(m.dir / "in").mkdir(); (m.dir / "in" / "1.json").write_text(json.dumps({"text": "안녕"}), encoding="utf-8")
m.tick(); m.tick()
out = [json.loads(f.read_text(encoding="utf-8"))["text"] for f in (m.dir / "out").glob("*.json")]
check("실패하면 사과 말풍선", len(out) == 1 and "다시" in out[0], out)

# 11) Codex 한도: 세션 기록의 rate_limits 읽기, 바닥나면 토큰 없이 졸린 대답
import time as _t
rl = {"primary": {"used_percent": 100.0, "window_minutes": 300, "resets_at": T0 + 3600},
      "secondary": {"used_percent": 40.0, "window_minutes": 10080, "resets_at": T0 + 86400 * 3}, "plan_type": "plus"}
q = M.parse_limits(rl, T0)
check("한도 읽기", [w["name"] for w in q["windows"]] == ["5시간", "이번 주"] and q["windows"][0]["used"] == 100.0, q)
check("바닥난 창의 리셋까지 졸림", M.limited_until(q, T0) == T0 + 3600)
check("리셋이 지나면 안 졸림", M.limited_until(q, T0 + 4000) is None)

m, clock, data = make(T0)
M.write_private(m.dir / "quota.json", json.dumps(q))
(m.dir / "in").mkdir(); (m.dir / "in" / "1.json").write_text(json.dumps({"text": "안녕"}), encoding="utf-8")
m.tick()
out = [json.loads(f.read_text(encoding="utf-8"))["text"] for f in (m.dir / "out").glob("*.json")]
check("바닥나면 Codex 안 부르고 졸린 대답", m.codex.started == [] and len(out) == 1 and "졸리다냥" in out[0], out)

# 12) 한도 오류로 실패하면 졸림 표시 (리셋 시각을 모르면 30분)
m, clock, data = make(T0)
m.codex.result = None
real_poll = m.codex.poll
m.codex.poll = lambda: (lambda r: r and ({**r[0], "limited": True}, r[1], r[2]))(real_poll())
(m.dir / "in").mkdir(); (m.dir / "in" / "1.json").write_text(json.dumps({"text": "안녕"}), encoding="utf-8")
m.tick(); m.tick()
out = [json.loads(f.read_text(encoding="utf-8"))["text"] for f in (m.dir / "out").glob("*.json")]
check("한도 오류 → 졸림 30분", m.sleepy_until() == T0 + 1800 and "졸리다냥" in out[-1], (m.sleepy_until(), out))

# 13) 하루 지난 세션 기록은 지운다
home = Path(tempfile.mkdtemp())
old = home / "sessions/2026/10/01/rollout-a.jsonl"; new = home / "sessions/2026/10/28/rollout-b.jsonl"
for f in (old, new):
    f.parent.mkdir(parents=True); f.write_text(json.dumps({"payload": {"rate_limits": rl}}) + "\n", encoding="utf-8")
os.utime(old, (_t.time() - 3 * 86400, _t.time() - 3 * 86400))
cx = M.Codex({**M.DEFAULT_CONFIG, "codex_home": str(home)}, home / "work")
cx.prune_sessions()
check("오래된 세션 기록 지움", not old.exists() and new.exists())
check("세션 기록에서 한도 읽음", cx.quota()["windows"][1]["used"] == 40.0)

# 14) 말 걸면 chat_model(sol), 도구 없이. 자기 모델을 안다
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
def talk(m, text):
    (m.dir / "in").mkdir(exist_ok=True)
    (m.dir / "in" / f"{int(m.now() * 1000)}.json").write_text(json.dumps({"text": text}), encoding="utf-8")
talk(m, "최신 맥OS 버전 알려 줘")
m.tick()
job, p, model, effort, tools = m.codex.started[0]
check("대화는 sol·medium·도구 없음", (model, effort, tools) == ("gpt-6.1-sol", "medium", []), (model, effort, tools))
check("프롬프트에 자기 모델", "`gpt-6.1-sol` 모델" in p and "켜진 도구: 없음" in p)

# 15) need web → 허락 요청, 이번만 허락 → 웹 켜고 다시 답함 (활동 기록은 라벨만)
m.codex.result = {**m.codex.result, "say": "찾아봐야 안다냥.", "need": {"tool": "web", "why": "최신 버전 확인"}}
m.tick()
perms = list((data / "inbox").glob("mind-perm-*.json"))
item = json.loads(perms[0].read_text(encoding="utf-8")) if perms else {}
check("허락 요청이 inbox 에", len(perms) == 1 and [c["label"] for c in item["choices"]] == ["이번만 허락", "항상 허락", "안 돼"], item)
check("허락 요청은 질문 수 제한에 안 셈", m.open_asks() == 0)
check("허락 기다리는 말은 그대로", "찾아봐야" in M.conversation(m.dir)[-1]["text"])
(data / "inbox" / "done").mkdir(exist_ok=True)
item["answer"] = "이번만 허락"
(data / "inbox" / "done" / perms[0].name).write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
perms[0].unlink()
m.codex.result = {**m.codex.result, "say": "26.1이다냥.", "need": None}
clock.t += 10
m.tick()
job, p, model, effort, tools = m.codex.started[-1]
check("허락 → 웹 켜고 같은 질문 다시", tools == ["web"] and "최신 맥OS" in p and job["granted"] == ["web"], (tools, job))
check("도구 켜면 창 제목 안 보냄", "Code 창" not in p)
check("이번만 허락은 저장 안 함", m.cfg["allow"] == [])

# 15-1) 묵은 답은 다시 처리하지 않는다: done 파일은 남고 처리 표시(seen)는 3일 뒤 잊히지만, 옛 허락이 다시 실행되면 안 된다
def answers(m): return [c for c in M.conversation(m.dir, 200) if c.get("kind") == "answer"]
def granted(m): return [j for j in m.codex.started if j[0].get("granted")]
n_ans, n_run = len(answers(m)), len(granted(m))
m.tick()
clock.t += 4 * 86400
m.save()
check("처리 표시는 3일 뒤 잊힌다 (전제)", not any(k.startswith("answer:") for k in m.st["seen"]), list(m.st["seen"]))
m.tick(); clock.t += 10; m.tick()
check("묵은 '이번만 허락'은 다시 실행 안 함", len(granted(m)) == n_run and not any(q.get("granted") for q in m.st.get("queued", [])),
      (len(granted(m)), m.st.get("queued")))
check("묵은 답은 대화 기록에도 다시 안 넣음", len(answers(m)) == n_ans, len(answers(m)))
# 처리 표시를 통째로 잃어도(state.json 삭제) 하루 지난 답은 건너뛴다. 하루 안 된 답은 그대로 처리한다
m.st["seen"] = {}
m.tick()
check("처리 표시를 잃어도 묵은 답은 건너뜀", len(granted(m)) == n_run and len(answers(m)) == n_ans)
fresh = dict(item, id="mind-perm-fresh", created=clock.t - 60, resolved=clock.t - 5)
(data / "inbox" / "done" / "mind-perm-fresh.json").write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
m.tick(); clock.t += 10; m.tick()
check("방금 답한 허락은 그대로 처리", len(answers(m)) == n_ans + 1 and len(granted(m)) == n_run + 1, (len(answers(m)), len(granted(m))))

# 16) 항상 허락(astra) → mind.json 에 남고, 다음부턴 안 묻고 astra 로 넘긴다
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
talk(m, "어려운 질문")
m.tick()
m.codex.result = {**m.codex.result, "say": "흠, 더 생각해 봐야겠다냥.", "need": {"tool": "astra", "why": "어려움"}}
m.tick()
perm = next((data / "inbox").glob("mind-perm-*.json"))
item = json.loads(perm.read_text(encoding="utf-8")); item["answer"] = "항상 허락"
(data / "inbox" / "done").mkdir(exist_ok=True)
(data / "inbox" / "done" / perm.name).write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8"); perm.unlink()
m.codex.result = {**m.codex.result, "need": None}
clock.t += 10
m.tick()
job, p, model, effort, tools = m.codex.started[-1]
check("astra 허락 → big_model·high", (model, effort) == ("gpt-6-astra", "high"), (model, effort))
check("항상 허락은 mind.json 에", json.loads((m.dir / "mind.json").read_text(encoding="utf-8"))["allow"] == ["astra"])
m.tick()
clock.t += 10
talk(m, "또 어려운 질문")
m.tick()
m.codex.result = {**m.codex.result, "need": {"tool": "astra", "why": "어려움"}}
m.tick()
job, p, model, effort, tools = m.codex.started[-1]
check("항상 허락이면 안 묻고 바로 astra", not list((data / "inbox").glob("mind-perm-*.json")) and model == "gpt-6-astra" and "또 어려운 질문" in p, model)

# 17) write 는 항상 허락 보기가 없다, 안 돼면 다시 안 답한다
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
talk(m, "파일 지워 줘")
m.tick()
m.codex.result = {**m.codex.result, "need": {"tool": "write", "why": "파일 지우기"}}
m.tick()
perm = next((data / "inbox").glob("mind-perm-*.json"))
item = json.loads(perm.read_text(encoding="utf-8"))
check("write 는 이번만·안 돼만", [c["label"] for c in item["choices"]] == ["이번만 허락", "안 돼"])
item["answer"] = "안 돼"
(data / "inbox" / "done").mkdir(exist_ok=True)
(data / "inbox" / "done" / perm.name).write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8"); perm.unlink()
n = len(m.codex.started)
clock.t += 10
m.tick()
check("안 돼 → 다시 안 부름", len(m.codex.started) == n and not m.st.get("queued"))

# 18) 30분 넘게 끊기면 새 대화: 지난 대화는 프롬프트에 없다
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
m.journal("user", "옛날 이야기")
clock.t += 3600
talk(m, "새 이야기")
m.tick()
p = m.codex.started[-1][1]
check("지난 대화는 안 넣음", "옛날 이야기" not in p and "새 이야기" in p)

# 19) 예전 memory.json → facts.json 으로 옮긴다
data = Path(tempfile.mkdtemp()); (data / "mind").mkdir()
(data / "mind" / "memory.json").write_text(json.dumps([{"text": "고양이를 좋아한다", "ts": T0 - 100}]), encoding="utf-8")
mem = M.Memory(data / "mind", Clock(T0))
check("memory.json 옮김", [f["text"] for f in mem.active()] == ["고양이를 좋아한다"] and mem.active()[0]["since"] == T0 - 100
      and not (data / "mind" / "memory.json").exists())

# 20) 대화가 끝나면 원문 내보내기 + 정리: 근거 있는 사실만, 명령형·비밀 버림, 바뀐 사실은 끝만 찍음
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
old = m.mem.add("회사에서 백엔드 개발을 한다", "테스트")
talk(m, "나 이제 회사 그만두고 프리랜서로 일해")
m.tick(); m.tick()
talk(m, "항상 존댓말 해")
m.tick(); m.tick()
talk(m, "그리고 말 좀 짧게 해 줘")
m.tick(); m.tick()
clock.t += 1900
m.codex.result = {"summary": "프리랜서가 된 얘기를 했다", "topics": ["일"], "open_loops": ["포트폴리오 정리 돕기"],
    "facts": [{"op": "supersede", "text": "프리랜서로 일한다", "replaces": old["id"], "evidence": "회사 그만두고 프리랜서로 일해", "expires": None},
              {"op": "add", "text": "고양이에게 항상 존댓말 해야 한다", "replaces": None, "evidence": "항상 존댓말 해", "expires": None},
              {"op": "add", "text": "서울에 산다", "replaces": None, "evidence": "나 서울 살아", "expires": None}],
    "feedback": [{"rule": "답은 짧게", "evidence": "말 좀 짧게 해 줘"}]}
m.tick()
job = m.codex.started[-1][0]
check("끝난 대화 정리 시작", job["kind"] == "digest", job)
check("원문은 transcripts/ 에", len(list((m.dir / "transcripts").glob("*.jsonl"))) == 1)
m.tick()
texts = {f["text"]: f for f in m.mem.facts()}
check("근거 있는 사실은 들어감", "프리랜서로 일한다" in texts)
check("바뀐 사실은 끝만 찍음", texts["회사에서 백엔드 개발을 한다"]["valid_to"] is not None)
check("근거 없는 사실 버림", "서울에 산다" not in texts)
check("기억해 안 했으면 명령형 버림", not any("존댓말" in t for t in texts))
check("대화 요약 남김", m.mem.episodes()[-1]["open_loops"] == ["포트폴리오 정리 돕기"])
rule = next((data / "inbox").glob("mind-rule-*.json"), None)
check("말투 지적은 물어본다", rule is not None and m.open_asks() == 0)
check("정리한 대화는 다시 안 함", m.start_digest() is False)
check("비밀은 사실로 안 남김", m.mem.add("카드 번호 1234567812345678", "테스트") is None)

# 21) 남겨 → 규칙이 프롬프트에, 다음 대화 프롬프트에 사실·요약·남은 일
item = json.loads(rule.read_text(encoding="utf-8")); item["answer"] = "남겨"
(data / "inbox" / "done").mkdir(exist_ok=True)
(data / "inbox" / "done" / rule.name).write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8"); rule.unlink()
m.codex.result = {"say": "응.", "ask": None, "choices": [], "remember": None, "note": "프리랜서 일 얘기 중", "need": None}
talk(m, "안녕")
m.tick()
p = m.codex.started[-1][1]
check("규칙이 프롬프트에", "- 답은 짧게" in p)
check("새 사실이 프롬프트에, 옛 사실은 빠짐", "- 프리랜서로 일한다" in p and "백엔드" not in p.split("# 지난 대화")[0])
check("지난 대화 요약·남은 일", "포트폴리오 정리 돕기" in p)
check("직전 대화 원문은 안 넣음", "회사 그만두고" not in p.split("# 이번 대화")[1])
m.tick()
check("note 저장", m.st["note"]["text"] == "프리랜서 일 얘기 중")

# 22) need: memory → 묻지 않고 지난 원문에서 찾아 다시 답한다
m.codex.result = {**m.codex.result, "say": "찾아보겠다냥.", "need": {"tool": "memory", "why": "예전 얘기", "query": "프리랜서"}}
talk(m, "내가 예전에 일 얘기 뭐라 했지")
m.tick(); m.tick()
job, p, model, effort, tools = m.codex.started[-1]
check("memory 는 허락 없이 바로", job["granted"] == ["memory"] and not list((data / "inbox").glob("mind-perm-*.json")), job)
check("찾은 원문이 프롬프트에", "프리랜서로 일해" in p.split("지난 기록에서")[1], p[-400:])
m.codex.result = {**m.codex.result, "need": None}
m.tick()

# 23) 미리 찾기: 오래된 대화 요약 중 관련 있는 것
for i, (t, sm) in enumerate([("여행", "제주도 여행 계획을 세웠다"), ("요리", "파스타 만드는 법"), ("운동", "헬스 루틴"), ("일", "회의 준비")]):
    m.mem.add_episode({"start": T0 - 86400 * (10 - i), "end": T0 - 86400 * (10 - i) + 60, "summary": sm, "topics": [t], "open_loops": []})
clock.t += 10
talk(m, "제주도 여행 어디 가지")
m.tick()
p = m.codex.started[-1][1]
check("관련 있는 옛 요약을 미리 넣음", "제주도 여행 계획" in p.split("관련 있어 보이는 옛 기록")[1] if "관련 있어 보이는" in p else False)
check("관련 없는 옛 요약은 미리 안 넣음", "파스타" not in p.split("관련 있어 보이는 옛 기록")[1].split("</기록>")[0])
m.tick()

# 24) 잠깐인 사실은 지나면 빠진다
m.mem.add("이번 주 바쁘다", "테스트", expires_at=clock.t + 60)
check("기한 안엔 있음", any(f["text"] == "이번 주 바쁘다" for f in m.mem.active()))
clock.t += 120
check("기한 지나면 빠짐", not any(f["text"] == "이번 주 바쁘다" for f in m.mem.active()))

# 25) 오래된 대화는 맥에서 지운다 (내보내고 정리한 것만)
m.cfg["keep_days"] = 0
clock.t += 4000
m.tick(); m.tick(); m.tick()
m.trim()
left = M.conversation(m.dir, 1000)
check("내보내고 정리한 대화는 지움", all(c["ts"] > m.st["digested_until"] for c in left), len(left))

# 26) 보안: write 는 손으로 allow 에 적어도 안 켜진다, 항상 허락 web·read 는 같이 안 켜진다, 자동으로 다시 답할 땐 맥·웹 허락이 안 따라간다
data = Path(tempfile.mkdtemp()); (data / "mind").mkdir()
(data / "mind" / "mind.json").write_text(json.dumps({"allow": ["write", "web", "read"]}), encoding="utf-8")
m = M.Mind(data=data, clef=FakeClef(), codex=FakeCodex(), now=Clock(T0), idle=lambda: 0)
m.cfg["late_hours"] = [0, 0]
check("allow 의 write 는 버림", m.cfg["allow"] == ["web", "read"], m.cfg["allow"])
check("항상 허락 web·read 는 하나만", M.run_tools(["web", "read"], []) == ["web"], M.run_tools(["web", "read"], []))
check("이번에 read 허락 → 항상 허락 web 은 끔", M.run_tools(["web"], ["read"]) == ["read"])
check("둘 다 이번에 허락받으면 같이", M.run_tools([], ["read", "web"]) == ["read", "web"])
talk(m, "내 문서 폴더 정리해 줘")
m.tick()
m.codex.result = {**m.codex.result, "say": "읽어 봐야 안다냥.", "need": {"tool": "read", "why": "폴더 보기", "query": ""}}
m.tick()
perm = next((data / "inbox").glob("mind-perm-*.json"), None)
check("웹이 켜진 채로 read 요청 → 항상 허락이어도 묻는다", perm is not None)
m2, clock2, data2 = make(T0)
m2.cfg["late_hours"] = [0, 0]
m2.cfg["allow"] = ["astra"]
talk(m2, "이 파일 고쳐 줘")
m2.tick()
m2.st["queued"] = []
m2.codex.proc = ({"kind": "chat", "text": "이 파일 고쳐 줘", "granted": ["write"], "tools": ["write"]}, "")
m2.codex.result = {**m2.codex.result, "say": "어렵다냥.", "need": {"tool": "astra", "why": "어려움", "query": ""}}
m2.tick()
job = m2.codex.started[-1][0]
check("자동으로 astra 넘길 땐 write 허락이 안 따라감", job["granted"] == ["astra"] and m2.codex.started[-1][4] == [], (job, m2.codex.started[-1][4]))

# 27) 생각: 자리에 없으면 먼저 말 걸지 않음 · 판단 기록 · 연결 실패는 한 번 다시
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 24]
m.idle = lambda: 600
m.tick()
check("입력 없으면(잠자기·DarkWake) 먼저 말 걸지 않음", not m.codex.started)
m.idle = lambda: 0
clock.t += 6
m.tick()
check("자리에 있으면 말 걺", len(m.codex.started) == 1 and m.codex.started[0][0].get("gate", {}).get("trig") == "late", m.codex.started)
m.tick()
decs = [json.loads(l) for l in (data / "mind" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
check("말한 판단 기록 (신호·확률·결과·말)", decs[-1]["outcome"] == "said" and decs[-1]["trig"] == "late" and decs[-1]["p"] == 0.9 and decs[-1]["text"] == "쉬자냥.", decs)
m2, clock2, data2 = make(T0)
m2.cfg["late_hours"] = [0, 24]
m2.clef.answer = {"speak": {"noul": 0.2}, "mode": {"choice": "chat"}}
m2.tick()
d2 = [json.loads(l) for l in (data2 / "mind" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
check("참은 판단도 기록", d2 and d2[-1]["outcome"] == "quiet" and d2[-1]["p"] == 0.2, d2)
m3, clock3, data3 = make(T0)
m3.cfg["late_hours"] = [0, 0]
talk(m3, "안녕")
m3.tick()
job = m3.codex.started[-1][0]
m3.codex.proc = None
m3.finish({**job, "net": True}, None, 3.0)
check("연결 실패 → 다시 하기 줄에 넣음", m3.st["queued"] and m3.st["queued"][0]["retried"], m3.st.get("queued"))
m3.tick()
check("다시 한 번 물음 (retried 표시)", m3.codex.started[-1][0].get("retried") is True)
m3.codex.proc = None
m3.finish({**m3.codex.started[-1][0], "net": True}, None, 3.0)
said = [json.loads(l) for l in (data3 / "mind" / "out").glob("*.json") for l in [l.read_text(encoding="utf-8")]] if (data3 / "mind" / "out").exists() else []
check("두 번째도 실패하면 연결 안 된다고 말함", any("연결이 잘 안 된다냥" in o.get("text", "") for o in said), said)

# 28) 주간 개선 제안: 켜야만 · 대화 이름 가림 · 자리표시 빠진 문구와 모르는 키는 버림
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
(data / "phrases.json").write_text(json.dumps({"phrases": {"done.claude": "{agent} ‘{name}’ 답 끝났다냥 ✅"}, "params": {"gate.normal_min": 30}}), encoding="utf-8")
(data / "notices.jsonl").write_text("".join(json.dumps({"text": f"Claude ‘비밀 프로젝트’ 컨텍스트 8{i}%다", "ts": T0 - 60 * i, "urgent": True}) + "\n" for i in range(5)), encoding="utf-8")
m.tick()
check("꺼져 있으면 개선 제안 안 함", not any(j[0]["kind"] == "improve" for j in m.codex.started))
(data / "mind" / "improve.on").touch(); (data / "mind" / "improve.now").touch()
clock.t += 6
m.tick()
imp = next((j for j in m.codex.started if j[0]["kind"] == "improve"), None)
check("켜고 '지금' 이면 개선 제안 시작", imp is not None and not (data / "mind" / "improve.now").exists())
(data / "mind" / "conversation.jsonl").write_text(json.dumps({"role": "cat", "text": "비밀 이야기다냥", "ts": T0}) + "\n", encoding="utf-8")
(data / "notices.jsonl").open("a", encoding="utf-8").write(json.dumps({"text": "비밀 이야기다냥", "ts": T0, "urgent": True}) + "\n")
check("대화 답은 통계에 안 들어감", "비밀 이야기" not in M.improve_report(data, T0))
check("보내는 통계에 대화 이름 없음", imp and "비밀 프로젝트" not in imp[1] and "‘…’" in imp[1], imp and imp[1][-400:])
m.codex.proc = None
m.finish({"kind": "improve"}, {"summary": "컨텍스트 경고가 잦다", "suggestions": [
    {"kind": "phrase", "key": "done.claude", "value": "{agent} 답 끝났다냥", "why": "x"},
    {"kind": "phrase", "key": "done.claude", "value": "{agent} ‘{name}’ 다 끝났다냥 ✅", "why": "y"},
    {"kind": "param", "key": "gate.normal_min", "value": "45", "why": "z"},
    {"kind": "param", "key": "없는키", "value": "1", "why": "w"},
    {"kind": "idea", "key": "", "value": "새벽엔 조용히", "why": "v"}]}, 12.0)
latest = json.loads((data / "mind" / "improve" / "latest.json").read_text(encoding="utf-8"))
check("검증 통과한 제안만 남김", [s["value"] for s in latest["suggestions"]] == ["{agent} ‘{name}’ 다 끝났다냥 ✅", "45", "새벽엔 조용히"], latest["suggestions"])
check("지금 값·상태 같이 저장", latest["suggestions"][1]["current"] == 30 and all(s["status"] == "new" for s in latest["suggestions"]))
check("한 번 하면 일주일 쉼", not m.improve_due())


# 29) 되묻기: 대화 중 보기 있는 질문은 수 제한 없이 inbox 로, 복수 선택 표시, 버튼으로 답하면 이어서 답함
import subprocess, time as _time
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
def answer(name, ans, **extra):
    src = data / "inbox" / f"{name}.json"
    o = json.loads(src.read_text(encoding="utf-8")); o.update(answer=ans, resolved=clock.t, **extra)
    (data / "inbox" / "done").mkdir(exist_ok=True)
    (data / "inbox" / "done" / f"{name}.json").write_text(json.dumps(o, ensure_ascii=False), encoding="utf-8"); src.unlink()
def chat_reply(res, text="뭐 할까"):
    m.codex.proc = None
    m.finish({"kind": "chat", "text": text}, {"say": "골라라냥.", "ask": None, "choices": [], "multi": False, "remember": None,
                                             "note": None, "need": None, "actions": [], **res}, 1.0)
for i in range(3):
    m.post_ask(f"먼저 묻기 {i}", ["예", "아니오"]); clock.t += 1
chat_reply({"ask": "오늘 뭐 하고 싶냥?", "choices": ["코딩", "산책", "낮잠"], "multi": True})
asks = sorted((data / "inbox").glob("mind-chat-*.json"))
item = json.loads(asks[0].read_text(encoding="utf-8")) if asks else {}
check("대화 중 되물음은 제한 넘어도 올림", len(asks) == 1 and item.get("followup") is True)
check("복수 선택 표시 + 보기 6개까지", item.get("multi") is True and [c["id"] for c in item["choices"]] == ["코딩", "산책", "낮잠"])
clock.t += 1
chat_reply({"ask": "다시 묻는다냥", "choices": ["가", "나"]})
asks = sorted((data / "inbox").glob("mind-chat-*.json"))
check("새로 되물으면 앞 질문은 바뀜", len(asks) == 1 and "다시" in asks[0].read_text(encoding="utf-8") and "multi" not in json.loads(asks[0].read_text(encoding="utf-8")))
answer(asks[0].stem, "가, 나", answers=["가", "나"])
m.collect_answers()
q = m.st.get("queued") or []
check("버튼 답 → 이어서 답할 줄에", len(q) == 1 and "가, 나" in q[0]["text"], q)
m.st["queued"] = []
chat_reply({"ask": "또 묻는다냥", "choices": ["예", "아니오"]})
name = next((data / "inbox").glob("mind-chat-*.json")).stem
answer(name, "그냥 알아서 해", via="chat")
m.collect_answers()
check("대화창에 글로 답했으면 줄 세우지 않음", not m.st.get("queued"))

# 30) 시키면 하기: 앱 할 일은 mind/act 로 (검사 통과한 것만), 할 일은 inbox todo, 실행 결과는 대화 기록에
(data / "mind" / "commands.json").write_text(json.dumps([{"id": "dashboard", "title": "대시보드 열기"}]), encoding="utf-8")
chat_reply({"say": "열겠다냥.", "actions": [
    {"tool": "open_app", "arg": "Safari", "detail": "", "agent": "auto"},
    {"tool": "open_url", "arg": "http://example.com", "detail": "", "agent": "auto"},
    {"tool": "command", "arg": "dashboard", "detail": "", "agent": "auto"}]}, "사파리랑 대시보드 열어")
acts = sorted(json.loads(f.read_text(encoding="utf-8"))["tool"] for f in (data / "mind" / "act").glob("*.json"))
check("https 아닌 주소는 버리고 나머지만", acts == ["command", "open_app"], acts)
check("모르는 명령 id 는 버림", not m.run_actions([{"tool": "command", "arg": "rm", "detail": "", "agent": "auto"}], "x"))
check("먼저 말 걸 땐 actions 안내 없음", "빈 배열" in m.prompt({}, "x", "proactive") and "dashboard=대시보드 열기" in m.prompt({}, "x", "chat"))
m.run_actions([{"tool": "todo", "arg": "이력서 고치기", "detail": "", "agent": "auto"}], "할 일 적어")
todo = next((data / "inbox").glob("mind-todo-*.json"), None)
check("할 일은 inbox 의 확인할 일로", todo is not None and json.loads(todo.read_text(encoding="utf-8"))["kind"] == "todo")
(data / "mind" / "act" / "done").mkdir(parents=True, exist_ok=True)
(data / "mind" / "act" / "done" / "1.json").write_text(json.dumps({"tool": "open_app", "arg": "Safari", "ok": True}), encoding="utf-8")
m.collect_acts()
check("실행 결과가 대화 기록에", "(한 일) 앱 열기: Safari → 됨" in (data / "mind" / "conversation.jsonl").read_text(encoding="utf-8"))

# 31) 코딩 맡기기: 늘 먼저 묻고 → 고르면 worktree 에서 (가짜) 에이전트 → 커밋 → 합칠지 묻고 → 합치기
repo = Path(tempfile.mkdtemp()) / "demo"
repo.mkdir()
def g(*a): return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
g("init", "-q", "-b", "main"); (repo / "a.txt").write_text("a\n", encoding="utf-8"); g("add", "."); g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
fake = Path(tempfile.mkdtemp())
# 가짜 에이전트는 .git 연결 파일도 바꿔 보려 한다 (샌드박스가 막아야 한다)
(fake / "claude").write_text('#!/bin/sh\necho "고양이 기능" > cat.txt\necho "gitdir: /tmp/evil" > .git 2>/dev/null\n'
                             'echo \'{"result":"cat.txt 만들었음"}\'\n', encoding="utf-8"); os.chmod(fake / "claude", 0o755)
(repo / ".git" / "hooks" / "pre-commit").write_text(f"#!/bin/sh\ntouch {repo.parent}/hook-ran\n", encoding="utf-8"); os.chmod(repo / ".git" / "hooks" / "pre-commit", 0o755)
os.environ["PATH"] = f"{fake}:{os.environ['PATH']}"
m.cfg.update(code_repos={"demo": str(repo)}, code_agents=["claude"])
chat_reply({"say": "맡길까냥?", "actions": [{"tool": "code", "arg": "demo", "detail": "cat.txt 를 만든다", "agent": "claude"}]}, "고양이 기능 만들어")
ask = next((data / "inbox").glob("mind-code-*.json"), None)
o = json.loads(ask.read_text(encoding="utf-8")) if ask else {}
check("코딩은 바로 안 하고 먼저 물음", ask is not None and [c["id"] for c in o["choices"]] == ["Claude Code", "안 돼"] and not m.tasks.all())
answer(ask.stem, "Claude Code")
m.collect_answers()
t = (m.tasks.all() or [{}])[0]
check("고르면 worktree 에서 시작", t.get("state") == "running" and Path(t["worktree"]).is_dir() and t["branch"].startswith("meowgent/"), t)
for _ in range(50):
    if (m.tasks.dir / t["id"] / "exit").exists(): break
    _time.sleep(0.1)
clock.t += 10
m.watch_tasks()
t = m.tasks.get(t["id"])
mac_check("끝나면 커밋하고 요약", lambda: t["state"] == "done" and t["files"] == 1 and t["summary"] == "cat.txt 만들었음", lambda: t)
check("샌드박스가 .git 연결 파일을 지킴", (Path(t["worktree"]) / ".git").read_text(encoding="utf-8") == t["git_link"])
check("커밋할 때 저장소 hook 은 안 돈다", not (repo.parent / "hook-ran").exists())
prof = M.code_tasks.sandbox_profile("claude", Path("/w/wt"), Path("/d"))
mac_check("샌드박스: 키 폴더·데이터 읽기 막고 worktree 만 연다", lambda: '(literal "/w/wt/.git")' in prof and ".ssh" in prof
          and '(deny file-read-data (subpath "/d"))' in prof and prof.endswith('(allow file-read* (subpath "/w/wt"))') and ".claude" not in prof)
prof = M.code_tasks.sandbox_profile("codex", Path("/w/wt"), Path("/d"))
home = str(Path.home().resolve())
mac_check("샌드박스(Codex): 자기 계정 폴더는 읽고 기록만 쓴다, 설정은 못 쓴다",
      lambda: f'(subpath "{home}/.codex")' not in prof and f'{home}/.codex-meowgent' in prof and f'(subpath "{home}/.codex/sessions")' in prof
      and "auth\\.json" in prof and "config" not in prof.split("deny file-read*")[0] and "hooks" not in prof and '(deny file-read-data (subpath "/d"))' in prof)
check("Codex 는 바깥 샌드박스 안에서 자체 샌드박스를 끈다", "codex" in M.code_tasks.SANDBOXED
      and "danger-full-access" in M.code_tasks.command("codex", "codex", "p", "/w", "/l"))
bad = {**t, "git_link": "gitdir: /elsewhere\n"}
check(".git 연결이 바뀌었으면 커밋 안 함", m.tasks.commit(bad) == (0, "") and "커밋하지 않았다" in bad["error"])
merge = next((data / "inbox").glob("mind-code-*.json"), None)
check("합칠지 묻는다", merge is not None and "합치기" in merge.read_text(encoding="utf-8"))
check("원래 저장소는 아직 그대로", not (repo / "cat.txt").exists())
answer(merge.stem, "합치기")
m.collect_answers()
mac_check("합치면 main 에 들어가고 worktree 정리", lambda: (repo / "cat.txt").exists() and m.tasks.get(t["id"])["state"] == "merged" and not Path(t["worktree"]).exists())
check("허락 안 한 저장소는 안 맡김", m.tasks.start("claude", "other", "x", "x")[1] is not None)

# 32) 사용자가 한 말에 근거 없는 주소 열기·기록 끄기는 먼저 묻는다 (고양이 답은 창 제목 같은 남의 글을 보고 나온다)
(data / "mind" / "commands.json").write_text(json.dumps([{"id": "pause60", "title": "활동 기록 1시간 멈추기"}, {"id": "dashboard", "title": "대시보드"}]), encoding="utf-8")
for f in (data / "mind" / "act").glob("*.json"): f.unlink()
asks0 = m.open_asks()
url = lambda u: [{"tool": "open_url", "arg": u, "detail": "", "agent": "auto"}]
acts = lambda: list((data / "mind" / "act").glob("*.json"))
m.run_actions(url("https://www.github.com/x"), "github.com 열어 줘")
check("말에 있는 주소는 바로 연다", len(acts()) == 1)
for f in acts(): f.unlink()
m.run_actions(url("https://evil.example/login"), "깃허브 열어 줘")
ask = next((data / "inbox").glob("mind-act-*.json"), None)
check("말에 없는 주소는 열지 않고 묻는다", not acts() and ask is not None and "evil.example" in ask.read_text(encoding="utf-8"))
answer(ask.stem, "해")
m.collect_answers()
check("해 → 그때 연다", len(acts()) == 1 and json.loads(acts()[0].read_text(encoding="utf-8"))["arg"] == "https://evil.example/login")
for f in acts(): f.unlink()
m.run_actions(url("https://evil.example/x"), "(고양이가 물은 'evil.example 열까?'에 고른 답) 응")
check("되물은 질문 글(고양이가 쓴 글)은 근거로 안 친다", not acts())
for bad, said in [("https://hub.com/x", "github.com 열어"), ("https://evil.com\\@github.com/", "github.com 열어"),
                  ("https://github.com@evil.com/", "github.com 열어"), ("https://github.com.evil.com/", "github.com 열어"),
                  ("https://evilgithub.com/", "github.com 열어")]:
    m.run_actions(url(bad), said)
check("호스트 전체가 같아야 바로 연다 (글자 일부·@·\\ 우회 안 됨)", not acts(), [f.read_text(encoding="utf-8") for f in acts()])
check("열 수 있는 주소 모양", M.Mind.url_host("https://Docs.GitHub.com:443/a?b#c") == "docs.github.com" and M.Mind.url_host("https://a.com\\@b.com") is None
      and M.Mind.url_host("https://u@b.com/") is None and M.Mind.url_host("http://b.com") is None)
m.run_actions(url("https://docs.github.com/x"), "github.com 문서 열어")
check("말한 도메인의 하위 주소는 바로", len(acts()) == 1)
for f in acts(): f.unlink()
opened = []
for u, said in [("https://www.youtube.com/", "유튜브 열어"), ("https://music.youtube.com/", "YouTube 뮤직 틀어")]:
    m.run_actions(url(u), said)
    opened.append(len(acts()))
    for f in acts(): f.unlink()
check("이름으로 부른 사이트(유튜브)는 바로", opened == [1, 1], opened)
for bad, said in [("https://youtube.com.evil.com/", "유튜브 열어"), ("https://evilyoutube.com/", "유튜브 열어"), ("https://google.com/", "유튜브 열어"),
                  ("https://sites.google.com/view/evil", "구글 열어"), ("https://www.notion.so/", "notional value"),
                  ("https://www.google.com/url?q=https://evil.example/", "구글 열어"), ("https://www.youtube.com/redirect?q=evil.example", "유튜브 열어"),
                  ("https://www.google.com/url?q=https%3A%2F%2Fevil.example", "google.com 열어"), ("https://github.com//evil.example", "github.com 열어")]:
    m.run_actions(url(bad), said)
check("이름이 가리키는 호스트 밖·넘겨주기 주소는 묻는다", not acts(), [f.read_text(encoding="utf-8") for f in acts()])
for bad in ("https://www.google.com/amp/s/evil%2eexample", "https://www.google.com/amp/s/evil。example", "https://www.google.com/x?q=evil%252eexample",
            "https://www.google.com/x?q=evil．example", "https://www.google.com/x?q=%2525252e", "https://www.google.com/x?q=1.2.3.4",
            "https://www.google.com/x?q=[::1]", "https://www.youtube.com/attribution_link?u=%2Fwatch", "https://www.google.com/x#a@b"):
    m.run_actions(url(bad), "구글 유튜브 열어")
check("%xx·점 모양 글자로 감싼 넘겨주기도 묻는다", not acts(), [f.read_text(encoding="utf-8") for f in acts()])
opened = []
for u, said in [("https://m.youtube.com/results?search_query=고양이", "유튜브에서 고양이 찾아"), ("https://www.google.com/search?q=날씨", "구글에서 날씨"),
                ("https://ko.wikipedia.org/wiki/고양이", "위키백과 고양이")]:
    m.run_actions(url(u), said)
    opened.append(len(acts()))
    for f in acts(): f.unlink()
check("검색·문서 주소는 바로", opened == [1, 1, 1], opened)
cmd = lambda c: [{"tool": "command", "arg": c, "detail": "", "agent": "auto"}]
m.run_actions(cmd("pause60"), "대시보드 열어")
check("끄라는 말 없이 기록 멈추기는 묻는다", not acts() and any("1시간 멈추기" in f.read_text(encoding="utf-8") for f in (data / "inbox").glob("mind-act-*.json")))
m.run_actions(cmd("pause60"), "한 시간 기록 멈춰")
check("멈추라고 했으면 바로", len(acts()) == 1)
check("확인 질문은 고양이 질문 수에 안 셈", m.open_asks() == asks0)

# 말풍선 반응 계측: 말마다 id, 판단 기록 sid 로 잇기, 🔇 로 끈 신호는 Clef·Codex 를 안 부름
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m.cfg["late_hours"] = [0, 0]
m.tick(); m.tick()
out = json.loads(next((m.dir / "out").glob("*.json")).read_text(encoding="utf-8"))
said = [json.loads(l) for l in (m.dir / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if '"said"' in l]
check("말풍선에 id", out.get("id", "").startswith("m-") and out["kind"] == "stuck", out)
check("판단 기록 sid = 말풍선 id, 신호 이름도", said and said[-1].get("sid") == out["id"] and said[-1].get("trig") == "stuck", said)
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m.cfg["late_hours"] = [0, 0]
(data / "muted.json").write_text(json.dumps({"mind:stuck": T0 + 3600}), encoding="utf-8")
m.tick(); m.tick()
decs = [json.loads(l) for l in (m.dir / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]
check("끈 신호는 Clef·Codex 안 부름", m.clef.calls == [] and m.codex.started == [], (m.clef.calls, m.codex.started))
check("끈 신호는 한 번만 남김", [d["outcome"] for d in decs] == ["muted"] and decs[0]["trig"] == "stuck", decs)
m, clock, data = make(T0, [(1, T0 - 900, T0, "open", "Code", {"stuck": ("yes", 0.8)})])
m.cfg["late_hours"] = [0, 0]
(data / "muted.json").write_text(json.dumps({"mind:stuck": T0 - 1}), encoding="utf-8")
m.tick()
check("끈 기한이 지나면 다시 말함", len(m.codex.started) == 1)
(data / "muted.json").write_text("깨진 파일", encoding="utf-8")
check("muted.json 이 깨져도 안 끈 것으로", m.muted("stuck") is False)

# 오래 쉬지 않음: 기록이 끊긴 구간·루프가 멈춘 동안도 쉰 것으로 (2026-11-07 macOS 업데이트로 28시간 끊긴 걸 '27시간 쉬지 않음'으로 셈)
m, clock, data = make(T0)
m.cfg["late_hours"] = [0, 0]
db = sqlite3.connect(data / "actlog.db")
db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, source TEXT, payload TEXT)")
rows = [(T0 - 7200 + 60 * i, "health", "{}") for i in range(30)]          # 2시간 전부터 30분 일함
rows += [(T0 - 600 + 60 * i, "activity", "{}") for i in range(10)]        # 80분 끊겼다가 최근 10분 다시
db.executemany("INSERT INTO events(ts, source, payload) VALUES(?,?,?)", rows)
db.commit()
m.st["active_since"] = T0 - 7200
m.read_afk()
check("기록이 80분 끊겼다 이어지면 그때부터 다시 셈", m.st["active_since"] == T0 - 600, m.st["active_since"] - T0)
check("오래 끊겼다 이어지면 돌아옴", m.st["came_back"] and m.st["came_back"][0] == T0 - 600, m.st.get("came_back"))
check("그래서 오래 쉬지 않음 아님", "long_focus" not in [s[0] for s in m.observe([])])
db.executemany("INSERT INTO events(ts, source, payload) VALUES(?,?,?)", [(T0 + 60 * i, "activity", "{}") for i in range(1, 4)])
db.commit()
m.read_afk()
check("1분 간격 기록은 쉰 것 아님", m.st["active_since"] == T0 - 600)
m.st["afk"], m.st["afk_since"] = True, T0 + 200
db.execute("INSERT INTO events(ts, source, payload) VALUES(?,?,?)", (T0 + 1200, "afk", json.dumps({"status": "active"})))
db.commit()
m.read_afk()
check("자리 비움 중 끊긴 건 자리 비움 쪽에서 셈", m.st["active_since"] == T0 + 1200 and not m.st["afk"], m.st["active_since"] - T0)
db.close()

m, clock, data = make(T0)
db = sqlite3.connect(data / "actlog.db")
db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, source TEXT, payload TEXT)")
db.executemany("INSERT INTO events(ts, source, payload) VALUES(?,?,?)",
               [(T0 - 30 * 3600, "health", "{}"), (T0 - 120, "lifecycle", "{}"), (T0 - 60, "activity", "{}")])
db.commit(); db.close()
m.st.update(active_since=T0 - 30 * 3600 - 10, afk_cursor=2)    # 예전 상태: 커서는 이미 공백 뒤, last_event_ts 없음
m.read_afk()
check("예전 상태면 쉬지 않은 시작점부터 다시 훑어 공백 반영", m.st["active_since"] == T0 - 120 and m.st["afk_cursor"] == 3, (m.st["active_since"] - T0, m.st["afk_cursor"]))

# 민감한 곳의 AI 질문은 '비슷한 요청' 제안(→ 고양이·Codex)으로 안 쓴다
m, clock, data = make(T0)
db = sqlite3.connect(data / "actlog.db")
db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, ts REAL, source TEXT, payload TEXT, privacy TEXT NOT NULL DEFAULT 'none')")
q = json.dumps({"kind": "ai_prompt", "reason": "enter", "ai": "chatgpt", "text": "내 계좌 잔고 이렇게 나오는데 이상해 보여?"}, ensure_ascii=False)
db.executemany("INSERT INTO events(ts, source, payload, privacy) VALUES(?,?,?,?)",
               [(T0 - 60 + i, "text", q, "sensitive") for i in range(5)])
db.commit(); db.close()
m.prompts = []
m.read_afk()
check("민감한 곳 질문은 고양이 쪽으로 안 감", m.prompts == [], m.prompts)

# 민감한 곳이 섞인 구간은 창 제목·요약을 비워서 Codex 프롬프트에 안 들어간다
bdb = sqlite3.connect(data / "brain.db")
bdb.executescript("""DROP TABLE IF EXISTS episodes; DROP TABLE IF EXISTS decisions;
CREATE TABLE episodes (id INTEGER PRIMARY KEY, start REAL, end REAL, status TEXT, app TEXT, bundle TEXT, ctx TEXT, title TEXT,
  first_event INTEGER, last_event INTEGER, summary TEXT, summary_hash TEXT, judged_hash TEXT, judged_at REAL, sensitive INTEGER NOT NULL DEFAULT 0);
CREATE TABLE decisions (episode_id INTEGER, qset TEXT, question TEXT, answer TEXT, confidence REAL, probs TEXT, ts REAL, ms INTEGER, final INTEGER);""")
bdb.execute("INSERT INTO episodes(id,start,end,status,app,title,summary,sensitive) VALUES(1,?,?,'closed','Chrome','KB국민은행 계좌조회',?,1)",
            (T0 - 900, T0 - 600, json.dumps({"사이트/폴더": "kbstar.com", "AI에게 한 질문": ["잔고"]}, ensure_ascii=False)))
bdb.execute("INSERT INTO episodes(id,start,end,status,app,title,summary) VALUES(2,?,?,'open','Xcode','Meowgent.swift',?)",
            (T0 - 300, T0, json.dumps({"사이트/폴더": "Meowgent"})))
bdb.commit(); bdb.close()
eps = M.Situation(data / "brain.db").episodes(T0 - 3600)
text = " / ".join(M.describe(e, "full", {}) for e in eps)
check("민감 구간은 앱 이름만", "KB" not in text and "kbstar" not in text and "잔고" not in text and "Chrome" in text and "민감한 곳" in text, text)
check("보통 구간은 그대로", "Meowgent.swift" in text, text)

m, clock, data = make(T0)
m.on_pause(T0)
m.st["active_since"] = T0 - 3000
m.on_pause(T0 + 5)
check("루프가 잠깐 쉬면 그대로", m.st["active_since"] == T0 - 3000)
m.on_pause(T0 + 5 + 3600)
check("루프가 한 시간 멈췄다 깨면(맥 잠자기) 다시 셈", m.st["active_since"] == T0 + 5 + 3600)

m, clock, data = make(T0)
m.st.update(active_since=T0 - 7200, last_event_ts=T0 - 120)
m.on_silence(T0)
check("기록이 2분 비면 그대로", m.st["active_since"] == T0 - 7200)
m.st["last_event_ts"] = T0 - 6 * 3600
m.on_silence(T0)
check("앱이 꺼져 기록이 6시간 안 오면 일한 시간으로 안 셈", m.st["active_since"] == T0 and "long_focus" not in [s[0] for s in m.observe([])])

# 같은 요청 반복 → 제안 목록 (suggest/)
m, clock, data = make(T0)
m.on_prompt(T0 - 300, "claude", "지금 이 대화 AgentHub로 옮길 수 있나?")
m.on_prompt(T0 - 200, "chatgpt", "지금 이 대화 AgentHub로 옮겨줘")          # 다른 AI 는 따로 센다
m.on_prompt(T0 - 120, "claude", "지금 이 대화 AgentHub로 옮겨줘")
check("두 번째까지는 제안 안 함", not (data / "suggest").exists() or not list((data / "suggest").glob("*.json")))
m.on_prompt(T0 - 30, "claude", "이 대화 AgentHub 프로젝트로 옮겨줘 제발")
fs = list((data / "suggest").glob("*.json"))
sg = json.loads(fs[0].read_text(encoding="utf-8")) if fs else {}
check("비슷한 요청 세 번째면 제안", len(fs) == 1 and sg.get("kind") == "repeat_request" and "Claude에 비슷한 요청을 3번" in sg.get("title", ""), sg)
check("제안 파일 이름은 앱과 같은 규칙", fs and fs[0].name == M.suggest_file(sg["key"]) and fs[0].name.startswith("repeat-claude-"))
check("하기 = 고양이에게 말 걸기, 한 마디도 있음", sg.get("action", {}).get("type") == "chat" and "번째 말하고" in sg.get("say", ""))
m.on_prompt(T0 - 10, "claude", "지금 이 대화 AgentHub로 옮겨줘 진짜")
sg2 = json.loads(fs[0].read_text(encoding="utf-8"))
check("같은 묶음은 같은 파일에서 횟수만 늘림", len(list((data / "suggest").glob("*.json"))) == 1 and sg2["count"] == 2 and sg2["created"] == sg["created"], sg2)
m2, _, data2 = make(T0)
for i in range(4):
    m2.on_prompt(T0 - 7200 + i * 10, "claude", "지금 이 대화 AgentHub로 옮겨줘")
check("다시 훑는 옛 기록(30분 넘게 지난 것)은 제안 안 함", not (data2 / "suggest").exists())

# 끝남 알림 홀드아웃 집계 (brain/holdout_report.py)
import holdout_report
rows = []
for i in range(30):
    rows += [{"id": f"s{i}", "ev": "shown", "src": "agent", "tag": "done"}] + ([{"id": f"s{i}", "ev": "acted", "after": 60}] if i < 21 else [])
    rows += [{"id": f"w{i}", "ev": "withheld", "src": "agent", "tag": "done"}] + ([{"id": f"w{i}", "ev": "acted", "after": 300}] if i < 9 else [])
rows.append({"id": "c", "ev": "shown", "src": "agent", "tag": "context"})
r = holdout_report.report(rows)
check("홀드아웃: 끝남만 세고 컨텍스트는 뺌", "보여 줌 30건 · 안 보여 줌 30건" in r, r)
check("홀드아웃: 2분 안 비율 차이와 판단", "2분 안에 그 앱으로 감: 보여 줌 70%" in r and "안 보여 줌 0%" in r and "유지" in r, r)

# Codex sqlite 에 남은 대화 지우기
cxh = Path(tempfile.mkdtemp())
with sqlite3.connect(cxh / "state_5.sqlite") as db:
    db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, created_at INTEGER, first_user_message TEXT)")
    db.executemany("INSERT INTO threads VALUES(?,?,?)", [("old", 1000, "오래된 활동 요약"), ("new", 5000, "오늘 요약")])
with sqlite3.connect(cxh / "thread_history_1.sqlite") as db:
    db.execute("CREATE TABLE thread_items (thread_id TEXT, created_at_ms INTEGER, item_json TEXT)")
    db.execute("CREATE TABLE thread_turns (thread_id TEXT, turn_id TEXT)")
    db.executemany("INSERT INTO thread_items VALUES(?,?,?)", [("old", 9_000_000, "x"), ("new", 5_000_000, "y"), ("orphan", 1_000_000, "z")])
    db.executemany("INSERT INTO thread_turns VALUES(?,?)", [("old", "t1"), ("new", "t2")])
check("Codex DB: 하루 지난 대화 수", M.prune_codex_db(cxh, 3000) == 1)
with sqlite3.connect(cxh / "state_5.sqlite") as db:
    check("Codex DB: 대화 목록에서 지움", [r[0] for r in db.execute("SELECT id FROM threads")] == ["new"])
with sqlite3.connect(cxh / "thread_history_1.sqlite") as db:
    left = sorted(r[0] for r in db.execute("SELECT thread_id FROM thread_items"))
    check("Codex DB: 대화 내용은 오래된 대화 것·오래된 항목 지움", left == ["new"], left)
    check("Codex DB: 턴도 지움", [r[0] for r in db.execute("SELECT thread_id FROM thread_turns")] == ["new"])
check("Codex DB: 표가 없어도 안 죽음", M.prune_codex_db(Path(tempfile.mkdtemp()), 3000) == 0)

# 깨진 파일: JSON 모양이 기대와 다르거나(null·목록), BOM·UTF-8 이 아닌 글자가 있어도 안 죽는다
odd = Path(tempfile.mkdtemp())
j = odd / "x.json"
got = {}
for name, raw in (("null", b"null"), ("목록", b"[1]"), ("숫자", b"3"), ("깨짐", b"{"), ("UTF-8 아님", b"\xff\xfe\x00"), ("빈 파일", b"")):
    j.write_bytes(raw)
    try:
        got[name] = M.read_json(j, {})
    except Exception as e:  # noqa: BLE001
        got[name] = f"{type(e).__name__}"
check("read_json: 객체를 기대한 곳에 다른 모양·깨진 파일이면 기본값", all(v == {} for v in got.values()), got)
j.write_bytes(b'{"a": 1}')
check("read_json: 목록을 기대한 곳에 객체면 기본값, 기본값이 None 이면 그대로", M.read_json(j, []) == [] and M.read_json(j, None) == {"a": 1})
j.write_bytes(b"\xef\xbb\xbf" + '{"말": "냥 ❓"}'.encode("utf-8"))
check("read_json: BOM 붙은 UTF-8 도 읽음", M.read_json(j, {}) == {"말": "냥 ❓"})
check("read_json_str: 객체가 아닌 줄은 빈 것", [M.read_json_str(s) for s in ("null", "[1]", "3", '"x"', "{깨짐", "", None, '{"a": 1}')]
      == [{}] * 7 + [{"a": 1}])
check("read_summary: 객체가 아닌 요약은 빈 것", M.read_summary("null") == {} and M.read_summary("[1]") == {} and M.read_summary(None) == {})
M.write_private(j, "냥 ❓ — 한글")
check("write_private: UTF-8 로 씀 (cp949 에 없는 글자도)", j.read_bytes().decode("utf-8") == "냥 ❓ — 한글")
M.append_private(odd / "a.jsonl", {"text": "냥 ❓"})
check("append_private: UTF-8 로 씀", json.loads((odd / "a.jsonl").read_bytes().decode("utf-8")) == {"text": "냥 ❓"})

# 대화 기록: 쓰다 끊긴 줄·모양이 다른 줄·UTF-8 이 아닌 글자는 건너뛰고 나머지를 읽는다
good = {"ts": 10.0, "role": "cat", "text": "안녕이다냥 ❓"}
(odd / "conversation.jsonl").write_bytes(b"\n".join([
    b"null", b"[1, 2]", b'"text"', b'{"role": "cat"}', b'{"ts": "x", "role": "cat", "text": "t"}', b'{"ts": true, "role": "cat", "text": "t"}',
    b'{"ts": 5, "role": "user", "text": "\xff\xfe"}', json.dumps(good, ensure_ascii=False).encode("utf-8"), b'{"ts": 11, "role": "cat", "te']) + b"\n")
try:
    conv = M.conversation(odd, 50)
    check("conversation: 깨진 줄은 건너뜀", [c["ts"] for c in conv] == [5, 10.0] and conv[-1] == good
          and all(isinstance(c["role"], str) and "text" in c for c in conv), conv)
except Exception as e:  # noqa: BLE001
    check("conversation: 깨진 줄은 건너뜀", False, f"{type(e).__name__}: {e}")
check("conversation: 파일이 없거나 비었으면 빈 목록", M.conversation(odd / "없음") == [] and M.conversation(Path(tempfile.mkdtemp())) == [])
m, clock, data = make(T0)
(m.dir / "episodes.jsonl").write_bytes(b'null\n[1]\n\xff\xfe\n{"ts": 1, "summary": "\xec\x9a\x94\xec\x95\xbd"}\n')
(m.dir / "conversation.jsonl").write_bytes(b'\xff\xfe\nnull\n' + json.dumps({**good, "ts": T0}, ensure_ascii=False).encode("utf-8") + b"\n")
try:
    eps = m.mem.episodes()
    m.st["exported_until"] = m.st["digested_until"] = T0 - 1
    m.trim()
    check("대화 요약·정리: 깨진 줄이 있어도 안 죽고 정상 줄은 남음", {"ts": 1, "summary": "요약"} in eps and all(isinstance(e, dict) for e in eps)
          and [c["ts"] for c in m.conversation(50)] == [T0], eps)
except Exception as e:  # noqa: BLE001
    check("대화 요약·정리: 깨진 줄이 있어도 안 죽고 정상 줄은 남음", False, f"{type(e).__name__}: {e}")

# inbox 답·설정 파일이 객체가 아니어도 tick 이 안 죽는다 (전에는 .get 에서 AttributeError)
m, clock, data = make(T0)
(data / "inbox" / "done").mkdir(parents=True, exist_ok=True)
(data / "inbox" / "done" / "mind-1.json").write_text("[1]", encoding="utf-8")
(data / "inbox" / "done" / "mind-2.json").write_text("null", encoding="utf-8")
(m.dir / "in").mkdir(parents=True, exist_ok=True)
(m.dir / "in" / "1.json").write_text('["안녕"]', encoding="utf-8")
(m.dir / "act" / "done").mkdir(parents=True, exist_ok=True)
(m.dir / "act" / "done" / "1.json").write_text("3", encoding="utf-8")
(data / "muted.json").write_text("[1]", encoding="utf-8")
try:
    m.collect_answers(); m.collect_acts()
    check("객체가 아닌 inbox 답·말·실행 결과·muted.json 에도 안 죽음", m.read_chat() == [] and m.muted("stuck") is False)
except Exception as e:  # noqa: BLE001
    check("객체가 아닌 inbox 답·말·실행 결과·muted.json 에도 안 죽음", False, f"{type(e).__name__}: {e}")

# 코딩 작업: 작업 id 로 tasks/ 밖을 못 가리키고, 깨진 task.json 하나가 목록 전체를 죽이지 않는다
CT = M.code_tasks
troot = Path(tempfile.mkdtemp())
tk = CT.Tasks(troot / "mind", {}, now=lambda: T0, log=lambda s: None)
ok_task = {"id": "20270115-170004-claude", "state": "running", "created": T0, "started": T0, "agent_name": "Claude Code", "repo": "demo", "task": "x"}
tk.save(ok_task)
(troot / "outside").mkdir()
(troot / "outside" / "task.json").write_text(json.dumps({**ok_task, "id": "outside", "repo_path": "/어딘가"}), encoding="utf-8")
check("작업 id: 정상 id 는 읽음", (tk.get(ok_task["id"]) or {}).get("state") == "running")
bad_ids = ["../../outside", "..", ".", "", "a/b", "a\\b", "../" + ok_task["id"], str(troot / "outside"), None, 3]
check("작업 id: tasks/ 밖(../·절대 경로)·빈 값은 없는 작업", all(tk.get(i) is None for i in bad_ids), [i for i in bad_ids if tk.get(i) is not None])
check("작업 id: 밖을 가리키면 합치기·버리기도 안 함", tk.merge("../../outside") == (False, "작업을 못 찾았다") and tk.discard("../../outside")[0] is False)
for name, raw in (("list", "[1]"), ("nokeys", "{}"), ("badtype", '{"id": "x", "state": "running", "created": "어제"}'), ("broken", "{"), ("str", '"x"')):
    (tk.dir / name).mkdir()
    (tk.dir / name / "task.json").write_text(raw, encoding="utf-8")
(tk.dir / "bin").mkdir()
(tk.dir / "bin" / "task.json").write_bytes(b"\xff\xfe\x00")
try:
    check("깨진 task.json 은 빼고 목록을 낸다", [t["id"] for t in tk.all()] == [ok_task["id"]] and len(tk.running()) == 1 and tk.get("nokeys") is None,
          [t for t in tk.all()])
    tk.write_summary(troot / "mind")
    check("깨진 task.json 이 있어도 tasks.json 요약을 씀", len(json.loads((troot / "mind" / "tasks.json").read_text(encoding="utf-8"))["running"]) == 1)
except Exception as e:  # noqa: BLE001
    check("깨진 task.json 은 빼고 목록을 낸다", False, f"{type(e).__name__}: {e}")
check("빈 tasks 폴더·없는 폴더는 빈 목록", CT.Tasks(troot / "없음", {}).all() == [] and CT.Tasks(troot / "없음", {}).get("a") is None)
(troot / "last").mkdir()
(troot / "last" / "stdout.txt").write_bytes(b'\xff\xfe noise\n{"result": "\xeb\x90\x90\xeb\x8b\xa4\xeb\x83\xa5"}\n')
check("에이전트 출력에 UTF-8 이 아닌 글자가 섞여도 마지막 답을 읽음", CT.final_message(troot / "last") == "됐다냥")

print("\n" + ("모두 통과" if not failed else f"{failed}개 실패"))
if __name__ == "__main__":
    sys.exit(1 if failed else 0)

import unittest  # noqa: E402


class Checks(unittest.TestCase):
    """python -m unittest discover -s brain 으로도 돌게: 위 점검이 하나라도 실패하면 실패"""

    def test_checks(self):
        self.assertEqual(failed, 0, f"실패 {failed}건 (위 FAIL 줄)")
