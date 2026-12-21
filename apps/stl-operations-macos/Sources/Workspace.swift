import Charts
import SwiftUI

// Use the native property wrapper when building with Command Line Tools.
typealias NativeState<T> = SwiftUI.State<T>

struct Card<Content: View>: View {
  let title: String, icon: String
  @ViewBuilder var content: Content
  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Label(title, systemImage: icon).libraryStyle(.section)
      content
    }.padding(18).frame(maxWidth: .infinity, alignment: .topLeading)
      .background(LibraryColor.surface, in: RoundedRectangle(cornerRadius: 4)).overlay(
        RoundedRectangle(cornerRadius: 4).strokeBorder(LibraryColor.line))
  }
}
struct Subtle: View {
  let text: String
  init(_ text: String) { self.text = text }
  var body: some View {
    Text(text).libraryStyle(.meta).foregroundStyle(LibraryColor.muted).fixedSize(
      horizontal: false, vertical: true)
  }
}
struct StateTag: View {
  let value: String
  var color: Color {
    switch value {
    case "running", "healthy", "normal", "resolved", "online", "succeeded":
      return LibraryColor.ochre
    case "failed", "critical", "stopped": return LibraryColor.danger
    case "warning", "degraded", "blocked", "recovering", "partial": return LibraryColor.ochre
    default: return .secondary
    }
  }
  var body: some View {
    Text(label(value)).libraryStyle(.meta).padding(.horizontal, 8).padding(
      .vertical, 3
    ).foregroundStyle(color).background(color.opacity(0.11), in: Capsule())
  }
}
struct Facts: View {
  let values: [(String, String)]
  var body: some View {
    Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 9) {
      ForEach(values.indices, id: \.self) { n in
        GridRow {
          Text(values[n].0).foregroundStyle(LibraryColor.muted)
          Text(values[n].1).textSelection(.enabled)
        }
      }
    }.libraryStyle(.ui)
  }
}
struct NeedLogin: View {
  let text: String
  @EnvironmentObject var s: Store
  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      Subtle(text)
      Button("登录书库") { s.loginSheet = true }.buttonStyle(.bordered)
    }
  }
}
struct Readouts: View {
  let host: Host?
  var body: some View {
    let m = host?.fresh == true ? host?.metrics : nil
    HStack(spacing: 12) {
      meter("CPU 使用率", "cpu", percent(m?.cpu), m?.cpu)
      meter("GPU 使用率", "rectangle.on.rectangle", percent(m?.gpu), m?.gpu)
      meter("内存压力", "memorychip", m?.pressure.map(label) ?? "未采集", nil)
    }
  }
  func meter(_ title: String, _ icon: String, _ text: String, _ number: Double?) -> some View {
    HStack(spacing: 12) {
      Image(systemName: icon).font(.title2).foregroundStyle(LibraryColor.ochre).frame(
        width: 40, height: 40
      )
      .background(LibraryColor.ochre.opacity(0.08), in: RoundedRectangle(cornerRadius: 4))
      VStack(alignment: .leading, spacing: 5) {
        Text(title).libraryStyle(.meta).foregroundStyle(LibraryColor.muted)
        Text(text).libraryStyle(.metric).monospacedDigit()
      }
      Spacer(minLength: 0)
    }.padding(16).frame(maxWidth: .infinity, alignment: .leading).background(
      .background, in: RoundedRectangle(cornerRadius: 4)
    ).overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(LibraryColor.line))
  }
}
struct Plot: View {
  let host: Host?
  let metric: String
  struct Sample: Identifiable { let id: Double, value: Double, group: Int }
  var dots: [Sample] {
    var result: [Sample] = []
    var group = 0
    var last = 0.0
    for p in host?.history ?? [] {
      let value: Double?
      switch metric {
      case "GPU": value = p.gpu
      case "内存": value = p.memory.map { $0 / 1_073_741_824 }
      default: value = p.cpu
      }
      if p.at - last > (host?.gap_seconds ?? 150) { group += 1 }
      if let value {
        result.append(Sample(id: p.at, value: value, group: group))
      } else {
        group += 1
      }
      last = p.at
    }
    return result
  }
  var body: some View {
    let data = dots
    if data.isEmpty {
      Subtle("尚未收到这项指标的读数。").frame(height: 105)
    } else {
      Chart(data) { item in
        LineMark(
          x: .value("采样时间", Date(timeIntervalSince1970: item.id)), y: .value("读数", item.value),
          series: .value("采样段", item.group)
        ).foregroundStyle(LibraryColor.ochre).lineStyle(StrokeStyle(lineWidth: 2))
        if data.count == 1 {
          PointMark(
            x: .value("采样时间", Date(timeIntervalSince1970: item.id)), y: .value("读数", item.value)
          ).foregroundStyle(LibraryColor.ochre)
        }
      }.chartYScale(
        domain:
          0...(metric == "内存"
          ? max(1, (host?.metrics?.capacity ?? 1_073_741_824) / 1_073_741_824) : 100)
      )
      .chartXAxis {
        AxisMarks(values: .automatic(desiredCount: 5)) { _ in
          AxisValueLabel(format: .dateTime.hour().minute())
        }
      }
      .chartYAxis { AxisMarks(position: .leading, values: .automatic(desiredCount: 3)) }
      .frame(height: 135).accessibilityLabel(
        metric == "内存" ? "内存用量趋势，单位 GiB" : metric + " 使用率趋势，单位百分比")
    }
  }
}
struct Workspace: View {
  @EnvironmentObject var s: Store
  @NativeState private var command = ""
  var body: some View {
    NavigationSplitView {
      LibrarySidebar()
    } detail: {
      ScrollViewReader { reader in
        ScrollView {
          VStack(alignment: .leading, spacing: 18) {
            if s.tab.deskRoot == nil {
              HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 6) {
                  Text(s.tab == .runs && s.selectedRun != nil ? "任务详情" : s.tab.rawValue)
                    .libraryStyle(
                      .title)
                  if let at = s.host?.at { Subtle("本机采样  " + dateText(at)) }
                }
                Spacer()
                if s.tab == .runs && s.selectedRun != nil {
                  Button("返回任务列表") {
                    s.selectedRun = nil
                    s.detail = nil
                  }
                }
              }
            }
            if !s.hostError.isEmpty && s.tab.deskRoot == nil {
              Label(s.hostError, systemImage: "exclamationmark.triangle").foregroundStyle(
                LibraryColor.ochre)
            }
            if !s.businessError.isEmpty {
              Text(s.businessError).foregroundStyle(LibraryColor.danger)
            }
            if !s.feedback.isEmpty { Subtle(s.feedback) }
            switch s.tab {
            case .knowledge, .index, .compilation, .outputs:
              KnowledgeDesk(root: s.tab.deskRoot ?? "home", entry: s.deskEntry) {
                reader.scrollTo("workspace-top", anchor: .top)
              }.id(
                s.sessionID.uuidString + s.tab.rawValue + (s.deskEntry?.route ?? "")
                  + (s.deskEntry?.key ?? ""))
            case .overview: Overview()
            case .resources: Resources()
            case .services: Services()
            case .runs: TaskView(command: $command)
            case .events: EventsView()
            case .intelligent, .activity: IntelligencePanel()
            }
          }.padding(.horizontal, 28).padding(.vertical, 24).frame(
            maxWidth: 1350, alignment: .leading
          )
          .frame(maxWidth: .infinity).id("workspace-top")
        }.id(s.tab.rawValue + (s.selectedRun?.ref ?? "") + s.selectedService)
          .background(LibraryColor.paper)
      }
    }
    .toolbar {
      Button {
        s.requestRefresh()
      } label: {
        Label("刷新", systemImage: "arrow.clockwise")
      }.help("刷新当前读数和记录").accessibilityLabel("刷新")
    }
    .sheet(isPresented: $s.loginSheet) { Login() }
    .confirmationDialog(
      "确认" + label(command) + "？",
      isPresented: Binding(get: { !command.isEmpty }, set: { v in if !v { command = "" } }),
      titleVisibility: .visible, presenting: command
    ) { pending in
      Button(label(pending), role: pending == "cancel" ? .destructive : nil) {
        if let d = s.detail { Task { await s.apply(pending, to: d) } }
      }
      Button("返回", role: .cancel) {}
    } message: { _ in
      Text(s.detail?.run.title ?? "")
    }
    .task(id: s.viewKey) { await s.loadView() }
    .onChange(of: s.hours) { _, _ in Task { await s.refreshHostRange() } }
    .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.sessionDidResignActiveNotification)) { _ in
      Task { await s.signOut() }
    }
    .onReceive(DistributedNotificationCenter.default().publisher(for: Notification.Name("com.apple.screenIsLocked"))) { _ in
      Task { await s.signOut() }
    }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
      if s.account != nil { Task { await s.loadView(poll: true) } }
    }
    .onReceive(NotificationCenter.default.publisher(for: .openEvents)) { _ in s.go(.events) }
  }
}
extension Notification.Name { static let openEvents = Notification.Name("STLOpenEvents") }
struct Overview: View {
  @EnvironmentObject var s: Store
  var body: some View {
    Readouts(host: s.host)
    if s.account != nil { AssistantAlerts() }
    Card(title: "CPU 使用率", icon: "waveform.path.ecg") {
      Plot(host: s.host, metric: "CPU")
      Button("查看 Mac 资源") { s.go(.resources) }.buttonStyle(.link)
    }
    HStack(alignment: .top, spacing: 14) {
      Card(title: "当前任务", icon: "square.stack.3d.up") {
        if s.account == nil {
          NeedLogin(text: "登录后可查看排队、运行和失败的任务。")
        } else if let tasks = s.summary?.tasks {
          if tasks.rows.isEmpty { Subtle("当前没有待处理的任务。") }
          ForEach(tasks.rows.prefix(4), id: \.ref) { run in
            Button {
              s.show(run)
            } label: {
              HStack {
                Text(run.title.isEmpty ? run.label : run.title).lineLimit(1)
                Spacer()
                StateTag(value: run.status)
              }
            }.buttonStyle(.plain)
          }
          Button("查看任务记录") { s.go(.runs) }.buttonStyle(.link)
        } else {
          ProgressView().controlSize(.small)
        }
      }
      Card(title: "最近告警", icon: "bell") {
        if let e = s.summary?.events.rows.first {
          Text(e.label)
          StateTag(value: e.status == "resolved" ? e.status : e.severity)
        } else if let e = s.host?.events.last {
          Text(e.label)
          StateTag(value: e.end == nil ? "critical" : "resolved")
        } else {
          Subtle(s.account == nil ? "本次采样未发现主机告警。" : "没有告警记录。")
        }
        Button("查看告警记录") { s.go(.events) }.buttonStyle(.link)
      }
    }
    if let h = s.host, h.fresh {
      let count = h.processes.filter { $0.status == "running" }.count
      Button {
        s.go(.services)
      } label: {
        Label("正在运行的书库进程  " + String(count), systemImage: "server.rack")
      }.buttonStyle(.link)
    }
  }
}
struct Login: View {
  @EnvironmentObject var s: Store
  @NativeState private var name = ""
  @NativeState private var password = ""
  @FocusState var focus: Bool
  var body: some View {
    VStack(alignment: .leading, spacing: 15) {
      Label("登录书库", systemImage: "person.crop.circle").libraryStyle(.section)
      Subtle("使用书库管理账号查看编纂、索引和后台任务。")
      TextField("邮箱或用户名", text: $name).focused($focus).textContentType(.username)
      SecureField("密码", text: $password).textContentType(.password)
      if !s.businessError.isEmpty {
        Text(s.businessError).foregroundStyle(LibraryColor.danger).libraryStyle(.meta)
      }
      HStack {
        Spacer()
        Button("关闭") { s.loginSheet = false }.keyboardShortcut(.cancelAction)
        Button(s.signingIn ? "正在登录…" : "登录") {
          Task {
            await s.signIn(name, password)
            password = ""
          }
        }.keyboardShortcut(.defaultAction).disabled(s.signingIn || name.isEmpty || password.isEmpty)
      }
    }.textFieldStyle(.roundedBorder).padding(25).frame(width: 370).onAppear { focus = true }
  }
}
