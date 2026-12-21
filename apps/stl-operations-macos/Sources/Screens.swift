import SwiftUI

struct Resources: View {
  @EnvironmentObject var s: Store
  @NativeState private var metric = "CPU"
  var body: some View {
    Readouts(host: s.host)
    Card(title: "资源趋势", icon: "chart.xyaxis.line") {
      HStack {
        Picker("指标", selection: $metric) { ForEach(["CPU", "GPU", "内存"], id: \.self) { Text($0) } }
          .frame(width: 155)
        Spacer()
        Picker("时间", selection: $s.hours) {
          ForEach([1, 6, 24], id: \.self) { Text("近 " + String($0) + " 小时").tag($0) }
        }.pickerStyle(.segmented).fixedSize()
      }
      Plot(host: s.host, metric: metric)
    }
    if let m = s.host?.metrics {
      Card(title: "最近一次读数", icon: "memorychip") {
        Facts(values: [
          ("物理内存", gib(m.capacity)), ("内存用量（估算）", gib(m.memory)), ("已用交换空间", gib(m.swap)),
          ("系统盘可用空间", gib(m.disk_free)), ("系统盘总容量", gib(m.disk_total)),
          ("网络接收（en 接口）", rate(m.net_in_bps)), ("网络发送", rate(m.net_out_bps)),
          ("磁盘读取", rate(m.disk_read_bps)), ("磁盘写入", rate(m.disk_write_bps)),
        ])
        Subtle("读数来自整台 Mac。采样中断时，趋势图会留出空白。")
      }
    }
  }
}
struct Services: View {
  @EnvironmentObject var s: Store
  var body: some View {
    if !s.selectedService.isEmpty {
      Card(title: "关联服务", icon: "link") {
        if let p = s.host?.processes.first(where: { $0.key == s.selectedService }) {
          Text(p.label).bold()
          StateTag(value: p.status)
          Facts(values: [
            ("进程号", p.pid.map(String.init) ?? "未运行"), ("CPU 使用率", percent(p.cpu)),
            ("常驻内存", residentMemory(p.rss)),
          ])
        } else if let c = s.summary?.checks.first(where: { $0.key == s.selectedService }) {
          Text(c.label).bold()
          CheckDetails(check: c)
        } else {
          Subtle("最近没有这个服务的记录。")
        }
        Button("返回全部服务") { s.selectedService = "" }.buttonStyle(.link)
      }
    }
    Card(title: "书库进程", icon: "server.rack") {
      Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 9) {
        GridRow {
          Text("服务")
          Text("状态")
          Text("进程号")
          Text("CPU")
          Text("常驻内存")
        }.foregroundStyle(LibraryColor.muted).libraryStyle(.meta)
        ForEach(s.host?.processes ?? []) { p in
          GridRow {
            Button(p.label) { s.selectedService = p.key }.buttonStyle(.link).frame(
              maxWidth: .infinity, alignment: .leading)
            StateTag(value: p.status)
            Text(p.pid.map(String.init) ?? "—")
            Text(percent(p.cpu))
            Text(residentMemory(p.rss))
          }
        }
      }.libraryStyle(.meta).monospacedDigit()
      if s.host?.processes.isEmpty != false { Subtle("尚未取得进程读数。") }
    }
    if s.account == nil {
      Card(title: "服务检查与执行器", icon: "checkmark.circle") { NeedLogin(text: "登录后可查看书库的检查记录和执行器心跳。") }
    } else if let summary = s.summary {
      HStack {
        Button("执行队列") { s.showBusiness("capacity") }.accessibilityLabel("执行队列")
        Button("OCR 设置与测试") { s.showBusiness("ocrConfig") }.accessibilityLabel("OCR 设置与测试")
        Button("失败与重试") { s.showBusiness("failures") }.accessibilityLabel("失败与重试")
      }
      Card(title: "服务检查", icon: "checkmark.circle") {
        ForEach(summary.checks) { c in
          DisclosureGroup {
            CheckDetails(check: c).padding(.vertical, 7)
            Button("检测历史与恢复操作") { s.showBusiness("serviceTest", c.key) }.buttonStyle(.link)
              .accessibilityLabel(c.label + "检测历史与恢复操作")
          } label: {
            HStack {
              Text(c.label)
              Spacer()
              StateTag(value: c.status)
            }
          }
          Divider()
        }
      }
      Card(title: "执行器", icon: "cpu") {
        if summary.executors.isEmpty { Subtle("尚无执行器登记。") }
        ForEach(summary.executors) { e in
          HStack {
            VStack(alignment: .leading) {
              Text(e.label)
              Subtle("最近心跳  " + dateText(e.at))
            }
            Spacer()
            if let load = e.load, let capacity = e.capacity {
              Text(String(load) + " / " + String(capacity)).monospacedDigit()
            }
            StateTag(value: e.status)
          }
          Divider()
        }
      }
    }
  }
}
struct CheckDetails: View {
  let check: Check
  var body: some View {
    Facts(
      values: [
        ("检查结果", label(check.status)), ("检查时间", dateText(check.at)),
        ("耗时", check.latency.map { String($0) + " 毫秒" } ?? "无记录"),
        ("检查记录", check.summary.isEmpty ? "尚无记录" : check.summary),
      ] + (check.code.isEmpty ? [] : [("错误代码", check.code)]))
    if check.stale { Subtle("这条检查记录已过期。") }
  }
}
struct Pager: View {
  let page: Int, pages: Int, total: Int
  var move: (Int) -> Void
  var body: some View {
    HStack {
      Text("共 " + String(total) + " 条").foregroundStyle(LibraryColor.muted)
      Spacer()
      Button("上一页") { move(page - 1) }.disabled(page <= 1)
      Text(String(page) + " / " + String(max(1, pages))).monospacedDigit()
      Button("下一页") { move(page + 1) }.disabled(page >= pages)
    }.libraryStyle(.meta)
  }
}
struct TaskView: View {
  @EnvironmentObject var s: Store
  @Binding var command: String
  var body: some View {
    if s.account == nil {
      Card(title: "任务记录", icon: "square.stack.3d.up") { NeedLogin(text: "登录后可按书名、任务类型和处理状态查找记录。") }
    } else if let selected = s.selectedRun {
      if let d = s.detail, d.run.ref == selected.ref {
        let r = d.run
        Card(title: r.title.isEmpty ? r.label : r.title, icon: "book.closed") {
          StateTag(value: r.status)
          Facts(values: runFacts(r))
          if r.source == "processing_job" {
            Button("处理选项与失败记录") { s.showOptions(r.id) }.buttonStyle(.link)
          }
          if r.source == "curation_run" {
            Button("查看编纂阶段和产物") { s.showCompilation(r.id) }.buttonStyle(.link)
          }
          if !r.activity.isEmpty { Subtle(r.activity) }
          if !d.actions.isEmpty {
            HStack {
              ForEach(d.actions, id: \.self) { a in
                Button(label(a)) { command = a }.disabled(s.busy)
              }
            }
          }
        }
        Card(title: "任务时间线", icon: "clock") {
          ForEach(Array(d.timeline.enumerated()), id: \.offset) { _, e in
            HStack {
              Circle().fill(LibraryColor.ochre).frame(width: 6, height: 6)
              Text(e.label)
              if let code = e.code, !code.isEmpty { Subtle(code) }
              Spacer()
              Subtle(dateText(e.at))
            }
          }
        }
        Card(title: "当时的主机读数", icon: "cpu") {
          if let m = d.metrics {
            Facts(values: [
              ("采样时间", dateText(d.sample_at)), ("CPU 使用率", percent(m.cpu)),
              ("GPU 使用率", percent(m.gpu)), ("整机内存用量", gib(m.memory)),
            ])
          } else {
            Subtle("任务最近更新前后 90 秒内没有主机样本。")
          }
        }
      } else if s.businessError.isEmpty {
        ProgressView("正在读取任务…")
      }
    } else {
      Card(title: "任务记录", icon: "square.stack.3d.up") {
        HStack {
          Picker("范围", selection: Binding(get: { s.scope }, set: { s.setScope($0) })) {
            Text("当前待办").tag("current")
            Text("全部记录").tag("history")
          }.pickerStyle(.segmented).labelsHidden().fixedSize()
          Spacer()
          TextField("书名或文件名", text: $s.search).textFieldStyle(.roundedBorder).onSubmit { search() }
          Button("搜索") { search() }
        }
        HStack {
          Picker(
            "状态",
            selection: Binding(
              get: { s.status },
              set: {
                s.status = $0
                s.page = 1
              })
          ) {
            Text("所有状态").tag("")
            ForEach(
              ["running", "pending", "failed", "blocked", "partial", "paused"]
                + (s.scope == "history" ? ["succeeded", "canceled"] : []), id: \.self
            ) { Text(label($0)).tag($0) }
          }.frame(maxWidth: 200)
          Picker(
            "类型",
            selection: Binding(
              get: { s.kind },
              set: {
                s.kind = $0
                s.page = 1
              })
          ) {
            Text("所有类型").tag("")
            ForEach((s.runs?.kinds ?? [:]).keys.sorted(), id: \.self) { k in
              Text(s.runs?.kinds[k] ?? k).tag(k)
            }
          }.frame(maxWidth: 260)
          Spacer()
        }
        if let data = s.runs {
          if data.rows.isEmpty { Subtle("没有符合条件的任务。").padding(.vertical, 12) }
          ForEach(data.rows, id: \.ref) { r in
            Button {
              s.show(r)
            } label: {
              HStack {
                VStack(alignment: .leading, spacing: 4) {
                  Text(r.title.isEmpty ? r.label : r.title).libraryStyle(.strong)
                  Subtle(r.label)
                }
                Spacer()
                if let p = r.progress {
                  Text(String(p.done) + " / " + String(p.total) + " " + p.unit).libraryStyle(.meta)
                }
                StateTag(value: r.status)
                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
              }
            }.buttonStyle(.plain)
            Divider()
          }
          Pager(page: data.page, pages: data.pages, total: data.total) { s.page = $0 }
        } else if s.businessError.isEmpty {
          ProgressView().controlSize(.small)
        }
      }
    }
  }
  func search() {
    s.page = 1
    s.query = s.search.trimmingCharacters(in: .whitespacesAndNewlines)
    s.revision += 1
  }
}
struct EventsView: View {
  @EnvironmentObject var s: Store
  func target(_ key: String) {
    if ["memory", "collector"].contains(key) {
      s.go(.resources)
    } else {
      s.go(.services)
      s.selectedService = key
    }
  }
  var body: some View {
    HStack {
      Button(s.notify ? "关闭本机通知" : "开启本机通知") { Task { await s.notifications() } }
      Subtle("应用运行时提醒严重告警和恢复事件。")
    }
    if s.account != nil { AssistantAlerts() }
    if s.account == nil {
      Card(title: "主机告警", icon: "bell") {
        let items = (s.host?.events ?? []).sorted { $0.last > $1.last }
        if items.isEmpty { Subtle("没有主机告警记录。") }
        ForEach(items) { e in
          DisclosureGroup {
            Facts(values: [
              ("开始时间", dateText(e.start)), ("最近发现", dateText(e.last)), ("恢复时间", dateText(e.end)),
            ])
            Button("查看关联读数") { target(e.key) }
          } label: {
            HStack {
              Text(e.label)
              Spacer()
              StateTag(value: e.end == nil ? "critical" : "resolved")
            }
          }
        }
      }
      Card(title: "书库告警", icon: "exclamationmark.bubble") {
        NeedLogin(text: "登录后可查看业务告警、检查结果和恢复时间。")
      }
    } else {
      Card(title: "告警记录", icon: "bell") {
        Picker(
          "状态",
          selection: Binding(
            get: { s.eventStatus },
            set: {
              s.eventStatus = $0
              s.eventPage = 1
            })
        ) {
          Text("全部").tag("")
          Text("待处理").tag("open")
          Text("已恢复").tag("resolved")
        }.labelsHidden().pickerStyle(.segmented).fixedSize()
        if let feed = s.events {
          if feed.rows.isEmpty { Subtle("没有符合条件的告警。") }
          ForEach(feed.rows) { e in
            DisclosureGroup {
              VStack(alignment: .leading, spacing: 10) {
                if !e.message.isEmpty { Text(e.message).textSelection(.enabled) }
                Facts(
                  values: [
                    ("首次发生", dateText(e.first)), ("最近发现", dateText(e.last)),
                    ("恢复时间", dateText(e.end)),
                  ] + (e.code.isEmpty ? [] : [("错误代码", e.code)]))
                HStack {
                  Button("查看关联读数") { target(e.target) }
                  if e.read_at == nil {
                    Button("标为已读") { Task { await s.mark(e) } }.disabled(s.busy)
                  } else {
                    Subtle("已读于 " + dateText(e.read_at))
                  }
                }
              }.padding(.vertical, 8)
            } label: {
              HStack {
                Text(e.label)
                Spacer()
                Text(dateText(e.end ?? e.last)).libraryStyle(.meta).foregroundStyle(
                  LibraryColor.muted)
                StateTag(value: e.status == "resolved" ? e.status : e.severity)
              }
            }
            Divider()
          }
          Pager(page: feed.page, pages: feed.pages, total: feed.total) { s.eventPage = $0 }
        } else if s.businessError.isEmpty {
          ProgressView().controlSize(.small)
        }
      }
    }
  }
}

private func runFacts(_ r: Run) -> [(String, String)] {
  var values: [(String, String)] = [
    ("任务类型", r.label), ("当前阶段", r.stage.isEmpty ? "未记录" : r.stage),
    (
      "处理进度",
      r.progress.map { String($0.done) + " / " + String($0.total) + " " + $0.unit } ?? "未记录处理数量"
    ), ("开始时间", dateText(r.started)), ("最近更新", dateText(r.updated)), ("结束时间", dateText(r.ended)),
    ("执行器", r.executor.isEmpty ? "无关联记录" : r.executor), ("最近心跳", dateText(r.heartbeat)),
    ("执行次数", r.attempt.map(String.init) ?? "无记录"), ("任务编号", r.id),
  ]
  if let created = r.created.flatMap(parseDate), let end = r.started.flatMap(parseDate) ?? (r.status == "pending" ? Date() : nil), end >= created {
    values.append(("创建至开始或当前", String(Int(end.timeIntervalSince(created))) + " 秒"))
  }
  if let started = r.started.flatMap(parseDate), let end = r.ended.flatMap(parseDate) ?? (r.status == "running" ? Date() : nil), end >= started {
    values.append(("运行间隔（含暂停）", String(Int(end.timeIntervalSince(started))) + " 秒"))
  }
  if let code = r.error_code, !code.isEmpty { values.append(("错误代码", code)) }
  return values
}
