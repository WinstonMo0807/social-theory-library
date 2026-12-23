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
  private var loadingViews = Set<String>()
  private var hostBusy = false
  @Published var monitor: AssistantSnapshot?
  @Published var monitorError = ""
  @Published var days = 1
  @Published var accountPage = 1
  @Published var threshold = UserDefaults.standard.integer(forKey: "operationsThreshold").clampedWarning
  @Published var alertChanges: [String] = []
  @Published var monitorBusy = false
  private var attempts = 0
  private var nextPoll = Date.distantPast
  private var lastWarnings: [String: String]?
  var viewKey: String {
    [
      tab.rawValue, String(days), String(accountPage), String(threshold), scope, status, kind, query, String(page), eventStatus, String(eventPage),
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
    if [.overview, .services].contains(next) { Task { await refresh() } }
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
    monitor = nil
    monitorError = ""
    accountPage = 1
    alertChanges = []
    lastWarnings = nil
    nextPoll = .distantPast
    attempts = 0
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
    await refreshHostRange()
    guard account != nil, id == generation else { return }
    guard notify || [.overview, .services, .events].contains(tab) || summary == nil else { return }
    do {
      let next = try await client.call(Summary.self, ["op": "summary"])
      guard generation == id else { return }
      summary = next
      if tab == .overview || tab == .services { businessError = "" }
      try await libraryNotices(next.events, checked: next.checked, session: id)
    } catch { if generation == id { fail(error) } }
  }
  func refreshHostRange() async {
    guard !hostBusy else { return }
    hostBusy = true
    let range = hours
    defer {
      hostBusy = false
      if range != hours { Task { await refreshHostRange() } }
    }
    do {
      let h = try await client.host(hours: range)
      if range == hours {
        host = h
        hostNotices(h.events)
        hostError = ""
      }
    } catch { hostError = "未能更新主机读数，请刷新重试。" }
  }
  private func loadMonitor(poll: Bool) async {
    guard !monitorBusy, !poll || Date() >= nextPoll else { return }
    let key = viewKey, id = generation
    monitorBusy = true
    defer {
      monitorBusy = false
      if key != viewKey && account != nil && [.activity, .intelligent, .events, .overview].contains(tab) { Task { await loadMonitor(poll: false) } }
    }
    do {
      let query: [String: Any] = ["kind":"snapshot", "version":1, "days":days, "page":accountPage, "threshold":threshold]
      let value = try await client.call(AssistantSnapshot.self, ["op":"intelligent", "query":query])
      guard id == generation, key == viewKey, !Task.isCancelled else { return }
      guard value.version == 1 else { throw LocalError(code: 503, text: "当前接口版本不受支持。") }
      monitor = value
      monitorError = ""
      updateAlerts(value.warnings)
      attempts = value.quota == nil ? min(attempts + 1, 4) : 0
    } catch {
      guard id == generation, key == viewKey, !Task.isCancelled else { return }
      if let e = error as? LocalError, [401,403].contains(e.code) { fail(error); return }
      monitorError = (error as? LocalError)?.text ?? "读取失败，请检查本机站点。"
      attempts = min(attempts + 1, 4)
      updateAlerts((lastWarnings ?? [:]).merging(["connection":"无法更新助手读数"]) { _, n in n })
    }
    nextPoll = Date().addingTimeInterval(28 * Double(1 << attempts))
  }

  func backgroundMonitor() async {
    if notify && account != nil { await loadMonitor(poll: true) }
  }

  private func updateAlerts(_ current: [String: String]) {
    let old = lastWarnings ?? [:]
    for key in Set(current.keys).union(old.keys).sorted() where old[key] != current[key] {
      let message = current[key] ?? old[key] ?? ""
      let state = current[key] == nil ? "resolved" : "open"
      if key != "connection" && current["ledger"] != nil && current[key] == nil { continue }
      emit("assistant/" + key, state, "Intelligent · " + message, primed: lastWarnings != nil)
      if lastWarnings != nil {
        alertChanges.insert(dateText(Date().timeIntervalSince1970) + "  " + label(state) + " · " + message, at: 0)
      }
    }
    alertChanges = Array(alertChanges.prefix(20))
    if current["ledger"] != nil {
      lastWarnings = old.filter { $0.key != "connection" }.merging(current) { _, new in new }
    } else { lastWarnings = current }
  }

  func loadView(poll: Bool = false) async {
    let key = viewKey
    let id = generation
    guard account != nil, loadingViews.insert(key).inserted else { return }
    defer { loadingViews.remove(key) }
    let needsMonitor = [.activity, .intelligent, .events, .overview].contains(tab) || (notify && poll)
    if needsMonitor { await loadMonitor(poll: poll) }
    guard id == generation, key == viewKey else { return }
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
