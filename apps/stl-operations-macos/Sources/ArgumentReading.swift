import SwiftUI

struct PassageSelection: Decodable {
  let edition, revision, checksum, stamp: String
  let page, start, end: Int
  var payload: [String:Any] {
    ["edition":edition, "revision":revision, "checksum":checksum, "stamp":stamp,
     "page":page, "start":start, "end":end]
  }
}

private struct ReadingPacket: Decodable {
  struct Piece: Decodable, Identifiable {
    let id, kind, text: String
    let start, end: Int
    let target: ContextPage
    let printed, section: String?
    let forms, signals: [String]?
  }
  let local, related: [Piece]
  struct SectionJump: Decodable {
    let label: String
    let first, count: Int
  }
  let sections: [SectionJump]
  let stamp: String
  let masked: Bool
  let words: [String]
  let blank: [Int]
  let total, offset: Int
}

struct ArgumentReading: View {
  let seed: [String:Any]
  let title: String
  @EnvironmentObject var store: Store
  @NativeState private var presented = false

  var body: some View {
    Button(seed["index"] == nil ? "补读前后页与书内论述" : "补读前后页") { presented = true }
      .sheet(isPresented:$presented) {
        ArgumentSheet(seed:seed, title:title).environmentObject(store).id(store.sessionID)
      }
  }
}

private struct SelectionUses: Decodable {
  struct Draft: Decodable, Identifiable {
    struct Quotation: Decodable, Identifiable {
      struct Fragment: Decodable, Identifiable {
        let id, text: String
        let start, end: Int
        let target: ContextPage
      }
      let id, role, relation: String
      let pieces: [Fragment]
    }
    let id, question, statement, scope: String
    let evidence: [Quotation]
  }
  let selection: String
  let drafts: [Draft]
  let publication: Bool
  let academicAcceptance: Bool?
}

private struct SelectionUsesSheet: View {
  let seed: [String:Any]
  @EnvironmentObject var store: Store
  @Environment(\.dismiss) private var dismiss
  @NativeState private var result: SelectionUses?
  @NativeState private var issue = ""
  @NativeState private var busy = false

  private func load() async {
    guard !busy, store.account != nil, seed["index"] == nil else { return }
    let session = store.sessionID
    busy = true
    defer { busy = false }
    result = nil
    issue = ""
    do {
      let response = try await store.client.call(SelectionUses.self,
        ["op":"researchDesk", "selectionUses":seed])
      guard !Task.isCancelled, session == store.sessionID else { return }
      guard !response.publication, response.academicAcceptance == nil else {
        issue = "工作稿状态有变化，请重新打开原文。"
        return
      }
      result = response
    } catch {
      guard !Task.isCancelled, session == store.sessionID else { return }
      issue = (error as? LocalError)?.text ?? "无法核对出处，请重新打开原文。"
    }
  }

  private func draft(_ item: SelectionUses.Draft) -> some View {
    VStack(alignment:.leading, spacing:8) {
      Text(item.question).font(.headline)
      Text("机器释义　" + item.statement)
      Text("适用范围　" + item.scope).foregroundStyle(.secondary)
      ForEach(item.evidence) { quote in
        VStack(alignment:.leading, spacing:6) {
          Text(quote.relation + " · " + quote.role).font(.subheadline.weight(.semibold))
          ForEach(quote.pieces) { piece in
            HStack {
              if let url = piece.target.url {
                Link("回读 PDF 第 \(piece.target.page) 页", destination:url)
              }
              Text("字符 [\(piece.start), \(piece.end))").monospacedDigit()
            }.font(.caption)
            Text(piece.text).lineSpacing(4)
          }
        }.padding(.leading,12)
      }
      Divider().padding(.vertical,6)
    }.textSelection(.enabled).frame(maxWidth:.infinity,alignment:.leading)
  }

  var body: some View {
    VStack(alignment:.leading,spacing:12) {
      HStack {
        Text("本处引据").font(.headline)
        Spacer()
        if busy { ProgressView().controlSize(.small) }
        Button("返回原处") { dismiss() }.keyboardShortcut(.cancelAction)
      }
      Text("按原书位置查找。机器稿的释义、发言归属和证据用途均待核。")
        .foregroundStyle(.secondary)
      if let result {
        if result.drafts.isEmpty {
          Text("当前可用的机器稿没有直接引用这处文字。")
        } else {
          Text("共 \(result.drafts.count) 份机器稿").font(.callout)
          ScrollView {
            LazyVStack(alignment:.leading,spacing:10) {
              ForEach(result.drafts) { entry in draft(entry) }
            }
          }
        }
      } else if !issue.isEmpty {
        Text(issue).foregroundStyle(.orange)
        Button("重新核对") { Task { await load() } }.disabled(busy)
      }
      Spacer(minLength:0)
    }.padding(20).frame(minWidth:620,idealWidth:730,minHeight:380,idealHeight:550)
      .task { await load() }
  }
}

private struct ArgumentSheet: View {
  let seed: [String:Any]
  let title: String
  @EnvironmentObject var store: Store
  @Environment(\.dismiss) private var dismiss
  @NativeState private var result: ReadingPacket?
  @NativeState private var related = false
  @NativeState private var showUses = false
  @NativeState private var word = ""
  @NativeState private var cue = "any"
  @NativeState private var appliedWord = ""
  @NativeState private var appliedCue = "any"
  @NativeState private var busy = false
  @NativeState private var issue = ""
  private var changed: Bool { word != appliedWord || cue != appliedCue }

  private func lookup(_ offset: Int = 0) async {
    guard !busy, store.account != nil else { return }
    if !word.isEmpty, let result, !result.local.contains(where: { $0.kind=="focus" && $0.text.contains(word) }) {
      issue = "请从原命中中逐字摘取要查的词。"
      return
    }
    let session = store.sessionID
    busy = true
    defer { busy = false }
    do {
      let value = try await store.client.call(ReadingPacket.self,
        ["op":"researchDesk", "supplement":seed, "word":word, "cue":cue,
         "stamp":result?.stamp ?? "", "offset":offset])
      guard session == store.sessionID else { return }
      result = value
      appliedWord = word
      appliedCue = cue
      issue = ""
    } catch {
      guard session == store.sessionID else { return }
      issue = (error as? LocalError)?.text ?? "无法核对原文。请重新打开。"
      result = nil
    }
  }

  private func excerpt(_ piece: ReadingPacket.Piece) -> some View {
    VStack(alignment:.leading, spacing:7) {
      HStack {
        Text(["focus":"原命中","before":"前文","after":"后文"][piece.kind] ?? "同书补读")
          .font(.headline)
        if let link = piece.target.url {
          Link("回读 PDF 第 \(piece.target.page) 页", destination:link)
        }
        if let printed = piece.printed, !printed.isEmpty { Text("印刷页 \(printed)") }
        Spacer()
        Text("字符 [\(piece.start), \(piece.end))").monospacedDigit()
      }.font(.caption)
      if let section = piece.section {
        Text(section).font(.caption).foregroundStyle(.secondary)
      }
      if let forms = piece.forms, let signals = piece.signals {
        Text((forms + signals).joined(separator:" · ")).font(.callout).foregroundStyle(.secondary)
      }
      Text(piece.text).lineSpacing(5).textSelection(.enabled)
        .foregroundStyle(piece.kind == "focus" || piece.kind == "related" ? .primary : .secondary)
      Divider()
    }.frame(maxWidth:.infinity, alignment:.leading)
  }

  private func controls(_ packet: ReadingPacket) -> some View {
    VStack(alignment:.leading, spacing:8) {
      Text(packet.words.isEmpty ? "本处没有所指明确的已核词形。请从原命中摘取原词。" :
           "留空时沿已核词形回查 · " + packet.words.joined(separator:"、"))
        .foregroundStyle(.secondary).textSelection(.enabled)
      HStack {
        TextField("从原命中摘取原词，不扩展异名", text:$word).onSubmit { Task { await lookup() } }
        Picker("线索", selection:$cue) {
          Text("全部").tag("any")
          Text("定义").tag("definition")
          Text("限定或例外").tag("condition")
          Text("异议或反例").tag("objection")
          Text("修正").tag("revision")
          Text("注释").tag("note")
          Text("否定").tag("negation")
          Text("引语或转述").tag("reported")
          Text("方法或材料").tag("method")
        }.frame(width:160)
        Button("查本书") { Task { await lookup() } }.disabled(word.unicodeScalars.count > 160)
      }
      HStack {
        Text(changed ? "筛选尚未应用" : "共 \(packet.total) 处 · 按原书顺序")
        if packet.sections.count > 1 {
          Menu("按分节跳到所在批次") {
            ForEach(packet.sections, id:\.first) { item in
              Button("第 \(item.first+1) 处起 · \(item.label) · \(item.count) 处") {
                Task { await lookup(item.first / 6 * 6) }
              }
            }
          }.disabled(changed).fixedSize()
        }
        Spacer()
        if packet.total > 0 {
          Text("\(packet.offset + 1)–\(packet.offset + packet.related.count)").monospacedDigit()
        }
        Button("上一批") { Task { await lookup(max(0,packet.offset - 6)) } }
          .disabled(changed || packet.offset==0)
        Button("下一批") { Task { await lookup(packet.offset + packet.related.count) } }
          .disabled(changed || packet.offset + packet.related.count >= packet.total)
      }
      Text("仅列同句出现词形和线索的其他位置。是否在限定或反驳原判断，需回原书核对。")
        .font(.caption).foregroundStyle(.secondary)
    }
  }

  var body: some View {
    VStack(alignment:.leading, spacing:12) {
      HStack {
        Text(title).lineLimit(2).font(.headline)
        Spacer()
        if busy { ProgressView().controlSize(.small) }
        Button("返回") { dismiss() }.keyboardShortcut(.cancelAction)
      }
      if !issue.isEmpty { Text(issue).foregroundStyle(.orange) }
      if let packet = result {
        if !packet.masked {
          HStack {
            Picker("补读范围",selection:$related) {
              Text("原处与前后页").tag(false)
              Text("本书其他论述").tag(true)
            }.pickerStyle(.segmented).frame(width:300)
            if !related && seed["index"] == nil {
              Button("查本处引据") { showUses = true }.disabled(busy)
                .sheet(isPresented:$showUses) {
                  SelectionUsesSheet(seed:seed).environmentObject(store).id(store.sessionID)
                }
            }
          }
        }
        if related && !packet.masked {
          controls(packet).disabled(busy)
        } else {
          Text("只把原命中计作检索结果。邻页另列，页眉、脚注与正文的衔接待核。")
            .font(.callout).foregroundStyle(.secondary)
          if !packet.blank.isEmpty {
            Text("相邻页无可读文字，已停止延伸 · PDF " + packet.blank.map(String.init).joined(separator:"、"))
          }
        }
        ScrollView {
          VStack(alignment:.leading, spacing:12) {
            ForEach(related && !packet.masked ? packet.related : packet.local) { piece in
              excerpt(piece)
            }
          }
        }.id("\(related)-\(packet.stamp)-\(packet.offset)")
      } else if !busy {
        Button("重新核对原文") { word = ""; cue = "any"; related = false; Task { await lookup() } }
      }
    }.padding(20).frame(minWidth:670,idealWidth:800,minHeight:450,idealHeight:610)
      .task { await lookup() }
  }
}
