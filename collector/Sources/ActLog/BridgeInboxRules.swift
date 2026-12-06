import Foundation

/// BridgeInboxRules: 에이전트 우체통(agent-bridge 저장소 `tasks/inbox/*.md`)에서 주인에게 온 알림을 골라 고양이 inbox 항목으로 바꾸는 판단.
/// 무엇을 가져올지 · 항목 모양 · 언제 다시 읽을지. 읽기(gh·파일)는 BridgeInbox.swift. 형식은 docs/INBOX.md "agent-bridge에서 가져오기"
enum BridgeInboxRules {
    /// `to` 가 이 중 하나면 주인에게 온 것 (대소문자 무시). 더 넣을 이름은 `bridgeOwners` 설정 (ownerNames)
    static let owners: Set<String> = ["owner", "me", "주인"]

    /// `bridgeOwners` 설정 값("이름1,이름2") → 기본 이름과 합친 소문자 집합
    static func ownerNames(_ extra: String?) -> Set<String> {
        owners.union((extra ?? "").split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces).lowercased() }.filter { !$0.isEmpty })
    }
    /// 이보다 오래된 메시지는 가져오지 않는다 (처음 켤 때 밀린 브리핑이 쏟아지지 않게)
    static let maxAgeDays: Double = 3
    /// 알림(kind: notification)은 이만큼 지나면 고양이에서 내린다. 브리핑은 다음 날 새것이 온다
    static let notificationDays: Double = 2
    /// 한 번 읽을 때 새로 받아 오는 파일 수 (gh 호출 수를 묶는다)
    static let perScan = 8
    static let maxText = 120, maxDetail = 300, detailLines = 4
    /// 기록은 이만큼 지나고 우체통에서도 사라졌으면 지운다
    static let keepDays: Double = 40

    // MARK: 메시지

    struct Message: Equatable {
        let meta: [String: String]
        let title: String?
        let body: String
        func get(_ k: String) -> String? { meta[k] }
    }

    /// `---` 로 감싼 머리말(한 줄에 `키: 값`) + 본문. 머리말이 없으면 nil
    static func parse(_ text: String) -> Message? {
        let lines = text.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
        guard lines.first?.trimmingCharacters(in: .whitespaces) == "---",
              let end = lines.dropFirst().firstIndex(where: { $0.trimmingCharacters(in: .whitespaces) == "---" }) else { return nil }
        var meta: [String: String] = [:]
        for l in lines[1..<end] {
            guard let c = l.firstIndex(of: ":"), !l.hasPrefix(" "), !l.hasPrefix("#") else { continue }
            let k = l[..<c].trimmingCharacters(in: .whitespaces).lowercased()
            if let v = value(String(l[l.index(after: c)...])) { meta[k] = v }
        }
        let rest = Array(lines[(end + 1)...])
        var title: String?
        var body: [String] = []
        for l in rest {
            let t = l.trimmingCharacters(in: .whitespaces)
            if title == nil, t.hasPrefix("# ") { title = String(t.dropFirst(2)).trimmingCharacters(in: .whitespaces); continue }
            body.append(l)
        }
        return Message(meta: meta, title: title, body: body.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines))
    }

    /// YAML 한 값: 따옴표·줄 끝 주석(` # …`)을 떼고, 빈 값·null·~ 은 없음
    static func value(_ raw: String) -> String? {
        var v = raw.trimmingCharacters(in: .whitespaces)
        if let q = v.first, q == "\"" || q == "'", v.count >= 2, let close = v.dropFirst().firstIndex(of: q) {
            v = String(v[v.index(after: v.startIndex)..<close])
        } else if let r = v.range(of: " #") {
            v = String(v[..<r.lowerBound]).trimmingCharacters(in: .whitespaces)
        }
        return v.isEmpty || ["null", "~"].contains(v.lowercased()) ? nil : v
    }

    static let seoul = TimeZone(identifier: "Asia/Seoul")!

    /// ISO 시각(`2026-12-01T19:15:00+09:00`) 또는 날짜만(`2026-12-05` → 그날 23:59 KST)
    static func time(_ s: String?) -> Double? {
        guard let s else { return nil }
        let f = ISO8601DateFormatter()
        if let d = f.date(from: s) { return d.timeIntervalSince1970 }
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f.date(from: s) { return d.timeIntervalSince1970 }
        let day = DateFormatter()
        day.locale = Locale(identifier: "en_US_POSIX")
        day.timeZone = seoul
        day.dateFormat = "yyyy-MM-dd"
        return day.date(from: s).map { $0.timeIntervalSince1970 + 86340 }
    }

    /// 보낸 시각: created → created_at → 파일 이름 앞 `YYYYMMDD-HHMM` (KST)
    static func created(_ m: Message, name: String) -> Double? {
        time(m.get("created") ?? m.get("created_at")) ?? nameTime(name)
    }

    /// 파일 이름 앞 `YYYYMMDD-HHMM` (KST)
    static func nameTime(_ name: String) -> Double? {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = seoul
        f.dateFormat = "yyyyMMdd-HHmm"
        return f.date(from: String(name.prefix(13))).map(\.timeIntervalSince1970)
    }

    /// 받아 보지 않아도 되는 파일: 이름의 시각이 가져오는 기간보다 하루 넘게 오래됨 (머리말 시각과 조금 달라도 넉넉히)
    static func tooOldByName(_ name: String, now: Double, maxAge: Double = maxAgeDays) -> Bool {
        guard let t = nameTime(name) else { return false }
        return now - t > (maxAge + 1) * 86400
    }

    static func isOpen(_ m: Message) -> Bool { (m.get("status") ?? "open").lowercased() == "open" }

    /// 주인에게 보여 줄 것: 열려 있고, 주인에게 왔거나 알림(kind: notification)이고, 너무 오래되지 않은 것
    static func wants(_ m: Message, name: String, now: Double, maxAge: Double = maxAgeDays, owners: Set<String> = owners) -> Bool {
        guard isOpen(m) else { return false }
        let to = (m.get("to") ?? "").lowercased()
        guard owners.contains(to) || (m.get("kind") ?? "").lowercased() == "notification" else { return false }
        guard let c = created(m, name: name) else { return false }
        return now - c < maxAge * 86400
    }

    /// 고양이 inbox 파일 이름(id). 영숫자·`-`·`_`·`.` 만 남긴다
    static func inboxID(_ name: String) -> String {
        let base = name.hasSuffix(".md") ? String(name.dropLast(3)) : name
        let ok = Set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")
        return "bridge-" + String(base.map { ok.contains($0) ? $0 : "-" }.prefix(100))
    }

    /// 마크다운 한 줄을 보기 좋게: 머리 기호·목록 기호·굵게·코드 표시를 뗀다
    static func plain(_ line: String) -> String {
        var s = line.trimmingCharacters(in: .whitespaces)
        while s.hasPrefix("#") { s.removeFirst() }
        for p in ["- ", "* ", "> "] where s.hasPrefix(p) { s.removeFirst(p.count) }
        return s.replacingOccurrences(of: "**", with: "").replacingOccurrences(of: "`", with: "").trimmingCharacters(in: .whitespaces)
    }

    static func cut(_ s: String, _ n: Int) -> String { s.count > n ? String(s.prefix(n - 1)) + "…" : s }

    /// 고양이 inbox 항목. 모두 확인할 일(!)로 넣는다: 답을 우체통으로 돌려보내지는 않아서다.
    /// priority: high 면 빨강, 나머지는 노랑 (마감 24시간 안이면 고양이가 알아서 빨강으로 올린다)
    static func item(_ m: Message, name: String, repo: String, branch: String = "main", now: Double) -> [String: Any] {
        let lines = m.body.components(separatedBy: "\n").map(plain).filter { !$0.isEmpty }
        let title = m.title.map(plain).flatMap { $0.isEmpty ? nil : $0 } ?? lines.first ?? name
        let rest = m.title == nil ? Array(lines.dropFirst()) : lines
        let from = m.get("from") ?? "agent-bridge"
        var o: [String: Any] = [
            "id": inboxID(name), "kind": "todo", "text": cut(Privacy.redact(title).0, maxText),
            "level": (m.get("priority") ?? "").lowercased() == "high" ? "red" : "yellow",
            "source": cut(from, 64) + " (agent-bridge)", "created": created(m, name: name) ?? now,
            "url": "https://github.com/\(repo)/blob/\(branch)/tasks/inbox/\(name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? name)",
            "bridge": ["repo": repo, "file": "tasks/inbox/" + name, "from": from, "to": m.get("to") ?? "", "kind": m.get("kind") ?? ""],
        ]
        if !rest.isEmpty { o["detail"] = cut(Privacy.redact(rest.prefix(detailLines).joined(separator: "\n")).0, maxDetail) }
        if let due = time(m.get("due")) { o["due"] = due }
        if (m.get("kind") ?? "").lowercased() == "notification", o["due"] == nil, let c = o["created"] as? Double {
            o["expires"] = c + notificationDays * 86400
        }
        return o
    }

    // MARK: 읽은 기록

    /// 우체통 파일 하나의 기록 (파일 이름 → State)
    struct State: Equatable {
        var sha: String
        var first: Double
        var wrote = false      // 고양이 inbox 에 넣은 적이 있다 (확인해서 done/ 으로 갔거나 지웠어도 다시 넣지 않는다)
        init(sha: String, first: Double, wrote: Bool = false) { self.sha = sha; self.first = first; self.wrote = wrote }
        init?(_ o: [String: Any]) {
            guard let sha = o["sha"] as? String, let first = o["first"] as? Double else { return nil }
            self.init(sha: sha, first: first, wrote: o["wrote"] as? Bool ?? false)
        }
        var json: [String: Any] { ["sha": sha, "first": first, "wrote": wrote] }
    }

    /// GitHub contents 목록 → 메시지 파일 이름 → sha (README·폴더 제외)
    static func listing(_ a: Any?) -> [String: String]? {
        guard let a = a as? [[String: Any]] else { return nil }
        var out: [String: String] = [:]
        for e in a {
            guard e["type"] as? String == "file", let n = e["name"] as? String, let sha = e["sha"] as? String,
                  n.hasSuffix(".md"), n.lowercased() != "readme.md", !n.hasPrefix(".") else { continue }
            out[n] = sha
        }
        return out
    }

    /// 이번에 할 일: 새로 받아 볼 파일(처음 보거나 바뀐 것, 최근 것 먼저) · 우체통에서 사라진 파일
    static func plan(_ list: [String: String], states: [String: State]) -> (fetch: [String], gone: [String]) {
        let fetch = list.filter { states[$0.key]?.sha != $0.value }.map(\.key).sorted(by: >)
        let gone = states.keys.filter { list[$0] == nil }.sorted()
        return (fetch, gone)
    }

    /// 기록 정리: 우체통에 없고 처음 본 지 keepDays 지난 것
    static func prune(_ states: [String: State], list: [String: String], now: Double) -> [String: State] {
        states.filter { list[$0.key] != nil || now - $0.value.first < keepDays * 86400 }
    }

    /// 다음 읽기까지: 성공하면 5분, 실패하면 5·10·20·40분, 그 뒤 1시간
    static func nextDelay(failures: Int) -> Double {
        failures <= 0 ? 300 : min(3600, 300 * pow(2, Double(failures - 1)))
    }

    /// `bridgeRepo` 설정 값 → `owner/name` 꼴일 때만
    static func repo(_ s: String?) -> String? {
        guard let s = s?.trimmingCharacters(in: .whitespaces), !s.isEmpty else { return nil }
        let parts = s.split(separator: "/")
        let ok = Set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")
        guard parts.count == 2, parts.allSatisfy({ !$0.isEmpty && $0.allSatisfy(ok.contains) && $0 != ".." }) else { return nil }
        return s
    }
}
