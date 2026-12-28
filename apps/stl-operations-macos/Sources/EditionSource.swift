import SwiftUI

private struct EditionTarget: Decodable, Identifiable {
  let id, kb, level, label: String
  let count: Int

  var title: String {
    let access = level == "public" ? "公开" : "登录可读"
    return "\(label) · \(access) · \(count) 段"
  }
}

struct EditionWorkspace: View {
  @EnvironmentObject var store: Store
  @NativeState private var options: [EditionTarget] = []
  @NativeState private var selection = ""
  @NativeState private var issue = ""
  @NativeState private var jump = UUID()

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      if let book = options.first(where: { $0.id == selection }) {
        HStack {
          Picker("核对版本", selection: $selection) {
            ForEach(options) { row in Text(row.title).tag(row.id) }
          }
          Button("回到这份文档") { jump = UUID() }
        }
        EditionSourceBar(document: selection, count: book.count).id(selection)
        LocalConsole(section: "edition", knowledgeID: book.kb, documentID: book.id, jump: jump)
      } else if !issue.isEmpty {
        Text(issue).foregroundStyle(.secondary)
      } else {
        ProgressView("核对已导入的可用版本…")
      }
    }.task {
      let session = store.sessionID
      do {
        let list = try await store.client.call([EditionTarget].self, ["op":"editionCatalog"])
        guard session == store.sessionID, !Task.isCancelled else { return }
        guard let first = list.first, list.allSatisfy({ item in
          item.count > 0 && ["public","registered"].contains(item.level) &&
            nativeConsoleRoute("edition", knowledgeID: item.kb, documentID: item.id) != nil
        }) else { issue = "没有可核对的版本。"; return }
        selection = first.id
        options = list
      } catch {
        guard session == store.sessionID else { return }
        issue = "版本清单暂不可用。请检查权限和编纂状态后刷新。"
      }
    }
  }
}

private struct ImportedPassage: Decodable, Equatable {
  let number, physical, start, end: Int
  let label, title, quote, url: String

  var page: String {
    label.isEmpty ? "PDF 第 \(physical) 页" : "PDF 第 \(physical) 页 · 印刷页 \(label)"
  }
}

// The number refers to the verified original import. No data or script
// bridge is attached to the web view. Check again when the user opens Reader.
struct EditionSourceBar: View {
  let document: String
  let count: Int
  @EnvironmentObject var store: Store
  @NativeState private var input = ""
  @NativeState private var result: ImportedPassage?
  @NativeState private var issue = ""
  @NativeState private var pending = false
  @NativeState private var visible = false

  private var number: Int? {
    guard let n = Int(input), n > 0, n <= count, String(n) == input else { return nil }
    return n
  }

  private func lookup(open: Bool) async {
    guard !pending, let n = number, store.account != nil else { return }
    let session = store.sessionID
    let expected = result
    pending = true
    issue = ""
    defer { pending = false }
    do {
      let record = try await store.client.call(ImportedPassage.self,
        ["op":"editionSource","document":document,"number":n])
      guard visible, store.sessionID == session, n == number, !Task.isCancelled else { return }
      guard record.number == n, let url = URL(string: record.url), isLibraryCitation(url),
            record.physical > 0, record.end > record.start, record.start >= 0,
            !record.quote.isEmpty, !open || expected == record else {
        result = nil
        issue = "原文或链接已变化，请重新核对。"
        return
      }
      result = record
      if open && !NSWorkspace.shared.open(url) { issue = "未能打开阅读器。" }
    } catch {
      guard store.sessionID == session else { return }
      result = nil
      issue = (error as? LocalError)?.text ?? "当前无法确认出处。请检查登录、版本和本机编纂状态。"
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack {
        Text("所选版本的导入段号")
        TextField("1–\(count)", text: $input)
          .frame(width: 82)
          .onSubmit { Task { await lookup(open: false) } }
          .onChange(of: input) { _, _ in result = nil; issue = "" }
        Button("核对原文") { Task { await lookup(open: false) } }.disabled(number == nil)
        if pending { ProgressView().controlSize(.small) }
        if let r = result, r.number == number {
          Text(r.page).font(.callout).monospacedDigit()
          Spacer()
          Button("打开原页") { Task { await lookup(open: true) } }
        }
      }.disabled(pending)
      if !issue.isEmpty { Text(issue).foregroundStyle(.red) }
      if let r = result, r.number == number {
        Text("《\(r.title)》 · 页内字符 [\(r.start), \(r.end))").font(.caption)
        ScrollView { Text(r.quote).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
          .frame(maxHeight: 74)
      } else if issue.isEmpty {
        Text("请在下方分段视图核对文字。段号跟随上方版本选择，在控制台另开文档或编辑分段后请先返回原文档。")
          .font(.caption).foregroundStyle(.secondary)
      }
    }.onAppear { visible = true }.onDisappear { visible = false }
  }
}
