import AppKit

/// 에이전트 우체통(agent-bridge 저장소)에서 주인에게 온 알림을 읽어 고양이 inbox 에 넣는다. 판단은 BridgeInboxRules.
/// - 켜기: `defaults write io.github.jasonwpgml.meowgent bridgeRepo <owner/name>`. 값이 없으면 아무것도 안 읽는다.
///   주인으로 볼 `to` 이름을 더하려면 `bridgeOwners` 에 쉼표로 (기본 owner·me·주인).
/// - 읽기: 이 맥에 로그인된 `gh api` 로 `tasks/inbox` 목록을 5분마다 보고, 새로 생기거나 바뀐 파일만 받아 온다.
///   토큰은 직접 읽지 않는다 (gh 가 키체인에서 쓴다). 우체통에는 아무것도 쓰지 않는다.
/// - 기록: `<데이터 폴더>/bridge-inbox.json` (파일 이름 → sha·처음 본 시각·고양이에 넣었는지).
/// - 우체통에서 닫히거나(status: done·cancelled) 사라진 메시지는 아직 고양이 inbox 에 있으면 내린다. 확인해서 done/ 으로 간 건 그대로 둔다.
final class BridgeInbox {
    private let inbox: URL
    private let stateURL: URL
    private let queue = DispatchQueue(label: "meowgent.bridge", qos: .utility)
    private var states: [String: BridgeInboxRules.State]?
    private var failures = 0
    /// 메뉴가 읽는 상태. 읽기(gh)가 오래 걸려도 메뉴가 기다리지 않게 큐 대신 잠금으로
    private let lock = NSLock()
    private var lastError: String?
    private var lastOK: Double?
    private var openCount = 0
    private func status(_ f: () -> Void) { lock.lock(); f(); lock.unlock() }
    private var wasOn: Bool?
    private var scheduled: DispatchWorkItem?

    init(dataDir: URL) {
        inbox = dataDir.appendingPathComponent("inbox", isDirectory: true)
        stateURL = dataDir.appendingPathComponent("bridge-inbox.json")
    }

    var repo: String? { BridgeInboxRules.repo(UserDefaults.standard.string(forKey: "bridgeRepo")) }

    static let ghPaths = ["/opt/homebrew/bin/gh", "/usr/local/bin/gh", "/usr/bin/gh"]
    static var gh: String? { ghPaths.first { FileManager.default.isExecutableFile(atPath: $0) } }

    func start() { schedule(after: 15) }

    private func schedule(after s: Double) {
        queue.async { [weak self] in
            guard let self else { return }
            self.scheduled?.cancel()
            let w = DispatchWorkItem { [weak self] in self?.scan() }
            self.scheduled = w
            self.queue.asyncAfter(deadline: .now() + s, execute: w)
        }
    }

    // MARK: gh

    /// `gh api <args>` → 표준 출력. 실패하면 (nil, 이유). 30초 넘으면 끊는다
    private func gh(_ args: [String]) -> (Data?, String?) {
        guard let path = Self.gh else { return (nil, "gh 가 없다 (brew install gh)") }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = ["api"] + args
        var env = ProcessInfo.processInfo.environment
        env["GH_PROMPT_DISABLED"] = "1"
        env["GH_NO_UPDATE_NOTIFIER"] = "1"
        env["NO_COLOR"] = "1"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
        p.environment = env
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err
        p.standardInput = FileHandle.nullDevice
        do { try p.run() } catch { return (nil, "gh 실행 실패: \(error.localizedDescription)") }
        let kill = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 30, execute: kill)
        var errData = Data()
        let errDone = DispatchSemaphore(value: 0)
        DispatchQueue.global().async { errData = err.fileHandleForReading.readDataToEndOfFile(); errDone.signal() }
        let data = out.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        errDone.wait()
        kill.cancel()
        guard p.terminationStatus == 0 else {
            let msg = String(decoding: errData, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            if msg.contains("auth login") || msg.contains("not logged") { return (nil, "gh 로그인 필요 (gh auth login)") }
            return (nil, msg.isEmpty ? "gh 끝남 코드 \(p.terminationStatus)" : String(msg.prefix(200)))
        }
        return (data, nil)
    }

    // MARK: 읽기 (queue 위에서)

    private func loadStates() -> [String: BridgeInboxRules.State] {
        if let states { return states }
        let raw = (try? Data(contentsOf: stateURL)).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        let s = raw.compactMapValues { ($0 as? [String: Any]).flatMap(BridgeInboxRules.State.init) }
        states = s
        return s
    }

    private func save() {
        guard let states, let out = try? JSONSerialization.data(withJSONObject: states.mapValues(\.json), options: [.prettyPrinted, .sortedKeys]) else { return }
        writeAtomic(out, to: stateURL)
    }

    private func writeAtomic(_ data: Data, to url: URL) {
        let tmp = url.deletingLastPathComponent().appendingPathComponent("." + url.lastPathComponent + ".tmp")
        if FileManager.default.createFile(atPath: tmp.path, contents: data, attributes: [.posixPermissions: 0o600]) {
            rename(tmp.path, url.path)
        }
    }

    private func inboxFile(_ name: String) -> URL { inbox.appendingPathComponent(BridgeInboxRules.inboxID(name) + ".json") }
    private func doneFile(_ name: String) -> URL { inbox.appendingPathComponent("done").appendingPathComponent(BridgeInboxRules.inboxID(name) + ".json") }

    /// 고양이 inbox 에 있으면 내린다 (done/ 은 건드리지 않는다)
    private func takeDown(_ name: String, why: String) {
        let f = inboxFile(name)
        guard FileManager.default.fileExists(atPath: f.path) else { return }
        try? FileManager.default.removeItem(at: f)
        Log.write("agent-bridge: \(name) 내림 (\(why))")
    }

    private func scan() {
        let on = repo != nil
        if on != wasOn {
            wasOn = on
            Log.write(on ? "agent-bridge 알림 켜짐: \(repo ?? "")" : "agent-bridge 알림 꺼짐 (bridgeRepo 설정 없음)")
        }
        guard let repo else { schedule(after: 300); return }
        let (data, err) = gh(["repos/\(repo)/contents/tasks/inbox"])
        guard let data, let list = BridgeInboxRules.listing(try? JSONSerialization.jsonObject(with: data)) else {
            failures += 1
            let why = err ?? "목록 형식이 다르다"
            var changed = false
            status { changed = why != lastError; lastError = why }
            if changed { Log.write("agent-bridge 읽기 실패 (\(failures)번째): \(why)") }
            schedule(after: BridgeInboxRules.nextDelay(failures: failures))
            return
        }
        failures = 0
        let now = Date().timeIntervalSince1970
        var states = loadStates()
        let plan = BridgeInboxRules.plan(list, states: states)
        for name in plan.gone where states[name]?.wrote == true { takeDown(name, why: "우체통에서 사라짐") }

        try? FileManager.default.createDirectory(at: inbox, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var fetched = 0, fetchFailed = false
        for name in plan.fetch {
            guard let sha = list[name] else { continue }
            var s = states[name] ?? .init(sha: sha, first: now)
            if !s.wrote, BridgeInboxRules.tooOldByName(name, now: now) {   // 받아 볼 것 없이 넘김
                s.sha = sha
                states[name] = s
                continue
            }
            guard fetched < BridgeInboxRules.perScan else { break }
            fetched += 1
            let path = "tasks/inbox/" + (name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? name)
            let (raw, ferr) = gh(["-H", "Accept: application/vnd.github.raw", "repos/\(repo)/contents/\(path)"])
            guard let raw else { fetchFailed = true; Log.write("agent-bridge: \(name) 받기 실패: \(ferr ?? "?")"); continue }
            s.sha = sha
            defer { states[name] = s }
            guard let m = BridgeInboxRules.parse(String(decoding: raw, as: UTF8.self)) else { continue }
            let item = BridgeInboxRules.item(m, name: name, repo: repo, now: now)
            guard let out = try? JSONSerialization.data(withJSONObject: item, options: [.prettyPrinted, .sortedKeys]) else { continue }
            if s.wrote {
                // 이미 넣은 메시지가 바뀜: 닫혔으면 내리고, 아직 고양이에 떠 있으면 새 내용으로
                if !BridgeInboxRules.isOpen(m) { takeDown(name, why: "우체통에서 닫힘") }
                else if FileManager.default.fileExists(atPath: inboxFile(name).path) { writeAtomic(out, to: inboxFile(name)) }
            } else if BridgeInboxRules.wants(m, name: name, now: now, owners: BridgeInboxRules.ownerNames(UserDefaults.standard.string(forKey: "bridgeOwners"))), !FileManager.default.fileExists(atPath: doneFile(name).path) {
                writeAtomic(out, to: inboxFile(name))
                s.wrote = true
                Log.write("agent-bridge: \(name) → 고양이 inbox (\(m.get("from") ?? "?") → \(m.get("to") ?? "?"))")
            }
        }
        states = BridgeInboxRules.prune(states, list: list, now: now)
        self.states = states
        let n = states.filter { $0.value.wrote && FileManager.default.fileExists(atPath: inboxFile($0.key).path) }.count
        status { openCount = n; lastOK = now; lastError = nil }
        save()
        // 아직 못 받은 게 남았으면 금방 다시 (받다가 실패한 게 있으면 보통 간격으로)
        let left = BridgeInboxRules.plan(list, states: states).fetch.count
        schedule(after: left > 0 && !fetchFailed ? 20 : BridgeInboxRules.nextDelay(failures: 0))
    }

    // MARK: 메뉴

    /// 메뉴 한 줄: 켜졌을 때만. 고양이에 떠 있는 수 · 마지막으로 읽은 시각, 또는 실패 이유
    func addMenuItems(to menu: NSMenu) {
        guard repo != nil else { return }
        var n = 0, ok: Double?, err: String?
        status { n = openCount; ok = lastOK; err = lastError }
        var t = "agent-bridge 알림"
        if let err { t += " 읽기 실패: \(err)" }
        else if let ok {
            let f = DateFormatter()
            f.dateFormat = "HH:mm"
            t += " · 떠 있는 것 \(n)개 · \(f.string(from: Date(timeIntervalSince1970: ok))) 확인"
        } else { t += " · 아직 안 읽음" }
        let i = NSMenuItem(title: t, action: nil, keyEquivalent: "")
        i.isEnabled = false
        menu.addItem(i)
    }
}
