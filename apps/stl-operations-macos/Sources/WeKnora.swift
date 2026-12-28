import SwiftUI
import WebKit

private struct WikiAudit: Decodable {
  let at: TimeInterval
  let versions, links, baseline, first, both, second, restored, shared, direct, context: Int
  let exerciseVersion, exerciseLinks, scopeLinks, blankScope, sharedGroups, voiceWarnings: Int
  let matched, live, publication, shelfMoved: Bool
  let kb, slug, caption: String

  @MainActor static func load(_ store: Store) async throws -> WikiAudit {
    let record = try await store.client.call(Self.self, ["op":"wikiHistory"])
    guard !record.live, !record.publication, record.baseline == record.restored,
          record.both + record.direct + record.context == record.baseline,
          record.exerciseVersion + 1 == record.versions, record.links > record.exerciseLinks,
          record.blankScope <= record.baseline,
          (record.matched ? !record.kb.isEmpty && !record.slug.isEmpty : record.kb.isEmpty && record.slug.isEmpty) else {
      throw URLError(.cannotParseResponse)
    }
    return record
  }
}

private struct WikiAuditSheet: View {
  @EnvironmentObject var store: Store
  @Environment(\.dismiss) var dismiss
  @NativeState private var audit: WikiAudit?
  @NativeState private var issue = ""
  @NativeState private var refresh = UUID()

  var body: some View {
    VStack(alignment:.leading,spacing:14) {
      HStack {
        Text("Wiki 核验记录").font(.title2)
        Spacer()
        Button("重查") { refresh = UUID() }
        Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
      }
      if let a = audit {
        Text(a.caption).font(.headline).textSelection(.enabled)
        Text("隔离草稿 · 上次核验于 " + Date(timeIntervalSince1970:a.at).formatted(date:.numeric,time:.standard))
        Text("已核 \(a.versions) 个版本、\(a.links) 条原页链接。此处只查本机记录，未查询当前服务器。")
        Divider()
        Text("第 \(a.versions) 版 · 补充核引").font(.headline)
        Text("沿用 \(a.restored) 份机稿。范围原话定位 \(a.scopeLinks) 处，\(a.blankScope) 份未写范围。共引原文 \(a.sharedGroups) 组，发言归属提示 \(a.voiceWarnings) 份。")
        Divider()
        Text("截至第 \(a.exerciseVersion) 版 · 两处原文暂缓演练 · \(a.exerciseLinks) 条原页链接").font(.headline)
        Grid(alignment:.leading, horizontalSpacing:18, verticalSpacing:6) {
          GridRow { Text("演练前"); Text("\(a.baseline) 份") }
          GridRow { Text("暂缓甲处"); Text("\(a.first) 份") }
          GridRow { Text("两处同时暂缓"); Text("\(a.both) 份") }
          GridRow { Text("只解除甲处"); Text("\(a.second) 份") }
          GridRow { Text("两处均已解除"); Text("\(a.restored) 份") }
        }.monospacedDigit()
        Text("直接引用涉及 \(a.direct) 份，另有 \(a.context) 份只在输入中见过这些原句。其中 \(a.shared) 份受两处共同影响。")
        if a.matched {
          if a.shelfMoved {
            Text("全馆编纂已有更新，原选稿及其依据复核相符。此次核验不含后续新增的稿件。")
          }
          Text("可在完整服务的「考证草稿」中打开「原著核读」，核对服务器当前版本。")
        } else {
          Text("当前材料未能复现这份草稿。这里只显示历史核验结果，直达入口已暂停。").foregroundStyle(.orange)
        }
        Text("原书未变动。机器稿未经学术审核。").foregroundStyle(.secondary)
      } else if !issue.isEmpty {
        Text(issue).foregroundStyle(.red)
      } else {
        ProgressView("正在复核权限、版次和本机历史记录")
      }
    }.padding(22).frame(width:540,alignment:.leading)
      .task(id: refresh) {
        let session = store.sessionID
        audit = nil
        issue = ""
        do {
          let value = try await WikiAudit.load(store)
          guard !Task.isCancelled, session == store.sessionID else { return }
          audit = value
        } catch {
          guard !Task.isCancelled, session == store.sessionID else { return }
          issue = (error as? LocalError)?.text ?? "当前无法核实本机记录。"
        }
      }
  }
}

private struct StandardState: Decodable {
  struct Service: Decodable {
    let name, state: String
    let rss: Int64?
    let cpu: Double?
    var stateLabel: String {
      ["ready": "可连接", "stopped": "已停止", "starting": "启动中",
       "stopping": "停止中", "failed": "未就绪"][state] ?? "状态未知"
    }
    var label: String {
      ["pg": "数据库", "redis": "队列", "vector": "Qdrant", "api": "API",
       "web": "管理页", "reader": "文档解析", "model": "模型接口"][name] ?? name
    }
  }
  struct Compilation: Decodable {
    struct Runtime: Decodable {
      let servers, workers: [Int64]
      var report: String {
        func sizes(_ amounts: [Int64]) -> String {
          if amounts.isEmpty { return "未观察到" }
          return amounts.map { String(format: "%.0f MiB", Double($0)/1048576) }.joined(separator: "、")
        }
        return "本机 Ollama 进程 RSS \(sizes(servers))，推理子进程 \(sizes(workers))。本机其他任务也可共用。"
      }
    }
    struct Usage: Decodable {
      let records, tokens, incomplete, unknown: Int
    }
    let conditions: ReadingConditions?
    let runtime: Runtime?
    let usage: Usage?
    struct Receipt: Decodable {
      let at: TimeInterval
      let state: String
      let counts: [String:Int]
    }
    let request: String
    let busy: Bool?
    let reports: [String:Receipt]
  }
  let compilation: Compilation?
  let compilationError: Bool?
  let services: [Service]
  let links: [String:String]
  let supervisedHistory: Bool?
  var consoleAvailable: Bool {
    supervisedHistory != true && ["api","web"].allSatisfy { name in services.contains { $0.name == name && $0.state == "ready" } }
  }
  let ready: Bool
  let calls, failed, tokens, unknown: Int
  let at: TimeInterval
}

struct WeKnoraPanel: View {
  @EnvironmentObject var store: Store
  @NativeState private var report: StandardState?
  @NativeState private var previousConditions: ReadingConditions?
  @NativeState private var section = "desk"
  @NativeState private var pending = false
  @NativeState private var error = ""
  @NativeState private var confirmStop = false
  @NativeState private var showHistory = false
  @NativeState private var reloadID = UUID()

  private func compilationCounts(_ values: [String:Int], phase: String) -> String {
    if ["reading-sample", "scholar-four-sample", "scholar-five-preparation-sample", "scholar-five-sample"].contains(phase) {
      guard let low = values["low_room_mib"], let before = values["start_swap_mib_hundredths"],
            let after = values["end_swap_mib_hundredths"], let written = values["out_bytes"] else {
        return "采样不完整"
      }
      let change = written > 0 && written < 10486 ? "不足 0.01" : String(format: "%.2f", Double(written)/1048576)
      return String(format: "最低估算余量 %.2f GiB，交换存量 %.2f → %.2f MiB，新增换出 %@ MiB",
                    Double(low)/1024, Double(before)/100, Double(after)/100, change)
    }
    if phase == "scan-guard" {
      guard let minimum = values["threshold_mib"] else { return "暂停时未取得余量记录" }
      let room = values["room_mib"].map { "\($0) MiB" } ?? "未知"
      return "暂停时逐页估算余量 \(room)，启动至少需要 \(minimum) MiB"
    }
    if phase == "reading-guard" {
      var details = [String]()
      if let room = values["room_mib"] {
        details.append(String(format: "估算余量 %.2f GiB", Double(room)/1024))
      }
      if let recent = values["recent_out_bytes"], let total = values["total_out_bytes"] {
        details.append(String(format: "近期换出 %.2f MiB，本次累计 %.2f MiB",
                              Double(recent)/1048576, Double(total)/1048576))
      }
      if let used = values["swap_mib_hundredths"], let limit = values["limit_mib_hundredths"] {
        details.append(String(format: "交换存量 %.2f MiB，当时停止线 %.2f MiB", Double(used)/100, Double(limit)/100))
      }
      return details.isEmpty ? "历史记录，当前状态请刷新后核对" : "暂停时" + details.joined(separator: "，")
    }
    let review: [String:[(String,String)]] = [
      "book-compilation":[("lines","句"),("first","句已初读"),("second","句已二读"),("drafts","份机器稿")],
      "book-knowledge":[("editions","版"),("sheets","张本地工作页"),("excerpts","处引据"),("no_scope","份范围待查"),("revisit","份需补读")],
      "context-reread":[("already_full","段邻句已齐"),("compared","段已对照"),("incomplete","段截断"),("pending","段待处理")],
      "context-retry":[("compared","段已恢复"),("incomplete","段再次截断"),("pending","段待处理")],
      "context-claims":[("reviewed","项机器复读"),("pending","项待处理"),("incomplete","项截断"),("without_claims","段无原稿"),
                        ("no_direct_basis","项未见直接依据"),("changed_voice","项归属分歧"),("scope_not_found","项范围未定位")]
    ]
    if let fields = review[phase] {
      return fields.compactMap { field in values[field.0].map { String($0) + " " + field.1 } }.joined(separator: " · ")
    }
    if phase == "ordered" {
      let keys = [("books","版"), ("windows","个窗口"), ("visited","个已遍历待核"),
                  ("partial","个只读了一部分"), ("unread","个未读"), ("blank","个无可判句"),
                  ("covered","句已初判"), ("pending","组待初判")]
      return keys.compactMap { key, label in values[key].map { String($0) + " " + label } }.joined(separator: " · ")
    }
    if phase == "chapter" || phase == "continuity" {
      let keys = [("windows","窗口"), ("visited","个已遍历"), ("blocked","个待核"),
                  ("unread","个未读"), ("blank","个无可判句"), ("touched","个原句段已遍历"),
                  ("conflicts","句分类分歧"), ("eligible","条符合初筛")]
      return keys.compactMap { key, label in values[key].map { String($0) + " " + label } }.joined(separator: " · ")
    }
    if phase == "coverage" {
      let sections = [
        [("books","版"), ("windows","个原文窗口"), ("visited","个已遍历"), ("partial","个部分遍历"),
         ("unread","个未读"), ("blank","个空白")],
        [("blocked","个仍待核"), ("proposals","条释义"), ("drafts","份论证草稿"),
         ("rejected","份未成稿"), ("eligible","条符合整段检索初筛")]
      ]
      return sections.compactMap { group -> String? in
        let labels = group.compactMap { field in values[field.0].map { String($0) + " " + field.1 } }
        return labels.isEmpty ? nil : labels.joined(separator: " · ")
      }.joined(separator: "\n")
    }
    let fields = [("books","版"), ("questions","题"), ("windows","批"), ("sentences","句段"), ("tokens","词元"), ("leaves","段表"), ("links","处定位"), ("notes","处待核提及"), ("relations","条候选关系"), ("outlines","组提要"),
                  ("processed","批已读"), ("pairs","对送审预览"), ("candidates","处待核原文"), ("flagged","条需复审"), ("edition","号版"), ("pending","待处理"), ("holds","待补读"), ("units","条候选")]
    return fields.compactMap { item in
      values[item.0].map { String($0) + " " + item.1 }
    }.joined(separator: " · ")
  }

  private func recordedPhases(_ d: StandardState.Compilation) -> some View {
    let ordered = d.reports.keys.sorted { lhs, rhs in
      let left = d.reports[lhs]?.at ?? 0
      let right = d.reports[rhs]?.at ?? 0
      return left == right ? lhs < rhs : left > right
    }
    return ScrollView {
      LazyVStack(alignment: .leading, spacing: 6) {
        ForEach(ordered, id: \.self) { phase in
          if let r = d.reports[phase] {
            HStack(alignment: .firstTextBaseline) {
              Text(["review":"送审预览","blind":"匿名核读","compare":"检索对照","schedule":"顺读安排","batch":"馆藏顺读","across":"跨书复核","notebook":"词形反链","packets":"待读原句核对","read":"逐段阅读","leaves":"段落映射","audit":"原文回切",
                    "links":"反向引用","mentions":"词形线索","console":"管理验收",
                    "book-compilation":"全书阅读","book-knowledge":"本地知识页","context-reread":"邻句补读",
                    "context-retry":"截断恢复","context-claims":"原稿逐条核查","reading-guard":"最近接续暂停","scan-guard":"最近逐页核图暂停",
                    "resource-error":"整机采样","reading-sample":"顺读与查找","scholar-four-sample":"第四轮观点检索",
                    "scholar-five-preparation-sample":"第五轮补读资格检查","scholar-five-sample":"第五轮观点检索",
                    "coverage":"三路阅读基线","chapter":"加入单章后去重","continuity":"四书连续核读后去重","ordered":"全馆顺读进度","plan":"阅读计划","synthesis":"论证重构","replay":"候选回放"][phase] ?? phase)
              Text(Date(timeIntervalSince1970: r.at).formatted(date: .numeric, time: .standard))
              Text(["snapshot":"已核对快照","deferred":"等待内存空闲","paused":"已中断",
                    "private_receipt":"隔离记录 · 待核","stale_reading":"与当前上游记录不符",
                    "resource_unavailable":"读取失败","observed_resources":"最近一次整机采样","guard_swap":"达到交换停止线","guard_pressure":"内存压力","guard_operator":"操作员暂停",
                    "guard_headroom":"内存余量不足","guard_continuity":"书库同步待核对",
                    "guard_recent_writes":"短时换出过快","guard_cumulative_writes":"本次累计换出达到上限",
                    "guard_net_growth":"交换用量增长达到上限","guard_in_use":"模型或隔离服务使用中",
                    "guard_scheduler_paused":"本机调度已暂停","guard_scheduler_unavailable":"调度状态未取得",
                    "guard_site_health_pending":"站点健康检查待确认","guard_foreground_health_pending":"前台服务待确认",
                    "guard_model_keepalive_only":"模型连接正常但长时间没有输出",
                    "guard_unavailable":"无法读取状态","guard_idle_or_budget":"运行条件未满足",
                    "failed":"未通过","finished_batch":"本批已处理"][r.state] ?? "未知")
              Text(compilationCounts(r.counts, phase: phase))
                .fixedSize(horizontal: false, vertical: true)
            }
          }
        }
      }
    }.frame(maxHeight: 190)
  }

  private func refresh(_ action: String) async {
    guard store.account != nil, !pending else { return }
    let session = store.sessionID
    pending = true
    defer { pending = false }
    do {
      let result = try await store.client.call(StandardState.self,
        ["op": "weknora", "action": action])
      guard session == store.sessionID else { return }
      previousConditions = report?.compilation?.conditions
      report = result
      error = ""
    } catch let failure {
      guard session == store.sessionID else { return }
      report = nil
      error = (failure as? LocalError)?.text ?? "无法读取技术服务，请检查登录和本机运行目录。"
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      if store.account == nil {
        ContentUnavailableView("请先在书库运行台登录", systemImage: "lock",
          description: Text("需要检索运行管理权限。进入后请使用独立的 WeKnora 账号。"))
      } else {
        HStack {
          Text("WeKnora Standard").font(.headline)
          if let state = report {
            Text(Date(timeIntervalSince1970: state.at), style: .time).foregroundStyle(.secondary)
          }
          if pending { ProgressView().controlSize(.small) }
          Spacer()
          Button("Wiki 核验记录") { showHistory = true }
            .sheet(isPresented:$showHistory) {
              WikiAuditSheet().environmentObject(store).id(store.sessionID)
            }
          Button("启动") { Task { await refresh("start") } }.disabled(report?.ready == true)
          Button("停止…") { confirmStop = true }.disabled(report == nil)
          Button("刷新") { Task { await refresh("status") } }
          Button("重新载入管理页") { reloadID = UUID() }.disabled(report?.consoleAvailable != true)
        }.disabled(pending)
        if !error.isEmpty { Text(error).foregroundStyle(.red).textSelection(.enabled) }
        if let state = report {
          HStack(spacing: 18) {
            ForEach(state.services, id: \.name) { service in
              VStack(alignment: .leading) {
                Text(service.label)
                Text(service.stateLabel)
                  .foregroundStyle(service.state == "failed" ? Color.red : Color.secondary)
                if let rss = service.rss, let cpu = service.cpu {
                  Text(String(format: "%.0f MiB · %.1f%%", Double(rss)/1048576, cpu))
                    .font(.caption.monospacedDigit())
                }
              }
            }
          }
          Text("本机模型接口近期 \(state.calls) 次，失败 \(state.failed) 次。已记录 \(state.tokens) 个词元，另有 \(state.unknown) 次未返回用量。")
            .font(.caption).foregroundStyle(.secondary)
          if state.compilationError == true {
            Text("无法核对编纂记录，任务状态未知。").foregroundStyle(.orange)
          } else if let d = state.compilation {
            DisclosureGroup("近期编纂记录 · 隔离试验") {
              VStack(alignment: .leading, spacing: 5) {
                Text(d.busy == true ? "隔离任务正在占用编纂库" : "当前没有写入任务")
                Text(d.conditions?.report(since: previousConditions) ?? "本次未取得内存和同步读数。")
                  .fixedSize(horizontal: false, vertical: true)
                Text(d.runtime?.report ?? "暂时无法读取本机推理进程内存。")
                if let u = d.usage {
                  Text("本地编纂与控制试验最近 \(u.records) 条推理记录，共记录 \(u.tokens) 个词元。未生成完整回复 \(u.incomplete) 次，用量未知 \(u.unknown) 次。")
                }
                if !d.reports.isEmpty { recordedPhases(d) }
                HStack {
                  Text(["hold":"已请求暂停","cancel":"已请求取消本轮","manual":"本地暂停标记生效",
                        "release":"未手动暂停"][d.request] ?? "未知")
                  Button("暂停编纂") { Task { await refresh("d2_hold") } }
                  Button("允许续读") { Task { await refresh("d2_release") } }
                  Button("取消本轮") { Task { await refresh("d2_cancel") } }
                  Text("保留已完成批次。允许续读只解除手动暂停。启动前仍要预检。")
                }.disabled(pending || d.request == "manual")
              }.font(.caption.monospacedDigit()).frame(maxWidth: .infinity, alignment: .leading)
            }
          }
          Divider()
          Picker("管理内容", selection: $section) {
            Text("馆藏与学术编纂").tag("desk")
            Text("匿名核读").tag("blind")
            Text("归属核读").tag("voice")
            if state.consoleAvailable {
              Text("全部知识库").tag("")
              if state.links["kb"] != nil { Text("原文文档").tag("kb") }
              if state.links["edition"] != nil { Text("整版核页").tag("edition") }
              if state.links["wiki"] != nil { Text("考证草稿").tag("wiki") }
              Text("模型配置").tag("models")
            }
          }.pickerStyle(.segmented).frame(maxWidth: 840)
          if section == "desk" {
            ResearchDesk().environmentObject(store).id(store.sessionID)
          } else if section == "blind" {
            BlindReview().environmentObject(store).id(store.sessionID)
          } else if section == "voice" {
            VoiceReview().environmentObject(store).id(store.sessionID)
          } else if section == "edition" && state.links["edition"] == nil {
            Text("当前账号或本机没有可核对的整版导入记录。")
          } else if state.consoleAvailable {
            if section == "edition" {
              EditionWorkspace().environmentObject(store).id(reloadID).id(store.sessionID)
            } else if section == "wiki", let kb = state.links["wiki"] {
              DraftWorkspace(kb: kb).environmentObject(store).id(kb).id(reloadID).id(store.sessionID)
            } else {
              LocalConsole(section: section, knowledgeID: state.links[section]).id(reloadID).id(store.sessionID)
            }

          } else {
            ContentUnavailableView("管理服务尚未就绪", systemImage: "server.rack",
              description: Text("请核对上方服务状态。启动或停止仅影响独立试验，现有书库继续使用原检索。"))
          }
        } else { Spacer() }
      }
    }.padding()
    .confirmationDialog("停止 WeKnora 和独立数据库？正在处理的任务可能中断。",
      isPresented: $confirmStop) {
      Button("停止试验服务", role: .destructive) { Task { await refresh("stop") } }
    }
    .task(id: store.sessionID) {
      report = nil
      previousConditions = nil
      while !Task.isCancelled {
        await refresh("status")
        let changing = report?.services.contains { ["starting", "stopping"].contains($0.state) } == true
        do { try await Task.sleep(nanoseconds: changing ? 3_000_000_000 : 30_000_000_000) }
        catch { return }
      }
    }
  }
}

private struct DraftWorkspace: View {
  let kb: String
  @EnvironmentObject var store: Store
  @NativeState private var slug: String?
  @NativeState private var jump = UUID()
  @NativeState private var pending = false
  @NativeState private var issue = ""

  private func openVerified(_ operation: String, failure: String) {
    pending = true
    let session = store.sessionID
    Task {
      defer { pending = false }
      do {
        let target = try await store.client.call([String:String].self, ["op":operation])
        guard session == store.sessionID else { return }
        guard target["kb"] == kb, let page = target["slug"],
              nativeConsoleRoute("wiki", knowledgeID: kb, wikiSlug: page) != nil else {
          throw URLError(.badURL)
        }
        slug = page
        jump = UUID()
        issue = target["summary"] ?? ""
      } catch {
        guard session == store.sessionID else { return }
        slug = nil
        jump = UUID()
        issue = failure
      }
    }
  }

  var body: some View {
    VStack(alignment: .leading) {
      HStack {
        Button("全部草稿") { slug = nil; jump = UUID(); issue = "" }
        Button("原著核读") {
          pending = true
          let session = store.sessionID
          Task {
            defer { pending = false }
            do {
              let audit = try await WikiAudit.load(store)
              guard session == store.sessionID else { return }
              guard audit.matched, audit.kb == kb,
                    nativeConsoleRoute("wiki", knowledgeID: kb, wikiSlug: audit.slug) != nil else {
                issue = "本地核验记录已变化，请重查。"
                slug = nil
                return
              }
              slug = audit.slug
              jump = UUID()
              issue = ""
            } catch {
              guard session == store.sessionID else { return }
              slug = nil
              issue = "无法核对当前权限、版本或草稿记录。"
            }
          }
        }
        Button("续读核查") {
          openVerified("wikiIncrement", failure: "续读尚未核验，或原文、记录及访问范围已变化。")
        }
        Button("跨书核读 · 两处出处") {
          openVerified("wikiComparison", failure: "无法核对这份草稿的两处来源或当前权限。")
        }
        if pending { ProgressView().controlSize(.small) }
        Text(issue.isEmpty ? "隔离演练的机器草稿，未经学术审核。" : issue).foregroundStyle(.secondary)
      }.disabled(pending)
      LocalConsole(section: "wiki", knowledgeID: kb, jump: jump, wikiSlug: slug)
    }
  }
}

struct LocalConsole: NSViewRepresentable {
  let section: String
  let knowledgeID: String?
  var documentID: String? = nil
  var jump: UUID? = nil
  var wikiSlug: String? = nil
  final class Navigation: NSObject, WKNavigationDelegate {
    var lastRoute: URL?
    var lastJump: UUID?
    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
      if action.navigationType == .linkActivated, action.sourceFrame.isMainFrame,
         let url = action.request.url, isLibraryCitation(url) {
        decisionHandler(.cancel)
        NSWorkspace.shared.open(url)
        return
      }
      guard let url = action.request.url, url.scheme == "http", url.host == "127.0.0.1",
            url.port == 59446, url.user == nil, url.password == nil, action.targetFrame != nil
      else { decisionHandler(.cancel); return }
      decisionHandler(.allow)
    }
  }
  func makeCoordinator() -> Navigation { Navigation() }
  func makeNSView(context: Context) -> WKWebView {
    let config = WKWebViewConfiguration()
    config.websiteDataStore = .nonPersistent()
    let view = WKWebView(frame: .zero, configuration: config)
    view.navigationDelegate = context.coordinator
    load(view, context.coordinator)
    return view
  }
  private func load(_ view: WKWebView, _ navigation: Navigation) {
    guard let url = nativeConsoleRoute(section, knowledgeID: knowledgeID, documentID: documentID, wikiSlug: wikiSlug),
          navigation.lastRoute != url || navigation.lastJump != jump else { return }
    navigation.lastRoute = url
    navigation.lastJump = jump
    view.load(URLRequest(url: url))
  }
  func updateNSView(_ view: WKWebView, context: Context) { load(view, context.coordinator) }
  static func dismantleNSView(_ view: WKWebView, coordinator: Navigation) {
    view.stopLoading()
    view.navigationDelegate = nil
  }
}
