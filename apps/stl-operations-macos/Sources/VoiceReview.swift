import SwiftUI

private struct VoiceSample: Decodable {
  struct Basis: Decodable {
    let drafts: Int
    let block: String
    let fields: ReportFields
  }
  let basis: Basis?
  struct Fragment: Decodable {
    let number: Int
    let text: String
  }
  struct Draft: Decodable {
    struct Indication: Decodable {
      let speaker, verb, focus, comparison: String
      let negative, reaction: String?
      let disputed: Bool
    }
    let labels: [String:String]
    let fragments: [Indication]
    let limit: Int
    let statement, kind, speaker: String
    let differences, issues: [String]
  }
  let id, title, before, exact, after: String
  let pageTarget: ContextPage
  let index, total, recorded: Int
  let pending: Int?
  let fragments: [Fragment]
  let choices: [String:[String]]
  let labels, people: [String:String]
  let limit: Int?
  let saved: Bool
  let model, alternative: Draft?
  let scopeReport: [String]?
  var available: [Draft] { [model, alternative].compactMap { $0 } }
}

struct VoiceReview: View {
  @NativeState private var group = 0
  var body: some View {
    VStack(alignment:.leading, spacing:8) {
      Picker("核读材料", selection:$group) {
        Text("逐版抽样").tag(0)
        Text("明示姓名专项").tag(1)
        Text("同名异页对照").tag(2)
        Text("发言原句初评").tag(3)
      }.frame(maxWidth:360)
      VoicePassage(group:group).id(group)
    }
  }
}

private struct VoicePassage: View {
  let group: Int
  @EnvironmentObject var store: Store
  @NativeState private var sample: VoiceSample?
  @NativeState private var labels: [String:String] = [:]
  @NativeState private var limit = -2
  @NativeState private var checked = false
  @NativeState private var opened = Date()
  @NativeState private var busy = false
  @NativeState private var issue = ""
  @NativeState private var retry: Int?
  private let fields = ["voice","mode","polarity","attitude"]
  private let names = ["voice":"原发言者","mode":"表达方式","polarity":"原判断",
                       "attitude":"叙述者态度","limit":"限定片段","speaker":"姓名"]

  private func fetch(_ index: Int? = nil, saving: Bool = false) async {
    guard !busy, store.account != nil else { return }
    let session = store.sessionID
    var payload: [String:Any] = ["op":"researchDesk","voiceSample":true,"named":group==1,"paired":group==2]
    if group == 3 {
      payload = ["op":"researchDesk","voiceSample":true,"scopeReview":true]
    }
    if let index { payload["index"] = index }
    if saving {
      guard let sample, let index, !sample.saved, checked, sample.index == index else { return }
      var value: [String:Any] = ["id":sample.id,"limit":limit,"page":checked,
                                 "seconds":Date().timeIntervalSince(opened)]
      for key in fields { value[key] = labels[key] }
      value["speaker"] = labels["speaker"]
      if group == 3 && labels["speaker"] == "literal" {
        value["literal"] = labels["literal"]
      }
      payload["decision"] = value
    }
    busy = true
    defer { busy = false }
    do {
      let fresh = try await store.client.call(VoiceSample.self, payload)
      guard session == store.sessionID else { return }
      sample = fresh
      labels = fresh.labels
      limit = fresh.limit ?? -2
      checked = fresh.saved
      opened = Date()
      issue = ""
    } catch {
      guard session == store.sessionID else { return }
      sample = nil
      retry = index
      issue = (error as? LocalError)?.text ?? "原页或核读记录无法确认，请重新读取。"
    }
  }

  private func choice(_ key: String) -> Binding<String> {
    Binding(get: { labels[key] ?? "" }, set: { labels[key] = $0 })
  }

  private func validLiteral(_ item: VoiceSample) -> Bool {
    guard group == 3 && labels["speaker"] == "literal" else { return true }
    let word = labels["literal"] ?? ""
    return (2...48).contains(word.unicodeScalars.count) &&
      word == word.trimmingCharacters(in: .whitespacesAndNewlines) &&
      word.unicodeScalars.contains { CharacterSet.letters.contains($0) } &&
      item.exact.components(separatedBy: word).count == 2
  }

  var body: some View {
    VStack(alignment:.leading, spacing:10) {
      Text(group == 3 ? "先独立核对原句，再看规则是否找到了发言。个人初评仅存本机，不发布。"
           : "先独立核读原文，再对照机器草稿。初评仅存本机，不发布、不计入馆方判断。")
        .font(.callout).foregroundStyle(.secondary)
      if let r = sample {
        HStack {
          Button("上一处") { Task { await fetch(r.index - 1) } }.disabled(r.index == 0)
          Text("\(r.index + 1) / \(r.total)").monospacedDigit()
          Button("下一处") { Task { await fetch(r.index + 1) } }.disabled(r.index+1 == r.total)
          if let next = r.pending, next != r.index {
            Button("下一处未核") { Task { await fetch(next) } }
          }
          Text("已初评 \(r.recorded) 处").foregroundStyle(.secondary)
          Spacer()
          if let link = r.pageTarget.url {
            Link("《\(r.title)》 · 回读 PDF 第 \(r.pageTarget.page) 页", destination: link)
          }
        }
        ScrollView {
          VStack(alignment:.leading, spacing:10) {
            Text(r.before).foregroundStyle(.secondary)
            Text(r.exact).font(.title3)
            Text(r.after).foregroundStyle(.secondary)
            Divider()
            Text("请判断中间原句。叙述者没有明确表态时选未明。").font(.callout)
            ForEach(fields, id:\.self) { key in
              Picker(names[key] ?? key, selection: choice(key)) {
                Text("待判断").tag("")
                ForEach(r.choices[key] ?? [], id:\.self) { Text($0).tag($0) }
              }.frame(maxWidth:420)
            }.disabled(r.saved)
            Picker("明示姓名", selection:choice("speaker")) {
              Text("待判断").tag("")
              Text("未明示姓名").tag("0")
              if group == 3 { Text("填写原句明示的姓名").tag("literal") }
              Text(group == 3 ? "无法判断或不止一处" : "无法判断或名单未收录").tag("unresolved")
              ForEach(r.people.keys.sorted(), id:\.self) { key in
                Text(r.people[key] ?? "").tag(key)
              }
            }.frame(maxWidth:420).disabled(r.saved)
            if group == 3 && labels["speaker"] == "literal" {
              TextField("原句中唯一出现的人名原字", text:choice("literal"))
                .frame(maxWidth:420).disabled(r.saved)
              if !validLiteral(r) {
                Text("请填写原句中只出现一次的姓名，无法定位时可选无法判断。").foregroundStyle(.secondary)
              }
            }
            Picker("首处适用条件、范围或例外", selection:$limit) {
              Text("待判断").tag(-2)
              Text("无法判定").tag(-1)
              Text("没有明示").tag(0)
              ForEach(r.fragments, id:\.number) { part in
                Text("\(part.number) · \(part.text)").tag(part.number)
              }
            }.disabled(r.saved)
            HStack {
              Toggle("已回原页核对上下文", isOn:$checked)
              Spacer()
              Button(r.saved ? "个人初评已记录" : "记录初评并对照") {
                Task { await fetch(r.index, saving:true) }
              }.disabled(!checked || !validLiteral(r) || limit == -2 || (fields + ["speaker"]).contains { labels[$0,default:""].isEmpty })
            }.disabled(r.saved)
            if r.saved, let notes = r.scopeReport {
              Divider()
              Text("原文定位对照").font(.headline)
              ForEach(notes.indices, id: \.self) { i in Text(notes[i]).textSelection(.enabled) }
            }
            if let basis = r.basis {
              Divider()
              Text("共同出处 · 1 处原文，\(basis.drafts) 条待核释义").font(.headline)
              Text("「\(basis.fields.speaker)」 · 「\(basis.fields.reporting)」 · 「\(basis.fields.proposition)」")
              Text("同一处材料只计一次。两份机器回复即使相同，也需要独立核对。")
                .foregroundStyle(.secondary)
            }
            ForEach(r.available.indices, id:\.self) { number in
              let draft = r.available[number]
              Divider()
              Text((group == 2 ? (number == 0 ? "编号输入" : "原名输入") : "机器草稿") +
                   " · \(draft.kind)").font(.headline)
              Text(draft.statement)
              Text(([draft.speaker] + fields.compactMap { draft.labels[$0] }).joined(separator:" · ") +
                   (draft.limit == 0 ? " · 未选限定" : " · 限定片段 \(draft.limit)"))
              Text(draft.differences.isEmpty ? "所核字段一致，释义仍待考证。" :
                   "需复读的字段为 " + draft.differences.compactMap { names[$0] }.joined(separator:"、"))
                .foregroundStyle(.secondary)
              ForEach(draft.issues, id:\.self) { reason in
                Text(reason).font(.callout).foregroundStyle(.secondary)
              }
              ForEach(draft.fragments.indices, id:\.self) { i in
                let hint = draft.fragments[i]
                Text(hint.disputed ? "发言范围有疑点，需回原页复核" : "原文用语线索").font(.headline)
                if hint.comparison == "omitted" {
                  Text("原文有姓名紧接发言动词，模型未选。请核对这句话说的是谁的判断。")
                } else if hint.comparison == "different" {
                  Text("原文句式提示的姓名与机器所选不同。")
                } else if hint.comparison == "multiple" {
                  Text("同句有多处发言线索，需分别核实。")
                }
                Text("「\(hint.speaker)」 · 「\(hint.verb)」 · 「\(hint.focus)」")
                if let value = hint.negative { Text("否定字样「\(value)」") }
                if let value = hint.reaction { Text("随后回应「\(value)」") }
              }
            }
            if r.saved && r.available.isEmpty {
              Text("这一处还没有可核对的机器回执。").foregroundStyle(.secondary)
            }
          }.frame(maxWidth:.infinity, alignment:.leading).textSelection(.enabled)
        }.id(r.id)
      } else if !issue.isEmpty {
        Text(issue).foregroundStyle(.orange)
        Button("重新读取") { Task { await fetch(retry) } }
      }
      if busy { ProgressView().controlSize(.small) }
    }.disabled(busy).task { await fetch() }
  }
}
