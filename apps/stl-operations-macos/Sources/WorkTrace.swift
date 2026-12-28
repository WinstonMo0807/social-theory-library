import SwiftUI

private struct TraceResult: Decodable {
  struct Edition: Decodable, Identifiable {
    let id: String
    let edition, pages, exact, spacing, labels, suggestions: Int
    let caption, imprint, credits: String
    let checkedMapping: Bool
  }
  struct Hit: Decodable, Identifiable {
    struct Piece: Decodable, Identifiable {
      let id, printed, exact, before, after, currentSource, suggested: String
      let start, end: Int
      let target: ContextPage
    }
    let id, kind: String
    let edition: Int
    let pieces: [Piece]
  }
  let id, title, context, quote, printed, stamp: String
  let stats: [Edition]
  let results: [Hit]
  let total, offset: Int
  let more, publication: Bool
  let citationVerified: Bool?
}

struct WorkTrace: View {
  let seed: WorkTraceSeed
  let source: String
  @EnvironmentObject var store: Store
  @NativeState private var presented = false

  var body: some View {
    Button("到所提作品核对原字和页码") { presented = true }
      .sheet(isPresented:$presented) {
        WorkTraceSheet(seed:seed, source:source).environmentObject(store).id(store.sessionID)
      }
  }
}

private struct WorkTraceSheet: View {
  let seed: WorkTraceSeed
  let source: String
  @EnvironmentObject var store: Store
  @Environment(\.dismiss) private var dismiss
  @NativeState private var result: TraceResult?
  @NativeState private var busy = false
  @NativeState private var issue = ""
  @NativeState private var offsets = [0]
  @NativeState private var stamp: String?

  private func load(_ trail: [Int]) async {
    guard !busy, let offset = trail.last, store.account != nil else { return }
    let session = store.sessionID
    busy = true
    result = nil
    issue = ""
    defer { busy = false }
    do {
      var payload: [String:Any] = ["op":"researchDesk", "workTrace":seed.payload, "offset":offset]
      if let stamp { payload["stamp"] = stamp }
      let value = try await store.client.call(TraceResult.self, payload)
      guard !Task.isCancelled, session == store.sessionID else { return }
      guard value.id == seed.id, !value.publication, value.citationVerified == nil,
            !value.stamp.isEmpty, stamp == nil || value.stamp == stamp,
            value.offset == offset, !value.stats.isEmpty,
            value.more == (offset + value.results.count < value.total) else {
        issue = "核对结果已变动，请从原页重新进入。"
        return
      }
      stamp = value.stamp
      result = value
      offsets = trail
    } catch {
      guard !Task.isCancelled, session == store.sessionID else { return }
      issue = (error as? LocalError)?.text ?? "无法核对这次选书、阅读权限或原页。"
    }
  }

  private func hitRow(_ hit: TraceResult.Hit) -> some View {
    VStack(alignment:.leading, spacing:6) {
      let kind = ["label":"仅修订页标签相同", "suggestion":"待核页号线索", "exact":"逐字相同",
                  "spacing":"忽略空白后相同"][hit.kind] ?? "待核"
      Text("馆藏版 \(hit.edition) · \(kind)").font(.headline)
      ForEach(hit.pieces) { piece in
        if let url = piece.target.url {
          let label = piece.printed.isEmpty ? "" : " · 修订页标签 \(piece.printed)"
          Link("回读 PDF 第 \(piece.target.page) 页" + label, destination:url)
        }
        if !piece.suggested.isEmpty {
          Text("正文修订无页标签。当前\(piece.currentSource)给出 \(piece.suggested)，请核对原页。")
            .foregroundStyle(.secondary)
        } else if !piece.currentSource.isEmpty {
          Text("当前页码表同值，来源为 \(piece.currentSource)。").font(.caption)
        }
        if hit.kind == "exact" || hit.kind == "spacing" {
          Text(piece.before).foregroundStyle(.secondary)
          Text(piece.exact).bold()
          Text(piece.after).foregroundStyle(.secondary)
          Text("页内字符 [\(piece.start), \(piece.end))").font(.caption).monospacedDigit()
        }
      }
      Divider()
    }.textSelection(.enabled)
  }

  @ViewBuilder private func report(_ value: TraceResult) -> some View {
    Text(source).font(.subheadline).foregroundStyle(.secondary)
    Text(value.context).textSelection(.enabled)
    if !value.quote.isEmpty { Text("邻近引号内的文字　" + value.quote).textSelection(.enabled) }
    if !value.printed.isEmpty { Text("邻近页码　" + value.printed).textSelection(.enabled) }
    Divider()
    Text("核对《\(value.title)》").font(.headline)
    Text("请核读引号和页码实际指向哪本书。馆藏版可能与原作者使用的版本不同，页标签仍需回到 PDF 核对。")
      .foregroundStyle(.secondary)
    ForEach(value.stats) { item in
      VStack(alignment:.leading, spacing:3) {
        Text("馆藏版 \(item.edition) · \(item.caption) · PDF 共 \(item.pages) 页")
        if !item.credits.isEmpty { Text(item.credits).foregroundStyle(.secondary) }
        if !value.quote.isEmpty {
          Text("逐字相同 \(item.exact) 处 · 仅空白不同 \(item.spacing) 处")
        }
        if !value.printed.isEmpty {
          Text("修订页标签相同 \(item.labels) 处，页码范围只查两端")
          Text(item.checkedMapping ? "另有待核页号 \(item.suggestions) 处" : "本次未查当前页码表")
        }
      }.font(.callout)
    }
    if value.total == 0 {
      Text("本次未找到对应位置。还可查其他译本、不同措辞或原书注释。")
    }
    ForEach(value.results) { hit in hitRow(hit) }
  }

  var body: some View {
    VStack(alignment:.leading, spacing:12) {
      HStack {
        Text("跨书核对 · 待查出处").font(.title3)
        Spacer()
        Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
      }
      if busy { ProgressView("正在核对来源和馆藏版本") }
      if !issue.isEmpty {
        Text(issue).foregroundStyle(.red)
        Button("从头重查") {
          stamp = nil
          offsets = [0]
          Task { await load([0]) }
        }.disabled(busy)
      }
      if let value = result {
        ScrollView {
          LazyVStack(alignment:.leading, spacing:10) { report(value) }
            .frame(maxWidth:.infinity,alignment:.leading)
        }.id(value.offset)
        if value.more || offsets.count > 1 {
          HStack {
            Button("上一批") { Task { await load(Array(offsets.dropLast())) } }.disabled(offsets.count == 1 || busy)
            Text("共 \(value.total) 处").monospacedDigit()
            Button("下一批") { Task { await load(offsets + [value.offset + value.results.count]) } }
              .disabled(!value.more || busy)
          }
        }
      }
      Spacer(minLength:0)
    }.padding(20).frame(minWidth:620,idealWidth:740,minHeight:400,idealHeight:570)
      .task { await load([0]) }
  }
}
