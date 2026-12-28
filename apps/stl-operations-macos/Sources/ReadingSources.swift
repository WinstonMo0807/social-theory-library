import SwiftUI

private struct EvidencePacket: Decodable {
  struct Range: Decodable {
    struct Impact: Decodable {
      let own, related, literal, recheck, page: Int
    }
    let start, end: Int
    let label: String
    let impact: Impact
  }
  struct Record: Decodable, Identifiable {
    let id, exact, url, printed: String
    let physical, start, end, uses: Int
    let ranges: [Range]
  }
  let records: [Record]
  let blanks: Int
  let reviewRequired: Bool
}

struct ReadingSources: View {
  @EnvironmentObject var store: Store
  let focus: PassageSelection
  let origin: String
  @NativeState private var pending = false
  @NativeState private var error = ""
  @NativeState private var packet: EvidencePacket?

  private func check() async {
    guard store.account != nil, !pending else { return }
    let session = store.sessionID
    pending = true
    error = ""
    packet = nil
    defer { pending = false }
    do {
      let result = try await store.client.call(EvidencePacket.self, [
        "op":"researchDesk", "proofSheet":true, "edition":focus.edition, "origin":origin,
        "stamp":focus.stamp, "revision":focus.revision
      ])
      guard store.sessionID == session, !Task.isCancelled else { return }
      guard result.reviewRequired, !result.records.isEmpty, result.records.allSatisfy({
        guard let url = URL(string: $0.url) else { return false }
        return isLibraryCitation(url) && $0.physical > 0 && $0.uses > 0 && $0.ranges.allSatisfy { span in
          let v = span.impact
          return v.own >= 0 && v.related >= 0 && v.literal > 0 && v.own + v.related == v.literal &&
            v.literal <= v.recheck && v.recheck <= v.page
        }
      }) else {
        error = "未能确认原文出处。"
        return
      }
      packet = result
    } catch let failure {
      guard store.sessionID == session else { return }
      error = (failure as? LocalError)?.text ?? "请重新查询当前文献、修订与出处。"
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 7) {
      HStack {
        Button(packet == nil ? "核对出处与引用范围" : "重新核对出处") {
          Task { await check() }
        }.disabled(pending)
        if pending { ProgressView().controlSize(.small) }
      }
      if !error.isEmpty { Text(error).foregroundStyle(.red) }
      if let value = packet {
        Text("机器整理，待核。各段按书中位置列出。引用数仅计本版同一批草稿，不能证明观点相同。")
          .font(.callout).foregroundStyle(.secondary)
        ForEach(value.records) { record in
          HStack {
            if let url = URL(string: record.url), isLibraryCitation(url) {
              Link("PDF \(record.physical) · 打开出处", destination: url)
            }
            if !record.printed.isEmpty { Text("印刷页 \(record.printed)") }
            Text("本版 \(record.uses) 条草稿引用").foregroundStyle(.secondary)
          }
          Text(record.exact).textSelection(.enabled)
          ForEach(record.ranges.indices, id: \.self) { i in
            let span = record.ranges[i]
            Text("\(span.label) · 页内字符 [\(span.start), \(span.end))")
              .font(.caption).monospacedDigit().foregroundStyle(.secondary)
            let v = span.impact
            DisclosureGroup("勘误影响预览 · \(v.literal) 条草稿用到这段文字") {
              VStack(alignment: .leading, spacing: 4) {
                Text("直接使用 \(v.own) 条，仅经关联发言使用 \(v.related) 条。")
                Text("若相关定位失效，合计复查 \(v.recheck) 条。整页撤回时合计复查 \(v.page) 条。")
                Text("仅统计同一批可见草稿，各范围可能重合。尚未修改原文或稿件。")
              }.font(.caption).foregroundStyle(.secondary)
            }.font(.callout)
          }
        }
        if value.blanks > 0 {
          Text("另有 \(value.blanks) 处空白从原页核对。跨页语句是否连贯仍需判断。")
            .font(.caption)
        }
      }
    }
  }
}
