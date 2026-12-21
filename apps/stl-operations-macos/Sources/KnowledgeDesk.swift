import CryptoKit
import SwiftUI

struct DeskLink: Codable, Hashable {
  let route, key: String
  init(_ route: String, _ key: String = "") {
    self.route = route
    self.key = key
  }
}
struct DeskMetric: Decodable { let label, value: String }
struct DeskRow: Decodable {
  let title, note, badge: String
  let link: DeskLink?
}
struct DeskGroup: Decodable {
  let title, empty: String
  let rows: [DeskRow]
}
struct DeskAction: Decodable, Identifiable {
  let name, label, detail, key, version: String
  var operation: String { name.split(separator: ".").last.map(String.init) ?? name }
  var id: String { [name, key, version].joined(separator: "/") }
}
struct SampleProgress: Decodable {
  let run: String
  let checked, total: Int
  let needsRestart: Bool?
}
struct DeskFocus: Decodable {
  let tested, passed, drafts, artifacts, stopped: Int
  let date: String
  let link: DeskLink
}
struct DeskBoard: Decodable {
  let focus: DeskFocus?
  let sample: SampleProgress?
  let title, note, checked, search: String
  let metrics, filters: [DeskMetric]
  let groups: [DeskGroup]
  let page, pages: Int
  let actions: [DeskAction]
}
struct DeskResult: Decodable {
  let message: String
  let link: DeskLink
}
private struct Place: Hashable {
  var link: DeskLink
  var query = "", filter = ""
  var page = 1
}

struct KnowledgeDesk: View {
  let root: String
  let scrollToTop: () -> Void
  @EnvironmentObject var store: Store
  @NativeState private var history: [Place] = []
  @NativeState private var board: DeskBoard?
  @NativeState private var input = ""
  @NativeState private var problem = ""
  @NativeState private var notice = ""
  @NativeState private var loading = false
  @NativeState private var pending: DeskAction?
  @NativeState private var editing: DeskAction?
  @NativeState private var saving = false
  @NativeState private var requests: [String: String] = [:]
  @NativeState private var token = UUID()
  @NativeState private var sampler: Task<Void, Never>?
  @NativeState private var sampleToken = UUID()
  init(root: String, entry: DeskLink? = nil, scrollToTop: @escaping () -> Void) {
    self.scrollToTop = scrollToTop
    self.root = root
    _history = NativeState(
      initialValue: entry.map { [Place(link: DeskLink(root)), Place(link: $0)] } ?? [])
  }
  private var place: Place { history.last ?? Place(link: DeskLink(root)) }
  private var locked: Bool { store.account == nil && place.link.route != "home" }
  var body: some View {
    VStack(alignment: .leading, spacing: 17) {
      if history.count > 1 {
        Button {
          back()
        } label: {
          Label("返回上一级", systemImage: "chevron.left")
        }
        .buttonStyle(.link).disabled(saving)
      }
      if locked {
        Text(store.tab.rawValue).libraryStyle(.title)
        Card(title: "查看书库记录", icon: "lock") {
          NeedLogin(text: "使用书库管理账号登录，即可查看任务、受限馆藏和编纂记录。")
        }
      } else {
        if let b = board {
          HStack(alignment: .firstTextBaseline) {
            Text(b.title).libraryStyle(.title).textSelection(.enabled)
            Spacer()
            Text(dateText(b.checked)).libraryStyle(.meta).foregroundStyle(LibraryColor.muted)
              .accessibilityLabel("书库记录读取时间 " + dateText(b.checked))
          }
          if !b.note.isEmpty { Subtle(b.note) }
          if !b.metrics.isEmpty {
            LibraryMetrics(values: b.metrics)
          }
          if let f = b.focus {
            LibraryOverviewFocus(data: f, open: { open($0, filter: $1) })
          }
          if store.account == nil && place.link.route == "home" {
            Button("登录查看全部馆藏和任务") { store.loginSheet = true }.buttonStyle(.bordered)
          }
          if let sample = b.sample {
            HStack {
              if sample.total > 0 {
                ProgressView(value: Double(sample.checked), total: Double(sample.total)).frame(
                  maxWidth: 200)
              }
              if sampler != nil {
                Button("暂停抽查") { stopSampling() }
              } else {
                Button(
                  sample.run.isEmpty
                    ? "开始抽查"
                    : (sample.checked == sample.total || sample.needsRestart == true)
                      ? "重新抽查" : "继续抽查"
                ) {
                  let id = UUID()
                  sampleToken = id
                  sampler = Task { await sampleBooks(sample, id: id) }
                }
              }
            }
          }
          if !b.search.isEmpty || !b.filters.isEmpty {
            HStack {
              if !b.search.isEmpty {
                Image(systemName: "magnifyingglass").foregroundStyle(LibraryColor.muted)
                TextField(b.search, text: $input).textFieldStyle(.roundedBorder)
                  .onSubmit { search() }.accessibilityLabel(b.search)
                Button("查找") { search() }
              }
              if !b.filters.isEmpty {
                Picker(
                  "筛选",
                  selection: Binding(
                    get: { place.filter.isEmpty ? b.filters[0].value : place.filter },
                    set: { value in
                      var p = place
                      p.filter = value
                      p.page = 1
                      replace(p)
                    })
                ) {
                  ForEach(b.filters.indices, id: \.self) { i in
                    Text(b.filters[i].label).tag(b.filters[i].value)
                  }
                }.fixedSize()
              }
            }.disabled(saving)
          }
          ForEach(b.groups.indices, id: \.self) { index in
            let section = b.groups[index]
            VStack(alignment: .leading, spacing: 0) {
              Text(section.title).libraryStyle(.section).padding(.bottom, 10)
              Hairline()
              if section.rows.isEmpty { Subtle(section.empty).padding(.vertical, 8) }
              ForEach(section.rows.indices, id: \.self) { i in
                if i > 0 { Divider() }
                let row = section.rows[i]
                if let link = row.link {
                  Button {
                    open(link)
                  } label: {
                    deskRow(row)
                  }
                  .buttonStyle(.plain).disabled(saving)
                } else {
                  deskRow(row).textSelection(.enabled)
                }
              }
            }.padding(.vertical, 8).frame(maxWidth: .infinity, alignment: .leading)
          }
          if b.pages > 1 {
            HStack {
              Button("上一页") { move(b.page - 1) }.disabled(b.page <= 1 || saving)
              Text("第 \(b.page) / \(b.pages) 页").libraryStyle(.meta).monospacedDigit()
              Button("下一页") { move(b.page + 1) }.disabled(b.page >= b.pages || saving)
            }
          }
          if !b.actions.isEmpty {
            LazyVGrid(
              columns: [GridItem(.adaptive(minimum: 150), alignment: .leading)],
              alignment: .leading, spacing: 8
            ) {
              ForEach(b.actions) { a in
                Button(a.label) {
                  if [
                    "enable", "oneRun", "accepted", "deferred", "rejected", "stageResult",
                    "retryAsAgent", "retryPages",
                  ]
                  .contains(a.operation) {
                    editing = a
                  } else {
                    pending = a
                  }
                }
              }
            }.disabled(saving || loading)
          }
        } else if loading {
          ProgressView("正在读取书库记录…").padding()
        }
        if !problem.isEmpty {
          HStack {
            Label(problem, systemImage: "exclamationmark.triangle")
            Button("重试") { store.requestRefresh() }
          }
          .foregroundStyle(LibraryColor.ochre)
        }
        if saving { ProgressView("正在处理…").controlSize(.small) }
        if !notice.isEmpty {
          Label(notice, systemImage: "checkmark.circle").foregroundStyle(LibraryColor.ochre)
        }
      }
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .alert(item: $pending) { a in
      Alert(
        title: Text(a.label + "？"), message: Text((board?.title ?? "") + "\n" + a.detail),
        primaryButton: .default(Text(a.label)) { Task { await apply(a) } },
        secondaryButton: .cancel(Text("返回")))
    }
    .sheet(item: $editing) { a in
      DeskForm(action: a, title: board?.title ?? "") { options in
        editing = nil
        Task { await apply(a, options: options) }
      }
    }
    .onDisappear { stopSampling() }
    .onChange(of: place) { _, _ in scrollToTop() }
    .task(id: place) { await follow() }
    .onChange(of: store.revision) { _, _ in Task { await read() } }
  }

  private func deskRow(_ r: DeskRow) -> some View {
    HStack(alignment: .center, spacing: 12) {
      VStack(alignment: .leading, spacing: 4) {
        if !r.title.isEmpty {
          Text(r.title).libraryStyle(.strong).multilineTextAlignment(.leading)
        }
        if !r.note.isEmpty {
          Text(r.note).libraryStyle(
            ["anchor", "passage", "chapterPage", "parallelPages", "catalogItem", "wiki", "wikiDraft", "artifact"].contains(
              place.link.route) ? .prose : .meta
          ).foregroundStyle(r.title.isEmpty ? LibraryColor.text : LibraryColor.muted)
            .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
        }
      }
      Spacer(minLength: 4)
      if !r.badge.isEmpty {
        Text(r.badge).libraryStyle(.meta).padding(.vertical, 3).padding(.horizontal, 7)
          .background(LibraryColor.wash, in: Capsule())
      }
      if r.link != nil {
        Image(systemName: "chevron.right").libraryStyle(.meta).foregroundStyle(LibraryColor.muted)
      }
    }.padding(.vertical, 9).frame(maxWidth: .infinity, alignment: .leading).contentShape(
      Rectangle())
  }
  private func invalidate() {
    stopSampling()
    token = UUID()
    board = nil
    problem = ""
    notice = ""
    loading = true
  }
  private func replace(_ p: Place) {
    guard place != p else {
      store.requestRefresh()
      return
    }
    invalidate()
    if !history.isEmpty { history.removeLast() }
    history.append(p)
  }
  private func search() {
    var p = place
    p.query = input.trimmingCharacters(in: .whitespacesAndNewlines)
    p.page = 1
    replace(p)
  }
  private func move(_ page: Int) {
    var p = place
    p.page = page
    replace(p)
  }
  private func open(_ link: DeskLink, filter: String = "") {
    if history.isEmpty && root == "home",
      let section = SectionID.allCases.first(where: { $0.deskRoot == link.route })
    {
      store.go(section)
      return
    }
    if ["job", "semanticJob"].contains(link.route) {
      let session = store.sessionID
      Task {
        do {
          let d = try await store.client.call(
            Detail.self,
            [
              "op": "detail",
              "source": link.route == "job" ? "processing_job" : "semantic_index_job",
              "id": link.key,
            ])
          guard session == store.sessionID else { return }
          store.show(d.run)
        } catch { if session == store.sessionID { problem = error.localizedDescription } }
      }
      return
    }
    invalidate()
    if history.isEmpty { history = [Place(link: DeskLink(root))] }
    history.append(Place(link: link, filter: filter))
    input = ""
  }
  private func back() {
    invalidate()
    history.removeLast()
    input = place.query
  }
  private func follow() async {
    await read()
    // Engine probes run once per request. Keystrokes never trigger a backend query.
    guard !locked,
      !place.link.route.hasPrefix("article."),
      ![
        "collectionCheck", "probe", "engines", "report", "reportItem", "artifactBody",
        "passage",
        "catalogItem",
      ].contains(place.link.route)
    else { return }
    while !Task.isCancelled {
      do { try await Task.sleep(nanoseconds: 30_000_000_000) } catch { return }
      if !saving { await read() }
    }
  }
  private func read() async {
    guard !locked else { return }
    let id = UUID()
    let p = place
    let session = store.sessionID
    token = id
    loading = true
    defer { if token == id { loading = false } }
    do {
      let b = try await store.client.call(
        DeskBoard.self,
        [
          "op": "desk", "public": store.account == nil, "route": p.link.route, "key": p.link.key,
          "query": p.query,
          "filter": p.filter, "page": p.page,
        ])
      guard !Task.isCancelled, token == id, place == p, session == store.sessionID else { return }
      board = b
      problem = ""
    } catch {
      guard !Task.isCancelled, token == id, place == p, session == store.sessionID else { return }
      board = nil
      problem = error.localizedDescription
      if let e = error as? LocalError, e.code == 401 { store.fail(e) }
    }
  }
  private func stopSampling() {
    sampleToken = UUID()
    sampler?.cancel()
    sampler = nil
  }

  private func sampleBooks(_ initial: SampleProgress, id: UUID) async {
    var progress = initial
    var mode =
      (initial.run.isEmpty || initial.checked == initial.total || initial.needsRestart == true)
      ? "start" : "next"
    let request = UUID().uuidString
    let session = store.sessionID
    let origin = place
    problem = ""
    defer { if id == sampleToken { sampler = nil } }
    while !Task.isCancelled, id == sampleToken, session == store.sessionID, origin == place {
      do {
        let b = try await store.client.call(
          DeskBoard.self,
          [
            "op": "deskSample", "mode": mode, "run": progress.run,
            "offset": progress.checked, "request": request, "page": origin.page,
            "filter": origin.filter,
          ])
        guard !Task.isCancelled, id == sampleToken, session == store.sessionID, origin == place,
          let next = b.sample
        else { return }
        progress = next
        board = b
        if progress.checked >= progress.total { return }
        mode = "next"
      } catch {
        if id == sampleToken && session == store.sessionID {
          problem = error.localizedDescription
          if let e = error as? LocalError, e.code == 401 { store.fail(e) }
        }
        return
      }
    }
  }

  private func apply(_ a: DeskAction, options: [String: Any] = [:]) async {
    guard !saving, board?.actions.contains(where: { $0.id == a.id }) == true else { return }
    saving = true
    defer { saving = false }
    guard let bytes = try? JSONSerialization.data(withJSONObject: options, options: [.sortedKeys])
    else { return }
    let key = a.id + SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    let id = requests[key] ?? UUID().uuidString
    let session = store.sessionID
    let origin = place
    requests[key] = id
    do {
      let result = try await store.client.call(
        DeskResult.self,
        [
          "op": "deskCommand", "name": a.name, "key": a.key, "version": a.version, "request": id,
          "options": options,
        ])
      guard session == store.sessionID, origin == place else { return }
      requests[key] = nil
      if result.link != place.link { open(result.link) } else { await read() }
      notice = result.message
    } catch {
      guard session == store.sessionID, origin == place else { return }
      problem = error.localizedDescription
      if let e = error as? LocalError, e.code == 401 { store.fail(e) }
    }
  }
}
