import SwiftUI
import UserNotifications

@MainActor final class Store: ObservableObject {
  let client = LocalClient()
  @Published var tab: SectionID = .knowledge
  @Published var host: Host?
  @Published var summary: Summary?
  @Published var account: String?
  @Published var hours = 1
  @Published var hostError = ""
  @Published var businessError = ""
  @Published var feedback = ""
  @Published var signingIn = false
  @Published var loginSheet = false
  @Published var busy = false
  @Published var runs: RunPage?
  @Published var events: EventPage?
  @Published var detail: Detail?
  @Published var scope = "current"
  @Published var status = ""
  @Published var kind = ""
  @Published var search = ""
  @Published var query = ""
  @Published var page = 1
  @Published var eventStatus = ""
  @Published var eventPage = 1
  @Published var deskEntry: DeskLink?
  @Published var selectedRun: Run?
  @Published var selectedService = ""
  @Published var revision = 0
  @Published var notify = UserDefaults.standard.bool(forKey: "nativeNotifications")
  private var generation = UUID()
  var sessionID: UUID { generation }
  private var notices: [String: String] = [:]
  private var primedHost = false
  private var noticeSince: Date?
  private var refreshing = false
  var viewKey: String {
    [
      tab.rawValue, scope, status, kind, query, String(page), eventStatus, String(eventPage),
      selectedRun?.ref ?? "", account ?? "", String(revision),
    ].joined(separator: "|")
  }

  func go(_ next: SectionID) {
    deskEntry = nil
    selectedRun = nil
    selectedService = ""
    feedback = ""
    businessError = ""
    tab = next
  }
  func showBusiness(_ route: String, _ key: String = "") {
    go(.knowledge)
    deskEntry = DeskLink(route, key)
  }
  func showOptions(_ id: String) {
    go(.index)
    deskEntry = DeskLink("processingOptions", id)
  }
  func showCompilation(_ id: String) {
    go(.compilation)
    deskEntry = DeskLink("run", id)
  }
  func show(_ run: Run) {
    go(.runs)
    detail = nil
    selectedRun = run
  }
  func setScope(_ value: String) {
    scope = value
    status = ""
    page = 1
  }
  func requestRefresh() {
    revision += 1
    Task { await refresh() }
  }
  func signIn(_ name: String, _ password: String) async {
    guard !signingIn else { return }
    signingIn = true
    defer { signingIn = false }
    do {
      let user = try await client.call(
        Account.self, ["op": "login", "name": name, "password": password])
      generation = UUID()
      account = user.name
      businessError = ""
      loginSheet = false
      await refresh()
    } catch { fail(error) }
  }
  private func reset() {
    generation = UUID()
    account = nil
    deskEntry = nil
    summary = nil
    runs = nil
    events = nil
    detail = nil
    selectedRun = nil
    selectedService = ""
    feedback = ""
    search = ""
    query = ""
    kind = ""
    status = ""
    page = 1
    noticeSince = nil
    requests.removeAll()
    notices = notices.filter { $0.key.hasPrefix("host/") }
  }
  func signOut() async {
    reset()
    businessError = ""
    _ = try? await client.call(Done.self, ["op": "logout"])
  }
  func fail(_ error: Error) {
    if let e = error as? LocalError {
      if e.code == 401 || e.code == 403 { reset() }
      businessError = e.text
    } else {
      businessError = "未能读取书库记录，请刷新重试。"
    }
  }
  func refresh() async {
    guard !refreshing else { return }
    refreshing = true
    defer { refreshing = false }
    let id = generation
    let range = hours
    do {
      let h = try await client.host(hours: range)
      if range == hours {
        host = h
        hostError = ""
        hostNotices(h.events)
      }
    } catch { hostError = "未能更新主机读数，请刷新重试。" }
    guard account != nil, id == generation else { return }
    do {
      let next = try await client.call(Summary.self, ["op": "summary"])
      guard generation == id else { return }
      summary = next
      if tab == .overview || tab == .services { businessError = "" }
      try await libraryNotices(next.events, checked: next.checked, session: id)
    } catch { if generation == id { fail(error) } }
  }
  func refreshHostRange() async {
    let range = hours
    do {
      let h = try await client.host(hours: range)
      if range == hours {
        host = h
        hostError = ""
      }
    } catch { hostError = "未能更新主机读数，请刷新重试。" }
  }
  func loadView() async {
    let key = viewKey
    let id = generation
    guard account != nil else { return }
    do {
      if tab == .runs, let run = selectedRun {
        let next = try await client.call(
          Detail.self, ["op": "detail", "id": run.id, "source": run.source])
        if key == viewKey && id == generation {
          detail = next
          businessError = ""
        }
      } else if tab == .runs {
        let filters = [
          "q": query, "scope": scope, "kind": kind, "status": status, "page": String(page),
        ]
        let next = try await client.call(RunPage.self, ["op": "runs", "filters": filters])
        if key == viewKey && id == generation {
          runs = next
          businessError = ""
        }
      } else if tab == .events {
        let next = try await client.call(
          EventPage.self, ["op": "events", "page": eventPage, "status": eventStatus])
        if key == viewKey && id == generation {
          events = next
          businessError = ""
        }
      }
    } catch { if key == viewKey && id == generation && !Task.isCancelled { fail(error) } }
  }
  func mark(_ event: Incident) async {
    guard !busy else { return }
    busy = true
    defer { busy = false }
    let id = generation
    do {
      _ = try await client.call(
        Done.self, ["op": "read", "id": event.id, "source": event.source, "episode": event.episode])
      if generation == id {
        feedback = "已标为已读。"
        requestRefresh()
      }
    } catch { if generation == id { fail(error) } }
  }
  private var requests: [String: String] = [:]
  func apply(_ action: String, to d: Detail) async {
    guard !busy, selectedRun?.ref == d.run.ref else { return }
    busy = true
    defer { busy = false }
    let token = generation
    let key = [account ?? "", d.run.ref, d.version, action].joined(separator: "/")
    let request = requests[key] ?? UUID().uuidString
    requests[key] = request
    do {
      _ = try await client.call(
        Done.self,
        [
          "op": "command", "source": d.run.source, "id": d.run.id, "action": action,
          "request": request, "version": d.version,
        ])
      if token == generation {
        requests[key] = nil
        feedback = "已提交任务操作。"
        requestRefresh()
      }
    } catch { if token == generation { fail(error) } }
  }
  func notifications() async {
    if notify {
      notify = false
    } else {
      do {
        notify = try await UNUserNotificationCenter.current().requestAuthorization(options: [
          .alert, .sound,
        ])
        if !notify { feedback = "请在系统设置的“通知”中允许书库运行台发送提醒。" }
      } catch { feedback = "未能开启本机通知，请检查系统设置。" }
    }
    UserDefaults.standard.set(notify, forKey: "nativeNotifications")
  }
  private func emit(_ key: String, _ state: String, _ title: String, primed: Bool) {
    defer { notices[key] = state }
    guard notify, primed, notices[key] != state else { return }
    let c = UNMutableNotificationContent()
    c.title = title
    c.body = state.hasPrefix("resolved") ? "已恢复" : "出现严重告警"
    c.sound = .default
    UNUserNotificationCenter.current().add(
      UNNotificationRequest(identifier: key, content: c, trigger: nil))
  }
  private func hostNotices(_ items: [HostEvent]) {
    for e in items {
      emit("host/" + e.id, e.end == nil ? "open" : "resolved", e.label, primed: primedHost)
    }
    primedHost = true
  }
  private func libraryNotices(_ feed: EventPage, checked: String, session: UUID) async throws {
    let cutoff = noticeSince?.addingTimeInterval(-2)
    var items = feed.rows
    if notify, let cutoff, feed.total > items.count, let last = items.last,
      (parseDate(last.at) ?? .distantPast) >= cutoff
    {
      // The summary has six rows. Read full pages until all changes since last poll are covered.
      items = []
      var page = 1
      while true {
        let batch = try await client.call(
          EventPage.self, ["op": "events", "status": "", "page": page])
        guard generation == session else { return }
        items.append(contentsOf: batch.rows)
        guard page < batch.pages, let oldest = batch.rows.last,
          (parseDate(oldest.at) ?? .distantPast) >= cutoff
        else { break }
        page += 1
      }
    }
    for e in items where e.source != "host" && (e.status == "resolved" || e.severity == "critical")
    {
      let recent = cutoff.map { (parseDate(e.at) ?? .distantPast) >= $0 } ?? false
      emit("library/" + e.id, e.status + "/" + e.episode, e.label, primed: recent)
    }
    noticeSince = parseDate(checked)
  }
}
