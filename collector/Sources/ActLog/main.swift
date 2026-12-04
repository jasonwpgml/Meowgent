import AppKit
import ApplicationServices
import Carbon
import ServiceManagement

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    let dataDir = AppDelegate.resolveDataDir()
    static let appVersion = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "dev"

    /// 데이터 폴더: ~/Library/Application Support/Meowgent.
    /// 예전 이름(ActLog) 폴더만 있으면 옮기고, 옛 경로를 읽는 도구(brain 등)를 위해 심볼릭 링크를 남긴다.
    static func resolveDataDir() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let new = base.appendingPathComponent("Meowgent", isDirectory: true)
        let old = base.appendingPathComponent("ActLog", isDirectory: true)
        let fm = FileManager.default
        let oldIsLink = (try? fm.destinationOfSymbolicLink(atPath: old.path)) != nil
        if !fm.fileExists(atPath: new.path), fm.fileExists(atPath: old.path), !oldIsLink {
            do {
                try fm.moveItem(at: old, to: new)
                try fm.createSymbolicLink(at: old, withDestinationURL: new)
            } catch {
                return fm.fileExists(atPath: new.path) ? new : old
            }
        }
        return new
    }

    var store: Store!
    var tap = InputTap()
    var clicks: ClickResolver!
    var text: TextCapture!
    var browser: BrowserWatcher!
    var apps: AppWatcher!
    var system: SystemWatcher!
    var pet: PetController?
    let agents = AgentMonitor()
    lazy var quota = QuotaWatch(dataDir: dataDir)
    let resources = ResourceWatch()
    lazy var shortcuts = ShortcutCoach(dataDir: dataDir)
    lazy var mind = MindBridge(dataDir: dataDir)
    lazy var launcher = Launcher(dataDir: dataDir)
    lazy var dashboard = Dashboard(dataDir: dataDir)
    lazy var suggestions = Suggestions(dataDir: dataDir)
    lazy var forward = InboxForward(dataDir: dataDir)
    lazy var bridge = BridgeInbox(dataDir: dataDir)
    lazy var reactions = Reactions(dataDir: dataDir)
    var statusItem: NSStatusItem!
    /// 메뉴 막대가 밝아지거나 어두워지면 손을 다시 그린다 (배터리 손은 템플릿이 아니라 색을 직접 정함)
    private var menuBarAppearance: NSKeyValueObservation?
    /// 메뉴바 손을 마지막으로 그린 바탕 (어두운 메뉴 막대인지). 같으면 외관 알림이 와도 다시 그리지 않는다
    private var iconDrawnDark: Bool?
    var resumeTimer: Timer?
    var permissionTimer: Timer?
    var purgeTimer: Timer?
    var axStarted = false
    var tapStarted = false

    let agent = LaunchAgent()

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 인스턴스 정리: launchd가 띄운 쪽(꺼지면 다시 켜 줌)이 주인이다.
        //  - launchd 쪽: 직접 열린 다른 ActLog가 있으면 종료시키고 이어받는다.
        //  - 직접 열린 쪽: 다른 ActLog가 있으면 빠지고, 없으면 기록을 시작한 뒤 launchd 쪽 실행을 요청한다.
        //    launchd 쪽이 뜨면 이 프로세스를 종료시킨다. 요청이 실패해도 이 프로세스가 계속 기록한다.
        let fromLaunchd = ProcessInfo.processInfo.environment["ACTLOG_LAUNCHD"] == "1"
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .filter { $0.processIdentifier != getpid() }
        if fromLaunchd {
            others.forEach { $0.terminate() }
        } else if !others.isEmpty {
            exit(0)
        } else if agent.isLoaded {
            agent.kickstart()
        }
        let hadData = FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("actlog.db").path)
        do {
            store = try Store(dir: dataDir)
        } catch {
            NSAlert(error: error).runModal()
            NSApp.terminate(nil)
            return
        }
        Log.url = dataDir.appendingPathComponent("actlog.log")
        Privacy.config = Config.load(dir: dataDir)
        PhraseTable.current = PhraseTable.load(dir: dataDir)
        purgeOld()
        purgeTimer = Timer.scheduledTimer(withTimeInterval: 6 * 3600, repeats: true) { [weak self] _ in self?.purgeOld() }
        Log.write("Meowgent \(AppDelegate.appVersion) 시작, DB: \(store.path.path)")
        // 활동 기록은 옵트인. 처음 켤 때 묻고, 이미 기록이 있던 설치는 켠 상태를 유지한다.
        if UserDefaults.standard.object(forKey: "recordingEnabled") == nil {
            UserDefaults.standard.set(hadData ? true : askRecordingConsent(), forKey: "recordingEnabled")
        }
        if !recordingEnabled { Context.shared.update { $0.paused = true } }
        store.write(Event("lifecycle", payload: ["event": "start", "version": AppDelegate.appVersion]), force: true)

        clicks = ClickResolver(store: store)
        text = TextCapture(store: store)
        browser = BrowserWatcher(store: store)
        let aiResponses = AIResponseCapture(store: store)
        text.aiResponses = aiResponses
        browser.aiResponses = aiResponses
        apps = AppWatcher(store: store, text: text, browser: browser)
        system = SystemWatcher(store: store, tap: tap)
        apps.beforeContextChange = { [weak self] in self?.system.checkClipboard() }
        system.onAway = { [weak self] in self?.reactions.away() }
        tap.onKey = { [weak self] isReturn, shift in
            self?.text.keyPressed(isReturn: isReturn, shift: shift)
            self?.pet?.onKey()
        }
        tap.onPaste = { [weak self] in
            guard let self else { return }
            let r = self.system.recordPaste(field: self.text.currentField, secure: self.text.secureFocus)
            self.text.notePaste(chars: r.chars, privacy: r.privacy)
            if r.sensitive {
                let s = Context.shared.snapshot
                let t = "🔑 방금 붙여넣은 거에 키·토큰·카드번호 같은 게 있다냥. 꼭 확인해 봐라냥\n붙여넣은 곳: \(s.app ?? "?")\(s.url.map { " · " + (URL(string: $0)?.host ?? "") } ?? "")"
                self.pet?.notify(t, urgent: true, track: self.reactions.track(src: "secret", kind: "secret", text: t, canMute: false))
            }
        }
        tap.onClick = { [weak self] p, b, ts, mono in self?.clicks.resolve(point: p, button: b, ts: ts, mono: mono) }
        tap.onChord = { [weak self] chord in self?.shortcuts.chord(chord) }
        clicks.onShortcutClick = { [weak self] c, pid in self?.shortcuts.clicked(c, pid: pid) }
        shortcuts.start()

        setupMenu()
        forward.start()
        bridge.start()
        startPet()
        launcher.canPersist = { [weak self] in self?.recordingEnabled == true }
        launcher.notify = { [weak self] t in self?.pet?.notify(t, urgent: false) }
        launcher.commands = [("Meowgent 대시보드", ["대시보드", "질문", "경고", "알림", "dashboard"], "rectangle.3.group",
                              { [weak self] in self?.dashboard.show() })]
        launcher.start()
        system.start()
        registerAgent()

        // 권한 요청: 손쉬운 사용(창 제목·입력창·클릭 대상) + 입력 모니터링(키·마우스 횟수)
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(opts)
        if !CGPreflightListenEventAccess() { _ = CGRequestListenEventAccess() }
        startWhenPermitted()
        permissionTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            self?.startWhenPermitted()
        }
    }

    func purgeOld() {
        let c = Config.load(dir: dataDir)
        guard c.canPurge else { return }
        store.purge(contentDays: c.contentRetentionDays, allDays: c.retentionDays, limit: c.purgeLimit(dataDir: dataDir))
    }

    var recordingEnabled: Bool { UserDefaults.standard.bool(forKey: "recordingEnabled") }

    /// 처음 실행: 활동 기록을 켤지 묻는다. 기본은 "고양이만".
    func askRecordingConsent() -> Bool {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "고양이만 둘까요, 활동도 기록할까요?"
        a.informativeText = """
        Meowgent는 활동 기록을 켜면 앞에 있는 앱·창 제목, 브라우저 주소, 입력한 글, 클릭한 버튼, 복사·붙여넣기 내용을 이 맥 안에만 저장합니다 (~/Library/Application Support/Meowgent). 외부로 보내는 것은 없습니다.
        비밀번호 칸, 은행·결제 사이트, 시크릿 창, 터미널은 기록하지 않습니다.

        고양이만 두면 저장하지 않습니다. 고양이·단축키 힌트·사용량 리마인드는 그대로 동작합니다. 메뉴바에서 언제든 바꿀 수 있습니다.
        """
        a.addButton(withTitle: "고양이만")
        a.addButton(withTitle: "활동 기록도 켜기")
        return a.runModal() == .alertSecondButtonReturn
    }

    /// 권한은 실행 중에 나중에 허용될 수 있으니 될 때까지 다시 시도한다.
    func startWhenPermitted() {
        if !axStarted && AXIsProcessTrusted() {
            AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.5)
            apps.start()
            axStarted = true
            Log.write("손쉬운 사용 권한 확인 → 앱/창/입력 수집 시작")
        }
        // 권한 없이 만든 탭은 나중에 권한이 생겨도 이벤트를 못 받으므로, 권한 확인 후에만 만든다.
        if !tapStarted && (CGPreflightListenEventAccess() || AXIsProcessTrusted()) && tap.start() {
            tapStarted = true
            Log.write("입력 탭 시작")
        }
        if axStarted && tapStarted { permissionTimer?.invalidate(); permissionTimer = nil }
        updateStatusIcon()
    }

    // MARK: 메뉴바

    /// Meowgent 고양이 (그림 파일이 앱에 들어 있을 때만)
    func startPet() {
        guard UserDefaults.standard.object(forKey: "petEnabled") as? Bool ?? true else { return }
        let p = PetController(dataDir: dataDir)
        p.isPaused = { Context.shared.snapshot.paused }
        p.setPaused = { [weak self] on in on ? self?.pause(minutes: nil) : self?.resume() }
        p.contextLine = {
            let s = Context.shared.snapshot
            guard let app = s.app else { return nil }
            if s.blocked { return app }
            return s.window.map { "\(app) — \(String($0.prefix(40)))" } ?? app
        }
        p.topMenu = { [weak self] m in self?.resources.addCard(to: m) }
        p.agentSummary = { [weak self] in
            [self?.agents.summary ?? "", self?.quota.attention ?? "", self?.resources.attention ?? "",
             (self?.suggestions.items.count ?? 0) > 0 ? "💡 제안 \(self?.suggestions.items.count ?? 0)개 (우클릭 › 💡)" : "",
             self?.mind.isOff == false ? self?.mind.quotaLine ?? "" : ""]
                .filter { !$0.isEmpty }.joined(separator: "\n")
        }
        // 고양이 메뉴 맨 위에는 손이 가야 하는 것만: 컨텍스트가 높은 대화 · 한도 임박 (맥 상태는 카드가 보여 준다)
        p.menuSummary = { [weak self] in
            [self?.agents.hot ?? "", self?.quota.attention ?? ""].filter { !$0.isEmpty }.joined(separator: "\n")
        }
        p.actionMenu = { [weak self] m in self?.mind.addTalkItem(to: m) }
        p.extraMenu = { [weak self] m in
            self?.dashboard.addMenuItems(to: m)
            self?.addAgentsMenu(to: m)
        }
        shortcuts.show = { [weak p] h in p?.keyHint(h.keys, h.title) ?? false }
        // 숫자만 다른 같은 알림은 잠깐 다시 말하지 않는다 (NoticeBatch.Gate). 고양이 대화 답은 거르지 않는다
        // 말풍선마다 반응(보임·답함·무시·👎·🔇)을 reactions.jsonl 에 남긴다. 🔇 로 끈 종류는 다음 아침까지 말하지 않는다
        quota.notify = { [weak self, weak p] n in
            guard let self, self.allow("quota"), self.gate(n.text, urgent: n.urgent) else { return }
            p?.notify(n.text, urgent: n.urgent, validUntil: n.validUntil, track: self.reactions.track(src: "quota", kind: "quota", text: n.text, canMute: true))
        }
        resources.notify = { [weak self, weak p] n in
            guard let self, self.allow("resource"), self.gate(n.text, urgent: n.urgent) else { return }
            p?.notify(n.text, urgent: n.urgent, validUntil: n.validUntil, detail: n.detail,
                      track: self.reactions.track(src: "resource", kind: "resource", text: n.text, canMute: true,
                                                  act: .app(["com.apple.ActivityMonitor"])))
        }
        quota.codexFallback = { [weak self] in self?.agents.codexWindows ?? [] }
        // 에이전트 말풍선: 누르면 그 대화가 열린 앱으로. 10분 안에 그 앱으로 가면 '관련 행동'
        // 홀드아웃 실험 (2026-11-11 ~ phrases.json holdout.done_until): 답 끝남은 holdout.done_p 확률로 안 보여 주고 withheld 로만 남긴다.
        // 보여 준 것과 안 보여 준 것의 '10분 안에 그 앱으로 감' 비율을 비교해 이 알림이 행동을 바꾸는지 본다 (brain/holdout_report.py)
        agents.notify = { [weak self, weak p] n in
            guard let self, self.allow("agent"), self.gate(n.text, urgent: n.urgent) else { return }
            let act = n.app.map { ReactionRules.Act.app([$0]) }
            let tag = n.done ? "done" : "context"
            let t = PhraseTable.current
            if n.done, ReactionRules.holdout(p: t.param("holdout.done_p"), until: t.param("holdout.done_until"),
                                             now: Date().timeIntervalSince1970, roll: Double.random(in: 0..<1)) {
                self.reactions.track(src: "agent", kind: "agent", text: n.text, canMute: true, act: act, tag: tag).record("withheld")
                Log.write("끝남 알림 보류 (홀드아웃 실험): \(n.text.replacingOccurrences(of: "\n", with: " / "))")
                return
            }
            let open = n.app.flatMap { b in Self.appName(b).map { name in NoticeOpen(title: "\(name) 열기", run: { Self.activate(b) }) } }
            p?.notify(n.text, urgent: n.urgent, open: open,
                      track: self.reactions.track(src: "agent", kind: "agent", text: n.text, canMute: true, act: act, tag: tag))
        }
        mind.say = { [weak self, weak p] l in
            guard let self else { return }
            // 먼저 말 건 것(신호 이름)만 끌 수 있다. 사용자가 건 말에 한 답(chat)과 앱이 낸 말(kind 없음)은 끄지 않는다
            let kind = "mind:" + (l.kind ?? "system")
            let mutable = l.kind.map { !["chat", "say", "system"].contains($0) } ?? false
            if mutable, !self.allow(kind) { return }
            // 쉬라는 말(오래 쉬지 않음·늦은 시간)은 10분 안에 자리를 비우면 '관련 행동'
            let act: ReactionRules.Act? = ["long_focus", "late"].contains(l.kind ?? "") ? .away : nil
            p?.notify(l.text, urgent: l.urgent, reply: { [weak self] in self?.mind.talk() },
                      track: self.reactions.track(src: "mind", kind: kind, text: l.text, id: l.id, canMute: mutable, act: act))
        }
        mind.opened = { [weak self] in self?.reactions.chatOpened() }
        forward.notify = { [weak self, weak p] t in
            guard let self, self.allow("forward") else { return }
            p?.notify(t, urgent: false, track: self.reactions.track(src: "forward", kind: "forward", text: t, canMute: true))
        }
        mind.trick = { [weak p] name in p?.trick(name) }
        // 대화로 부를 수 있는 기능 (고양이가 actions 의 command 로 이 id 만 쓴다). 되돌리기 어려운 것(종료·권한·삭제)은 넣지 않는다
        var cmds: [(id: String, title: String, run: () -> Void)] = [
            ("dashboard", "대시보드 열기", { [weak self] in self?.dashboard.show() }),
            ("dashboard_inbox", "대시보드 질문 탭", { [weak self] in self?.dashboard.showTab(.inbox) }),
            ("dashboard_suggest", "대시보드 제안 탭 (해 줄 만한 것 목록)", { [weak self] in self?.dashboard.showTab(.suggest) }),
            ("dashboard_tasks", "대시보드 작업 탭 (맡긴 코딩)", { [weak self] in self?.dashboard.showTab(.tasks) }),
            ("dashboard_thinking", "대시보드 생각 탭 (고양이 판단 기록)", { [weak self] in self?.dashboard.showTab(.thinking) }),
            ("launcher", "앱 검색 런처 열기", { [weak self] in self?.launcher.show(.search) }),
            ("clipboard", "클립보드 기록 열기", { [weak self] in self?.launcher.show(.clipboard) }),
            ("resources", "리소스(CPU·메모리) 대시보드 열기", { [weak self] in self?.resources.openDashboard() }),
            ("pause15", "활동 기록 15분 멈추기", { [weak self] in self?.pause(minutes: 15) }),
            ("pause60", "활동 기록 1시간 멈추기", { [weak self] in self?.pause(minutes: 60) }),
            ("resume", "활동 기록 다시 하기", { [weak self] in self?.resume() }),
            ("pet_toggle", "고양이 숨기기·보이기", { [weak self] in self?.togglePet() }),
            ("toys_off", "고양이 장난감 치우기", { [weak p] in p?.trick("toy-off") }),
            ("data_folder", "데이터 폴더 열기", { [weak self] in self?.openData() }),
        ]
        for (id, name) in [("stretch", "기지개"), ("loaf", "식빵 굽기"), ("knead", "꾹꾹이"), ("run", "달리기"), ("jump", "점프"),
                           ("groom", "그루밍"), ("wash", "고양이 세수"), ("sprawl", "쭉 뻗기"), ("home", "집으로 가기"), ("toy-yarn", "털실뭉치 꺼내기")] {
            cmds.append(("trick_" + id, "고양이 재주: " + name, { [weak p] in p?.trick(id) }))
        }
        mind.commands = cmds
        PetController.tirednessSource = { [weak self] in self?.mind.isOff == false ? self?.mind.tiredness ?? 0 : 0 }
        mind.start()
        agents.frontBundle = { Context.shared.snapshot.bundle }
        agents.start()
        quota.start()
        // 제안 목록: 고양이는 그때 한 마디 하고(say, 1시간에 한 번), 목록에는 남아 대시보드 '제안' 탭에서 한꺼번에 고른다
        dashboard.suggestions = suggestions
        suggestions.say = { [weak self, weak p] it in
            guard let self, let text = it.say, self.allow("suggest:" + it.kind) else { return }
            p?.notify(text, urgent: false, open: NoticeOpen(title: "제안 목록 보기", run: { [weak self] in self?.dashboard.showTab(.suggest) }),
                      track: self.reactions.track(src: "suggest", kind: "suggest:" + it.kind, text: text, id: "s-" + it.id, canMute: true))
        }
        suggestions.run = { [weak self] a, _ in
            guard let self else { return false }
            switch a.type {
            case "chat": self.mind.send(a.value); self.mind.talk(); return true
            case "open": return URL(string: a.value).map { NSWorkspace.shared.open($0) } ?? false
            case "app": Self.activate(a.value); return true
            case "cleanup": return self.resources.cleaner.quitFromSuggestion(path: a.value)
            default: return false
            }
        }
        resources.cleaner.suggest = { [weak self] o in self?.suggestions.add(o) }
        resources.cleaner.unsuggest = { [weak self] k in self?.suggestions.resolve(key: k) }
        suggestions.start()
        resources.dataDir = dataDir
        resources.onIconChange = { [weak self] in self?.updateStatusIcon() }
        resources.start()
        p.start()
        pet = p
    }

    private var noticeGate = NoticeBatch.Gate()
    /// 🔇 로 끈 종류면 말하지 않는다 (다음 아침까지)
    private func allow(_ kind: String) -> Bool {
        if reactions.isMuted(kind) { Log.write("끈 종류라 안 말함: \(kind)"); return false }
        return true
    }

    private func gate(_ text: String, urgent: Bool) -> Bool {
        noticeGate.allow(text, urgent: urgent, now: Date().timeIntervalSince1970)
    }

    @objc func putToysAway() { pet?.trick("toy-off") }

    @objc func togglePet() {
        if let pet { pet.toggleHidden() } else { startPet() }
    }

    func setupMenu() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu
        // 그림을 바꾸면 AppKit 이 화면마다 메뉴 막대 사본을 다시 그리며 외관을 다시 넣어 이 알림이 또 온다.
        // 그대로 다시 그리면 끝없이 돌아서 (코어 하나의 80%) 밝음·어두움이 실제로 바뀐 때만 그린다
        menuBarAppearance = statusItem.button?.observe(\.effectiveAppearance) { [weak self] button, _ in
            let dark = button.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            DispatchQueue.main.async {
                guard let self, self.iconDrawnDark != dark else { return }
                self.updateStatusIcon()
            }
        }
        updateStatusIcon()
    }

    func updateStatusIcon() {
        let s = Context.shared.snapshot
        let ok = axStarted && tap.isEnabled
        let tip = s.paused ? (recordingEnabled ? "Meowgent: 일시정지" : "Meowgent: 고양이만 (기록 꺼짐)") : (ok ? "Meowgent: 기록 중" : "Meowgent: 권한 필요")
        // 고양이 손: 기록 중 = 또렷하게, 일시정지 = 흐리게, 권한 필요 = 옆에 "!"
        // 손 = 배터리: 회색 손이 배터리만큼 차고, 전원이 연결돼 있으면 번개, 맨 아래에 숫자 (MenuBarIcon)
        // 채운 색: 평소엔 메뉴 막대 기본색(흰색·검은색), 맥이 바쁘면 주황, 많이 바쁘면 빨강 (CPU 30초 평균·메모리 압박)
        guard let button = statusItem?.button else { return }
        let level = resources.iconLevel
        let battery = resources.latest?.battery
        let busy = level >= 2 ? " · 맥이 많이 바쁘다냥" : (level == 1 ? " · 맥이 바쁘다냥" : "")
        let power = battery.map { " · 배터리 \($0.percent)%" + ($0.charging ? " 충전 중" : ($0.onBattery ? "" : " 전원 연결")) } ?? ""
        let dark = button.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        iconDrawnDark = dark
        button.image = MenuBarIcon.image(percent: battery?.percent, plugged: battery.map { !$0.onBattery } ?? false,
                                         fill: level >= 2 ? .systemRed : (level == 1 ? .systemOrange : nil), dark: dark,
                                         number: resources.batteryNumberOn)
        button.image?.accessibilityDescription = tip + busy + power
        button.imagePosition = .imageLeading
        button.appearsDisabled = s.paused
        button.title = (!s.paused && !ok) ? "!" : ""
        button.toolTip = tip + busy + power
    }

    /// 메뉴 막대 메뉴: 맥 상태 카드 → 기록 상태 → 자주 쓰는 것 → 설정 묶음 → 앱
    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        resources.addCard(to: menu)
        let s = Context.shared.snapshot
        let ax = AXIsProcessTrusted(), input = CGPreflightListenEventAccess()
        func info(_ t: String) { let i = NSMenuItem(title: t, action: nil, keyEquivalent: ""); i.isEnabled = false; menu.addItem(i) }

        let state = s.paused ? (recordingEnabled ? "⏸ 일시정지 중" : "○ 고양이만 (활동 기록 꺼짐)") : "● 활동 기록 중"
        info("\(state) · 이번 실행 \(store.written)건 · DB \(ByteCountFormatter.string(fromByteCount: store.sizeBytes, countStyle: .file))")
        if !ax { menu.addItem("⚠︎ 손쉬운 사용 권한 필요 — 열기…", #selector(openAXSettings), target: self) }
        if !input { menu.addItem("⚠︎ 입력 모니터링 권한 필요 — 열기…", #selector(openInputSettings), target: self) }
        if IsSecureEventInputEnabled() { info("⚠︎ 다른 앱이 보안 입력 사용 중 (키 횟수 수집 중단)") }
        forward.addMenuItems(to: menu)
        bridge.addMenuItems(to: menu)
        menu.addItem(.separator())

        dashboard.addMenuItems(to: menu)
        if pet != nil { mind.addTalkItem(to: menu) }
        if s.paused {
            menu.addItem(recordingEnabled ? "▶︎ 다시 기록" : "▶︎ 활동 기록 켜기", #selector(resume), target: self)
        } else {
            let p = NSMenuItem(title: "⏸ 기록 멈추기", action: nil, keyEquivalent: "")
            let pm = NSMenu()
            pm.addItem("15분", #selector(pause15), target: self)
            pm.addItem("1시간", #selector(pause60), target: self)
            pm.addItem("끄기 (고양이만, 다시 켤 때까지)", #selector(pauseManual), target: self)
            p.submenu = pm
            menu.addItem(p)
        }
        menu.addItem(.separator())

        if let pet {
            menu.addItem(pet.isHidden ? "🐈 고양이 보이기" : "🐈 고양이 숨기기", #selector(togglePet), target: self)
            if pet.hasToys { menu.addItem("🧺 고양이 장난감 치우기", #selector(putToysAway), target: self) }
            let set = NSMenuItem(title: "🐈 고양이 설정", action: nil, keyEquivalent: "")
            let sm = NSMenu()
            pet.fillSettings(sm)
            if sm.numberOfItems > 0 { sm.addItem(.separator()) }
            mind.addToggle(to: sm)
            set.submenu = sm
            menu.addItem(set)
        }
        addAgentsMenu(to: menu)
        resources.addMenuItems(to: menu)
        shortcuts.addMenuItems(to: menu)
        launcher.addMenuItems(to: menu)
        menu.addItem(.separator())

        let adv = NSMenuItem(title: "🛠 Meowgent", action: nil, keyEquivalent: "")
        let am = NSMenu()
        am.addItem("데이터 폴더 열기", #selector(openData), target: self)
        am.addItem("설정 파일(config.json) 열기", #selector(openConfig), target: self)
        am.addItem("로그인 시 자동 실행 · 꺼지면 다시 켜기", #selector(toggleLogin), target: self).state = agent.isInstalled ? .on : .off
        am.addItem(.separator())
        am.addItem("Meowgent 정보…", #selector(showAbout), target: self)
        am.addItem("Meowgent 다시 시작", #selector(relaunch), target: self)
        adv.submenu = am
        menu.addItem(adv)
        menu.addItem("Meowgent 종료", #selector(quit), target: self)
    }

    /// 🤖 에이전트·한도: 최근 대화마다 컨텍스트 + Codex 한도 + 한도·리셋권 (고양이 메뉴와 메뉴 막대 둘 다)
    func addAgentsMenu(to menu: NSMenu) {
        let top = NSMenuItem(title: agents.hot.isEmpty ? "🤖 에이전트·한도" : "🤖 에이전트·한도 ⚠︎", action: nil, keyEquivalent: "")
        let sub = NSMenu()
        func info(_ t: String) { let i = NSMenuItem(title: t, action: nil, keyEquivalent: ""); i.isEnabled = false; sub.addItem(i) }
        let lines = agents.summary.split(separator: "\n")
        if lines.isEmpty { info("최근 30분 안에 움직인 대화 없다냥") }
        for l in lines { info(String(l)) }
        mind.addQuotaLine(to: sub)
        sub.addItem(.separator())
        quota.fillMenu(sub)
        top.submenu = sub
        menu.addItem(top)
    }

    static func appName(_ bundle: String) -> String? {
        guard let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundle) else { return nil }
        return FileManager.default.displayName(atPath: u.path).replacingOccurrences(of: ".app", with: "")
    }

    /// 그 앱을 앞으로 (안 떠 있으면 연다)
    static func activate(_ bundle: String) {
        guard let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundle) else { return }
        let c = NSWorkspace.OpenConfiguration()
        c.activates = true
        NSWorkspace.shared.openApplication(at: u, configuration: c)
    }

    func pause(minutes: Double?) {
        text.commit(reason: "pause")
        Context.shared.update { $0.paused = true }
        store.write(Event("lifecycle", payload: ["event": "pause", "minutes": minutes ?? -1]), force: true)
        resumeTimer?.invalidate()
        if minutes == nil {
            UserDefaults.standard.set(false, forKey: "recordingEnabled")
            launcher.recordingOff()
        }
        resources.cleaner.recordingChanged()
        if let minutes {
            resumeTimer = Timer.scheduledTimer(withTimeInterval: minutes * 60, repeats: false) { [weak self] _ in self?.resume() }
        }
        updateStatusIcon()
    }

    @objc func pause15() { pause(minutes: 15) }
    @objc func pause60() { pause(minutes: 60) }
    @objc func pauseManual() { pause(minutes: nil) }
    @objc func resume() {
        resumeTimer?.invalidate()
        UserDefaults.standard.set(true, forKey: "recordingEnabled")
        Context.shared.update { $0.paused = false }
        resources.cleaner.recordingChanged()
        store.write(Event("lifecycle", payload: ["event": "resume"]), force: true)
        updateStatusIcon()
    }

    @objc func openAXSettings() {
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")!)
    }
    @objc func openInputSettings() {
        NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent")!)
    }
    @objc func openData() { NSWorkspace.shared.open(dataDir) }
    @objc func showAbout() {
        NSApp.activate(ignoringOtherApps: true)
        let a = NSAlert()
        a.messageText = "Meowgent \(AppDelegate.appVersion)"
        a.informativeText = """
        맥 화면 위를 돌아다니며 할 일을 챙겨 주는 검은 고양이.
        Made by JSonJh (https://github.com/jasonwpgml)

        고양이 그림은 실제 고양이 사진·영상의 실루엣을 따서 직접 찍었습니다. 글꼴 갈무리11(OFL), 참고한 공개 코드와 사진 출처는 "라이선스 보기"에 있습니다.
        """
        a.addButton(withTitle: "닫기")
        a.addButton(withTitle: "라이선스 보기")
        if a.runModal() == .alertSecondButtonReturn, let u = Bundle.main.url(forResource: "LICENSES", withExtension: "md") {
            NSWorkspace.shared.open(u)
        }
    }
    @objc func openConfig() { NSWorkspace.shared.open(dataDir.appendingPathComponent("config.json")) }
    /// 처음 한 번 자동 실행·재시작(LaunchAgent)을 설치한다. 사용자가 메뉴에서 끄면 그 뒤로는 건드리지 않는다.
    func registerAgent() {
        // 예전 방식(SMAppService) 등록이 남아 있으면 정리
        if SMAppService.mainApp.status == .enabled { try? SMAppService.mainApp.unregister() }
        let old = SMAppService.agent(plistName: "com.jason.actlog.agent.plist")
        if old.status != .notRegistered && old.status != .notFound { try? old.unregister() }
        agent.removeOld()

        guard !UserDefaults.standard.bool(forKey: "agentOptOut") else { return }
        if !agent.isInstalled || !agent.isLoaded {
            let ok = agent.install()
            Log.write("자동 실행·재시작 설치: \(ok ? "성공" : "실패")")
        }
    }

    @objc func toggleLogin() {
        if agent.isInstalled {
            UserDefaults.standard.set(true, forKey: "agentOptOut")
            agent.uninstall()   // launchd가 이 프로세스를 끝낸다 → 직접 다시 연다
            relaunchDirect()
        } else {
            UserDefaults.standard.set(false, forKey: "agentOptOut")
            _ = agent.install()   // launchd 쪽이 떠서 이 프로세스를 이어받는다
        }
    }

    /// 권한을 켠 뒤 반영이 안 될 때 (macOS가 실행 중인 앱엔 권한 변경을 늦게 알려 줌)
    @objc func relaunch() {
        text.commit(reason: "quit")
        store.write(Event("lifecycle", payload: ["event": "relaunch"]), force: true)
        if agent.isLoaded && ProcessInfo.processInfo.environment["ACTLOG_LAUNCHD"] == "1" {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { exit(75) }   // launchd가 다시 띄운다
        } else {
            relaunchDirect()
        }
    }

    func relaunchDirect() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", "sleep 1; /usr/bin/open \"$0\"", Bundle.main.bundlePath]
        try? p.run()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { NSApp.terminate(nil) }
    }

    @objc func quit() {
        text.commit(reason: "quit")
        store.write(Event("lifecycle", payload: ["event": "quit"]), force: true)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { NSApp.terminate(nil) }
    }

    func applicationWillTerminate(_ notification: Notification) {
        text?.commit(reason: "quit")
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
