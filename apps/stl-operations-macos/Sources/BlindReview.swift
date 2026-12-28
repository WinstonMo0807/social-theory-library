import SwiftUI

private struct ReviewedOriginal: Decodable {
  let id, title, exact, url: String
  let pages: [Int]
}

private struct QuestionProgress: Decodable {
  struct Choice: Decodable, Identifiable {
    let id, label: String
    let index: Int
  }
  let completed, total: Int
  let timed, measuredMs: Int?
  let pending: Int?
  let mine: String?
  let peers: [Choice]
}

private struct ReviewExcerpt: Decodable {
  let questionProgress: QuestionProgress?
  let peer: ReviewedOriginal?
  let id, question, title, exact, url: String
  let index, total: Int
  let pages: [Int]
  let saved: Bool
  let completed: Int?
  let previouslyRead: Bool?
  let myReading: String?
}

private struct Assessment {
  var role = ""
  var page = false
  var quote = false
  var voice = false
  var scope = false
  var touched: Bool { !role.isEmpty || page || quote || voice || scope }
  var ready: Bool {
    !role.isEmpty && (role != "direct" || (page && quote && voice && scope))
  }
  var values: [String:Any] {
    ["role":role, "page_checked":page, "quote_checked":quote,
      "attribution_checked":voice, "conditions_checked":scope]
  }
}

private struct ReviewTime {
  private let opened: TimeInterval
  private var started: TimeInterval?
  private var ended: TimeInterval?
  private var total: TimeInterval = 0

  init(now: TimeInterval = ProcessInfo.processInfo.systemUptime) { opened = now }
  var running: Bool { started != nil }
  var touched: Bool { running || total > 0 }

  mutating func resume(at now: TimeInterval = ProcessInfo.processInfo.systemUptime) {
    guard !running else { return }
    started = now
    ended = nil
  }

  mutating func pause(at now: TimeInterval = ProcessInfo.processInfo.systemUptime) {
    guard let start = started else { return }
    total += now - start
    started = nil
  }

  func milliseconds(at now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Int {
    Int((total + (started.map { now - $0 } ?? 0)) * 1000)
  }

  mutating func receipt(at now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> [String:Any] {
    pause(at: now)
    // A lost response must not add waiting time or change a retried receipt.
    let finish = ended ?? now
    ended = finish
    let seconds = finish - opened
    var fields: [String:Any] = ["seconds":seconds]
    let ms = min(milliseconds(at: finish), Int(seconds * 1000))
    if ms > 0 { fields["measuredMs"] = ms }
    return fields
  }
}

private struct AssessmentFields: View {
  let label: String
  @Binding var result: Assessment
  var body: some View {
    VStack(alignment:.leading) {
      Picker(label,selection:$result.role) {
        Text("待判断").tag("")
        Text("无关").tag("unrelated")
        Text("背景或仅提及").tag("context")
        Text("限定").tag("qualifies")
        Text("反证").tag("counter")
        Text("直接回答").tag("direct")
      }.pickerStyle(.segmented)
      HStack {
        Toggle("原页对应",isOn:$result.page)
        Toggle("逐字一致",isOn:$result.quote)
        Toggle("归属准确",isOn:$result.voice)
        Toggle("条件相符",isOn:$result.scope)
      }
    }
  }
}

struct BlindReview: View {
  @EnvironmentObject var store: Store
  @NativeState private var row: ReviewExcerpt?
  @NativeState private var issue = ""
  @NativeState private var busy = false
  @NativeState private var first = Assessment()
  @NativeState private var second = Assessment()
  @NativeState private var timing = ReviewTime()
  @NativeState private var failedIndex: Int?
  @NativeState private var unsavedID: String?
  @NativeState private var discard = false
  @NativeState private var study = "original"

  private var dual: Bool { study == "comparison" }
  private var ready: Bool { first.ready && (!dual || second.ready) }
  private var dirty: Bool { row?.saved != true && (first.touched || second.touched || timing.touched) }

  private func fetch(_ index: Int? = nil, saving: Bool = false, comparing choice: QuestionProgress.Choice? = nil) async {
    guard !busy, store.account != nil else { return }
    busy = true
    defer { busy = false }
    let session = store.sessionID
    var payload: [String: Any] = ["op":"researchDesk", "blind":true, "study":study]
    if study.hasPrefix("scholar") { payload["byQuestion"] = true }
    if let index { payload["index"] = index }
    if let choice {
      guard let row, row.index == index, !saving, !dirty else { return }
      payload["peer"] = ["base":row.id,"id":choice.id,"index":choice.index] as [String:Any]
    }
    if saving {
      guard let row, ready, !row.saved else { return }
      var decision = timing.receipt()
      decision["id"] = row.id
      if dual {
        decision["first"] = first.values
        decision["second"] = second.values
      } else { decision.merge(first.values) { current, _ in current } }
      payload["decision"] = decision
    }
    do {
      let value = try await store.client.call(ReviewExcerpt.self, payload)
      guard session == store.sessionID else { return }
      let keepDraft = unsavedID == value.id
      unsavedID = nil
      row = value
      issue = ""
      failedIndex = nil
      if !saving && !keepDraft {
        timing = ReviewTime()
        first = Assessment()
        second = Assessment()
      }
    } catch {
      guard session == store.sessionID else { return }
      if saving { unsavedID = row?.id }
      row = nil
      failedIndex = index
      issue = (error as? LocalError)?.text ?? "无法核实本轮题本、阅读权限或原文位置。"
    }
  }

  @ViewBuilder private func progress(_ r: ReviewExcerpt, _ group: QuestionProgress) -> some View {
    HStack {
      Text("本题已评 \(group.completed) / \(group.total) 处").monospacedDigit()
      if let pending = group.pending {
        Button("本题下一处未评") { Task { await fetch(pending) } }.disabled(dirty)
      }
      Spacer()
      if let mine = group.mine {
        Text("本处初评　"+mine).font(.callout).foregroundStyle(.secondary)
      }
      if !group.peers.isEmpty {
        Menu("对读已评原文") {
          ForEach(group.peers) { choice in
            Button("第 \(choice.index + 1) 处　\(choice.label)") {
              Task { await fetch(r.index, comparing:choice) }
            }
          }
        }.fixedSize().disabled(dirty)
      }
      if r.peer != nil {
        Button("收起对读") { Task { await fetch(r.index) } }.disabled(dirty)
      }
    }
  }

  private func duration(_ ms: Int) -> String {
    String(format:"%d:%02d", ms / 60000, (ms / 1000) % 60)
  }

  @ViewBuilder private func stopwatch(_ group: QuestionProgress, saved: Bool) -> some View {
    if let timed = group.timed, let ms = group.measuredMs {
      Text("本题各处末次初评　计时 \(timed)/\(group.completed) 处 · \(duration(ms))")
        .font(.caption).monospacedDigit().foregroundStyle(.secondary)
    }
    if !saved {
      if timing.running {
        TimelineView(.periodic(from:.now, by:1)) { _ in
          Text(duration(timing.milliseconds())).monospacedDigit()
        }
        Button("暂停计时") { timing.pause() }
      } else {
        if timing.touched { Text(duration(timing.milliseconds())).monospacedDigit() }
        Button(timing.touched ? "继续计时" : "开始计时") { timing.resume() }
      }
    }
  }

  private func original(_ title: String, _ pages: [Int], _ text: String) -> some View {
    VStack(alignment:.leading, spacing:6) {
      Text("《\(title)》 · PDF 第 \(pages.map(String.init).joined(separator:"、")) 页")
        .foregroundStyle(.secondary)
      ScrollView {
        Text(text).textSelection(.enabled).lineSpacing(5)
          .frame(maxWidth:.infinity, alignment:.leading).padding(.trailing)
      }.frame(minHeight:100)
    }
  }

  @ViewBuilder private func originals(_ r: ReviewExcerpt) -> some View {
    HStack(alignment:.top, spacing:12) {
      original(r.title,r.pages,r.exact).id(r.id)
      if let other = r.peer, let choice = r.questionProgress?.peers.first(where: { $0.id == other.id }) {
        Divider()
        VStack(alignment:.leading, spacing:6) {
          HStack {
            Text("第 \(choice.index + 1) 处　\(choice.label)").font(.callout)
            Spacer()
            ArgumentReading(seed:["index":choice.index,"id":choice.id,"study":study], title:"《\(other.title)》")
            if let url = URL(string:other.url), isLibraryCitation(url) {
              Link("回读 PDF 原页", destination:url)
            }
          }
          original(other.title,other.pages,other.exact)
        }.id(other.id)
      }
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text("检索原文 · 个人初评").font(.headline)
        Spacer()
        Picker("题本", selection:$study) {
          Text("综合研究问题").tag("original")
          Text("理论原文 1–2").tag("theory")
          Text("理论原文 3").tag("third")
          Text("术语辨析").tag("terms")
          Text("跨页补读").tag("return")
          Text("同词两问").tag("comparison")
          Text("理论章节").tag("outline")
          Text("章节配对").tag("route_chapter")
          Text("摘录对照").tag("route_excerpt")
          Text("学者理论问题 · 48").tag("scholar")
          Text("学者理论问题 · 独立补查").tag("scholar_outside")
          Text("学者理论问题 · 第二轮").tag("scholar_current")
          Text("第二轮 · 初选补查").tag("scholar_current_outside")
          Text("第二轮 · 全文补查").tag("scholar_complement")
          Text("第二轮 · 引文评阅").tag("scholar_reading")
          Text("学者理论问题 · 第三轮").tag("scholar_paired")
          Text("第三轮 · 初选补查").tag("scholar_paired_outside")
          Text("第三轮 · 引文评阅").tag("scholar_paired_reading")
          Text("学者理论问题 · 第四轮").tag("scholar_theory")
          Text("第四轮 · 初选补查").tag("scholar_theory_outside")
          Text("第四轮 · 引文评阅").tag("scholar_theory_reading")
          Text("学者理论问题 · 第五轮").tag("scholar_inquiry")
          Text("第五轮 · 初选补查").tag("scholar_inquiry_outside")
          Text("第五轮 · 引文评阅").tag("scholar_inquiry_reading")
        }.pickerStyle(.menu).frame(maxWidth:260)
          .disabled(dirty)
      }
      if study.hasPrefix("scholar_inquiry") {
        Text("两批排名及证据要求核验后开放。主评、初选补查和引文评阅分别记录，补查与引文不改变原排名。")
          .font(.caption)
      } else if study == "scholar_theory_reading" {
        Text("本组有 26 题可读，另 22 题没有引文。引文作用单独评阅，不计入主排名。")
          .font(.caption)
      } else if study == "scholar_paired_reading" {
        Text("本组有 28 题可读，另 20 题没有引文。引文作用单独评阅，不计入主排名。")
          .font(.caption)
      } else if study == "scholar_reading" {
        Text("本组有 31 题可读，另 17 题没有引文。可补读前后文，再判断原话对问题的作用。")
          .font(.caption)
      }
      Text("每处原文合并显示一次，隐藏检索系统和名次。初评只保存在本机，不会发布或确认观点。")
        .font(.caption).foregroundStyle(.secondary)
      if let r = row {
        if let count = r.completed {
          HStack {
            Text("我的初评　\(count) / \(r.total) 处").monospacedDigit()
            if r.previouslyRead == true { Text("已评过").foregroundStyle(.secondary) }
            Spacer()
            Button("第一处未评") { Task { await fetch() } }
              .disabled(count == r.total || dirty)
          }
        }
        HStack {
          Button("上一处") { Task { await fetch(r.index - 1) } }.disabled(r.index == 0 || dirty)
          Text("\(r.index+1) / \(r.total)").monospacedDigit()
          Button(r.saved ? "下一处" : "暂跳过") { Task { await fetch(r.index + 1) } }
            .disabled(r.index + 1 == r.total || dirty)
          Spacer()
          ArgumentReading(seed:["index":r.index, "id":r.id, "study":study], title:"《\(r.title)》")
          if let url = URL(string:r.url), isLibraryCitation(url) {
            Link("回读 PDF 原页", destination:url)
          }
        }
        Text(r.question).font(.title3)
        if let group = r.questionProgress { progress(r,group) }
        if let mine = r.myReading {
          Text("我的最近一次初评　"+mine).font(.callout).foregroundStyle(.secondary)
        }
        originals(r)
        VStack(alignment:.leading) {
          AssessmentFields(label:dual ? "第一问" : "证据作用",result:$first)
          if dual { AssessmentFields(label:"第二问",result:$second) }
          HStack {
            if dual { Text("同一处原文可以对两问起不同作用。").font(.caption) }
            if let group = r.questionProgress { stopwatch(group, saved:r.saved) }
            Spacer()
            if dirty { Button("撤销本次填写") { discard = true } }
            Button(r.saved ? "初评已记录" : "记录个人初评") {
              Task { await fetch(r.index, saving:true) }
            }.disabled(!ready)
          }
        }.disabled(r.saved)
        Text(r.questionProgress == nil
          ? "直接回答须逐项核实。未勾选表示尚未确认。页面停留时间包括中断。"
          : "直接回答须逐项核实。计时自愿，回读 PDF 时继续，离开请暂停。仅随初评保存，页面停留时间另记。")
          .font(.caption).foregroundStyle(.secondary)
      } else if !issue.isEmpty {
        Text(issue).foregroundStyle(.orange)
        Button("重新读取") { Task { await fetch(failedIndex) } }
        if dirty { Button("撤销本次填写") { discard = true } }
      }
      if busy { ProgressView().controlSize(.small) }
    }
    .disabled(busy).frame(maxWidth:.infinity, maxHeight:.infinity, alignment:.topLeading)
    .confirmationDialog("放弃本次未保存的初评？", isPresented:$discard) {
      Button("放弃本次填写", role:.destructive) {
        first = Assessment()
        second = Assessment()
        unsavedID = nil
        timing = ReviewTime()
      }
      Button("继续填写", role:.cancel) {}
    }
    .onChange(of:study) { _, _ in
      row = nil
      timing = ReviewTime()
      first = Assessment()
      second = Assessment()
      unsavedID = nil
      issue = ""
      failedIndex = nil
      Task { await fetch() }
    }
    .onReceive(NSWorkspace.shared.notificationCenter.publisher(for:NSWorkspace.willSleepNotification)) { _ in
      timing.pause()
    }
    .onDisappear { timing.pause() }
    .task { if row == nil && unsavedID == nil { await fetch() } }
  }
}
