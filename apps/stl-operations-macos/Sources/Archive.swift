import SwiftUI
import UniformTypeIdentifiers

struct ArchivePage: Decodable {
  let version: Int
  let items: [Item]
  let cursor: String?
  struct Item: Identifiable, Decodable {
    let id, category, operation, status, conversation, request, source: String
    let time: Double
    let account: Int
  }
}
struct ArchiveDetail: Decodable, Identifiable {
  let id, body: String
  let version: Int
  let sections: [String]
  enum CodingKeys: String, CodingKey { case id, body, version }
  init(from decoder: Decoder) throws {
    let data = try decoder.container(keyedBy: CodingKeys.self)
    id = try data.decode(String.self, forKey: .id)
    body = try data.decode(String.self, forKey: .body)
    version = try data.decode(Int.self, forKey: .version)
    guard var record = try JSONSerialization.jsonObject(with: Data(body.utf8)) as? [String:Any],
          record["id"] as? String == id, version == 1 else {
      throw LocalError(code: 503, text: "档案返回格式不匹配。")
    }
    var parts: [Any] = []
    for name in ["submitted", "visible", "attempts"] {
      guard let part = record.removeValue(forKey: name) else { throw LocalError(code: 503, text: "内容不完整。") }
      parts.append(part)
    }
    parts.append(record)
    sections = try parts.map {
      let bytes = try JSONSerialization.data(withJSONObject: $0, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
      return String(decoding: bytes, as: UTF8.self)
    }
  }
}

struct ArchivePanel: View {
  @EnvironmentObject var s: Store
  let coverage: AssistantSnapshot.Coverage
  @Binding var account: String
  @NativeState private var search = ""
  @NativeState private var model = ""
  @NativeState private var category = ""
  @NativeState private var status = ""
  @NativeState private var conversation = ""
  @NativeState private var page: ArchivePage?
  @NativeState private var detail: ArchiveDetail?
  @NativeState private var busy = false
  @NativeState private var error = ""
  @NativeState private var notice = ""
  @NativeState private var revision = UUID()
  private var fields: [String: String] {
    ["q":search, "model":model, "category":category, "status":status, "account":account, "conversation":conversation]
  }
  var body: some View {
    Card(title: "交互档案", icon: "lock.doc") {
      Subtle((coverage.enabled ? "已启用采集" : "采集已关闭") + " · 最早可见记录 " + dateText(coverage.since) + " · 待核对 \(coverage.gaps) 条")
      Subtle("查询、查看及导出会留下审计记录。只搜索当前有权查看的内容。")
      Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 10) {
        GridRow {
          TextField("账户编号", text: $account)
          Picker("类型", selection: $category) {
            Text("全部").tag("")
            ForEach(["问答","检索","辅助阅读","证据复核","策展","学术关系","编目","批量","任务","其他"], id: \.self) { Text($0) }
          }
          Picker("状态", selection: $status) {
            Text("全部").tag("")
            ForEach(["completed","partial","pending","failed","unknown","cancelled"], id: \.self) { Text(label($0)) }
          }
        }
        GridRow {
          TextField("会话编号", text: $conversation)
          TextField("模型合约名", text: $model)
          Button("清空筛选") { account = ""; category = ""; model = ""; conversation = ""; search = ""; status = "" }
        }
      }
      HStack {
        TextField("搜索已提交内容和可见回答", text: $search).onSubmit { query() }
        Button("查询近 \(s.days) 天") { query() }.disabled(busy)
      }
      if busy { ProgressView().controlSize(.small) }
      if !error.isEmpty { Text(error).foregroundStyle(LibraryColor.danger) }
      if !notice.isEmpty { Subtle(notice) }
      if let page {
        if page.items.isEmpty { Subtle("本页没有可见记录。") }
        ForEach(page.items) { item in
          Divider()
          HStack {
            VStack(alignment: .leading) {
              Text(item.category + " · " + item.operation)
              Subtle(dateText(item.time) + " · 账户 \(item.account) · " + label(item.status))
            }
            Spacer()
            Button("同一会话") { conversation = item.conversation }
            Button("查看详情") { fetch(item.id) }
          }.disabled(busy)
        }
        HStack {
          Button("回到首页") { query() }
          if let cursor = page.cursor { Button("下一页") { query(cursor) } }
        }.disabled(busy)
      }
    }
    .privacySensitive()
    .onChange(of: fields) { _,_ in clear() }
    .onChange(of: s.days) { _,_ in clear() }
    .onChange(of: s.monitorError) { _,_ in clear() }
    .onDisappear { clear() }
    .sheet(item: $detail) { item in
      VStack(alignment: .leading, spacing: 16) {
        HStack {
          Text("交互详情").libraryStyle(.section)
          Spacer()
          Button("导出这一条…") { export(item.id) }.disabled(busy)
          Button("关闭") { detail = nil }.keyboardShortcut(.cancelAction)
        }
        Subtle("以下为实际提交与返回的字段。涉及来源权限变化时，请重新查询。")
        TabView {
          ForEach(0..<4, id: \.self) { i in
            ScrollView {
              Text(verbatim: item.sections[i]).libraryStyle(.prose).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading).padding(16)
            }.tabItem { Text(["提交内容","可见结果与出处","模型尝试","任务与版本"][i]) }
          }
        }
        if !notice.isEmpty { Subtle(notice) }
      }.padding(22).frame(minWidth: 590, minHeight: 420).privacySensitive()
        .task { try? await Task.sleep(for: .seconds(60)); if !Task.isCancelled { detail = nil } }
    }
  }
  private func clear() {
    revision = UUID()
    page = nil
    detail = nil
    notice = ""
    error = ""
  }
  private func run<T: Decodable & Sendable & SendableMetatype>(_ type: T.Type, _ request: [String:Any], apply: @escaping (T) throws -> Void) {
    guard !busy, s.account != nil else { return }
    let key = revision, session = s.sessionID
    busy = true
    error = ""
    notice = ""
    Task { @MainActor in
      defer { busy = false }
      do {
        let reply = try await s.client.call(type, ["op":"intelligent", "query":request])
        guard session == s.sessionID, revision == key, s.tab == .activity else { return }
        try apply(reply)
      } catch let failure {
        guard session == s.sessionID, revision == key else { return }
        detail = nil
        page = nil
        if let e = failure as? LocalError, [401,403].contains(e.code) { s.fail(e) }
        else { error = (failure as? LocalError)?.text ?? "读取或保存失败，请重新查询。" }
      }
    }
  }
  private func query(_ cursor: String? = nil) {
    var req: [String:Any] = fields
    req["kind"] = "list"; req["version"] = 1; req["days"] = s.days
    if let cursor { req["cursor"] = cursor }
    run(ArchivePage.self, req) { reply in
      guard reply.version == 1 else { throw LocalError(code: 503, text: "档案接口版本不匹配。") }
      page = reply
    }
  }
  private func fetch(_ id: String) {
    run(ArchiveDetail.self, ["kind":"detail", "id":id, "version":1]) { value in
      if value.id == id { detail = value }
    }
  }
  private func export(_ id: String) {
    let panel = NSSavePanel()
    panel.allowedContentTypes = [.json]
    panel.nameFieldStringValue = "STL-" + id + ".json"
    panel.message = "仅导出选中交互，含研究原文与可见回答。请保存到受保护的本机目录。"
    guard panel.runModal() == .OK, let url = panel.url, detail?.id == id else { return }
    run(ArchiveDetail.self, ["kind":"export", "id":id, "version":1]) { value in
      guard value.id == id, detail?.id == id else { return }
      let body = value.body
      Task {
        do {
          try await Task.detached(priority: .utility) {
            let fd = Darwin.open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
            guard fd >= 0 else { throw CocoaError(.fileWriteFileExists) }
            let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            try handle.write(contentsOf: Data(body.utf8))
            try handle.close()
          }.value
          notice = "已导出选中交互。"
        } catch { notice = "未能保存，请换用未占用的文件名。" }
      }
    }
  }
}
