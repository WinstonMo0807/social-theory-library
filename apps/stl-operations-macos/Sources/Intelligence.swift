import SwiftUI

extension Int {
  var clampedWarning: Int { (50...100).contains(self) ? self : 80 }
}
struct AssistantSnapshot: Decodable {
  let version: Int
  let generated: Double
  let quota: Quota?
  let activity: Activity
  let continuity: Continuity?
  let archive: Coverage?
  let configured, local_verified: Bool
  let source: String
  let warnings: [String: String]
  struct Coverage: Decodable {
    let enabled: Bool
    let since: Double?
    let gaps: Int
  }
  struct Continuity: Decodable {
    let state: String
    let at: Double
    let stale: Bool
  }
  struct Quota: Decodable {
    let used, limit, remaining, pending_max, reset, modified: Double
    let calls, pending, estimated_calls, threshold: Int
    let stopped, resetting, today_recorded: Bool
    let lanes: [Lane]
    let history: [Day]
  }
  struct Lane: Decodable {
    let name, reason: String
    let limit, calls: Int
    let cost: Double
  }
  struct Day: Decodable {
    let date: String
    let used: Double?
    let calls, pending, unmatched: Int?
    let invalid: Bool?
  }
  struct Activity: Decodable {
    let rows: [Member]
    let days, page, total: Int
    let owner: Bool
  }
  struct Member: Decodable, Identifiable {
    let id, calls, chat, steps, active: Int
    let name: String
    let last_day: String?
    let operations: [Operation]
    let archived: Counts?
  }
  struct Counts: Decodable {
    let interactions, succeeded, failed, attempts: Int
    let models: [String]
    let prompt, completion: Int?
    let neurons: Double?
    let last, mean_ms: Double?
  }
  struct Operation: Decodable {
    let op: String
    let n: Int
    let at: Double
  }
}
private func neurons(_ value: Double) -> String { String(format: "%.4f", value) }

struct AssistantAlerts: View {
  @EnvironmentObject var s: Store
  var body: some View {
    if !s.monitorError.isEmpty || s.monitor?.warnings.isEmpty == false || (s.tab == .events && !s.alertChanges.isEmpty) {
      Card(title: "Intelligent 提醒", icon: "bell") {
        if !s.monitorError.isEmpty { Text("读数已过期 · " + s.monitorError) }
        if let snapshot = s.monitor {
          ForEach(snapshot.warnings.keys.sorted(), id: \.self) { key in
            Text(snapshot.warnings[key] ?? "").foregroundStyle(LibraryColor.ochre)
          }
          Subtle("最近核对  " + dateText(snapshot.generated))
        }
        if s.tab == .events && !s.alertChanges.isEmpty {
          DisclosureGroup("本次登录期间的变动") {
            ForEach(Array(s.alertChanges.enumerated()), id: \.offset) { item in Subtle(item.element) }
          }
        }
        if s.tab != .intelligent { Button("查看额度") { s.go(.intelligent) }.buttonStyle(.link) }
      }
    }
  }
}

struct IntelligencePanel: View {
  @EnvironmentObject var s: Store
  var body: some View {
    if s.account == nil {
      Card(title: "书库管理账号", icon: "lock") {
        NeedLogin(text: "登录后可核对助手用量和有权查看的活动记录。")
      }
    } else {
      AssistantAlerts()
      if s.monitorBusy { ProgressView("正在核对本机记录…").controlSize(.small) }
      if let value = s.monitor {
        Subtle(value.source + "  ·  " + dateText(value.generated) + (s.monitorError.isEmpty ? "" : "  ·  上次快照"))
        if s.tab == .activity {
          AccountPanel(snapshot: value).id(s.sessionID)
        } else {
          if let q = value.quota { QuotaPanel(q: q) }
          Card(title: "服务与模型", icon: "server.rack") {
            Facts(values: [
              ("免费云端签名配置", value.configured ? "已配置 · 未探测可用性" : "未配置或无效"),
              ("云端模型合约", "GLM 4.7 Flash · 实际调用以回执为准"),
              ("本地模型", value.local_verified ? "已验证" : "接口待验证 · 未启用切换"),
              ("Cloudflare 账户账单", "未接入"),
            ])
            if let c = value.continuity {
              let states = ["current":"同步无变化", "origin-writing":"本机正在写入", "paused":"已暂停",
                            "failed":"同步失败", "changed":"本机有变化", "catching-up":"追赶进度",
                            "checking-recovery":"恢复核对中", "prepared":"已准备", "returned":"已交还本机",
                            "draft-conflict":"草稿冲突", "origin-unhealthy":"源站异常"]
              Subtle("连续服务本地回执 · " + (states[c.state] ?? c.state) + " · " + dateText(c.at) + (c.stale ? " · 已过期" : ""))
            } else { Subtle("无连续服务回执") }
            Subtle("本机回执无法证明公网可访问。监控不会触发推理、同步或接管。")
            Button("查看账户活动") { s.go(.activity) }.buttonStyle(.link)
          }
        }
      }
    }
  }
}

struct QuotaPanel: View {
  @EnvironmentObject var s: Store
  let q: AssistantSnapshot.Quota
  let laneNames = ["batch":"批量", "curation":"策展", "quality":"质量", "catalog":"编目",
                   "dialog":"短答", "answer":"完整问答", "study":"研究", "answer_trial":"问答试验", "study_trial":"研究试验"]
  var body: some View {
    Card(title: "今日共享额度 · Neurons", icon: "gauge.with.dots.needle.50percent") {
      Text(neurons(q.used) + " / " + String(Int(q.limit))).libraryStyle(.metric)
      ProgressView(value: min(q.used, q.limit), total: q.limit)
      Facts(values: [
        ("账面剩余", neurons(q.remaining) + "  ·  以各任务可预留次数为准"),
        ("已预留", "\(q.calls) 次，其中 \(q.pending) 次未结算（\(neurons(q.pending_max)) Neurons）"),
        ("停止标记", q.stopped ? "已停止" : q.resetting ? "切换日保护" : "未设置"),
        ("下次重置", dateText(q.reset) + "  本地时间 · UTC 00:00"),
        ("账本写入", dateText(q.modified)),
      ])
      if !q.today_recorded { Subtle("当日尚无记录，历史保留空白。") }
      Subtle("含预扣、保守结算和旧版估算（\(q.estimated_calls) 次）。预留次数不代表成功次数。")
      Stepper("用量预警 \(s.threshold)%", value: $s.threshold, in: 50...100, step: 5)
        .onChange(of: s.threshold) { _, value in UserDefaults.standard.set(value, forKey: "operationsThreshold") }
    }
    Card(title: "当前账号可预留次数", icon: "list.bullet") {
      Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 10) {
        GridRow { Text("任务"); Text("上限"); Text("单次预扣"); Text("可预留") }.foregroundStyle(LibraryColor.muted)
        ForEach(q.lanes, id: \.name) { lane in
          GridRow {
            Text(laneNames[lane.name] ?? lane.name).help(lane.name)
            Text(String(lane.limit))
            Text(neurons(lane.cost))
            Text(lane.reason.isEmpty ? "\(lane.calls) 次" : "0 · " + lane.reason)
          }
        }
      }.monospacedDigit()
      Subtle("各任务共用一份额度，上限不可相加。UTC 23:58 起暂停预留。")
    }
    Card(title: "每日账本 · UTC", icon: "calendar") {
      DisclosureGroup("近 32 天 · 占用、预留与未结算") {
        ForEach(q.history, id: \.date) { day in
          HStack {
            Text(day.date)
            Spacer()
            if let used = day.used, let calls = day.calls, let pending = day.pending {
              Text(neurons(used) + " Neurons · \(calls) 次 · \(pending) 未结算")
              if let n = day.unmatched, n > 0 { Subtle("\(n) 次未归属") }
            } else { Subtle(day.invalid == true ? "记录异常" : "无记录") }
          }.monospacedDigit().padding(.vertical, 4)
        }
      }
    }
  }
}

struct AccountPanel: View {
  @EnvironmentObject var s: Store
  let snapshot: AssistantSnapshot
  @NativeState private var account = ""
  var body: some View {
    let info = snapshot.activity
    Card(title: info.owner ? "馆内账户" : "我的活动", icon: "person.2") {
      Picker("UTC 日期", selection: $s.days) {
        Text("今天").tag(1); Text("近 7 天").tag(7); Text("近 30 天").tag(30)
      }.pickerStyle(.segmented).onChange(of: s.days) { _, _ in s.accountPage = 1 }
      Subtle("按有记录的日期统计。预留来自日账本，任务步骤来自不可变历史，两者不能相加。")
      if snapshot.quota == nil { Subtle("账本不可用，预留和活跃日可能不完整。") }
      if snapshot.archive == nil { Subtle("当前站点未启用完整交互档案。历史问题、回答及个人计量无法由次数还原。") }
      if info.rows.isEmpty { Subtle("该期间无可见活动。") }
      ForEach(info.rows) { member in
        Divider()
        HStack {
          Text(member.name).libraryStyle(.strong)
          Spacer()
          if snapshot.archive != nil {
            Button("筛选此账号的档案") { account = String(member.id) }.buttonStyle(.link)
          }
        }
        if snapshot.quota != nil {
          Text("交互预留 \(member.chat) 次 · 自动化预留 \(member.calls - member.chat) 次")
        }
        Subtle("近 \(info.days) 天 · 活跃 \(member.active) 天 · 最近 " + (member.last_day ?? "无记录"))
        DisclosureGroup("任务步骤  \(member.steps)") {
          ForEach(member.operations, id: \.op) { item in
            HStack { Text(item.op); Spacer(); Text("\(item.n) 步"); Subtle("最近 " + dateText(item.at)) }
          }
        }
        if let x = member.archived {
          Text("交互 \(x.interactions) 次 · 完成 \(x.succeeded) · 失败 \(x.failed) · 模型尝试 \(x.attempts)")
          Subtle("最近交互 " + dateText(x.last) + " · 平均耗时 " + (x.mean_ms.map { String(Int($0)) + " ms" } ?? "未知"))
          Subtle("实际回报 · 输入 \(x.prompt.map(String.init) ?? "未知") / 输出 \(x.completion.map(String.init) ?? "未知") tokens · \(x.neurons.map(neurons) ?? "未知") Neurons")
          if !x.models.isEmpty { Subtle(x.models.joined(separator: "、")) }
        }
      }
      if info.total > 20 || info.page > 1 {
        Pager(page: info.page, pages: (info.total+19)/20, total: info.total) { s.accountPage = $0 }
      }
    }
    if let coverage = snapshot.archive {
      ArchivePanel(coverage: coverage, account: $account)
    }
  }
}
