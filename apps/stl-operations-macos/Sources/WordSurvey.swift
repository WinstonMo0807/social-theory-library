import SwiftUI

struct SurveyPage: Decodable {
  struct Result: Decodable, Identifiable {
    let id: String
    let pages, blank, crossing, total, reviewed: Int
    let variants: [Int]
    let grades: [String:Int]
    var needsOriginal: Bool { total == 0 && blank > 0 }
  }
  struct Hit: Decodable, Identifiable {
    struct Part: Decodable, Identifiable {
      let id, label, before, exact, after: String
      let start, end: Int
      let target: ContextPage
    }
    let id, proof, grade, reason: String
    let num, form, version: Int
    let parts: [Part]
  }
  let done: [Result]
  let hits: [Hit]
  let seal: String
  let total, limit: Int

  var gapNotice: String? {
    let missing = done.filter { $0.needsOriginal }
    guard !missing.isEmpty else { return nil }
    let absent = done.filter { $0.total == 0 }.count
    let pages = missing.reduce(0) { $0 + $1.blank }
    return "已查版本中有 \(absent) 版未命中，其中 \(missing.count) 版共 \(pages) 页无可检索文字，需核原图。"
  }

  func valid(books: Set<String>, forms: Int, edition: String, offset: Int) -> Bool {
    guard total == books.count, done.count <= total, limit == 8,
          Set(done.map(\.id)).count == done.count, seal.count == 64,
          done.allSatisfy({ v in
            books.contains(v.id) && v.pages >= v.blank && v.blank >= 0 && v.total >= v.reviewed
              && v.reviewed >= 0 && v.crossing >= 0 && v.crossing <= v.total && v.variants.count == forms
              && v.variants.allSatisfy({ $0 >= 0 }) && v.variants.reduce(0,+) == v.total
              && v.grades.values.reduce(0,+) == v.reviewed
          }) else { return false }
    if edition.isEmpty { return hits.isEmpty }
    guard let row = done.first(where: { $0.id == edition }), offset >= 0, offset < row.total,
          offset % limit == 0, hits.count == min(limit, row.total - offset) else { return false }
    return hits.enumerated().allSatisfy { index, h in
      h.num == index + offset && h.form >= 0 && h.form < forms && !h.parts.isEmpty
        && h.parts.allSatisfy { $0.target.url != nil && $0.start >= 0 && $0.end > $0.start
          && $0.exact.unicodeScalars.count == $0.end - $0.start }
    }
  }
}

private struct SurveyChoice: Identifiable {
  let id, label: String
  let reasons: [(String,String)]
  static let all = [
    Self(id:"direct", label:"直接", reasons:[("definition","定义"),("argument","论证"),("evidence","材料")]),
    Self(id:"indirect", label:"间接", reasons:[("context","语境"),("comparison","比较"),("reference","引述")]),
    Self(id:"exclude", label:"排除", reasons:[("different_sense","异义"),("incidental","偶见"),("different_object","对象不同")]),
    Self(id:"open", label:"待核", reasons:[("attribution","发言者"),("scope","适用范围"),("source","出处")])
  ]
}

struct WordSurvey: View {
  @EnvironmentObject var store: Store
  @Environment(\.dismiss) private var dismiss
  let titles: [String:String]
  let seed: String
  @NativeState private var question = ""
  @NativeState private var input = ""
  @NativeState private var compact = false
  @NativeState private var state: SurveyPage?
  @NativeState private var running = false
  @NativeState private var busy = false
  @NativeState private var failure = ""
  @NativeState private var current = ""
  @NativeState private var offset = 0
  @NativeState private var visible = false
  private var forms: [String] {
    input.components(separatedBy: .newlines).filter { !$0.trimmingCharacters(in:.whitespaces).isEmpty }
  }

  private func request(_ action: String, _ edition: String = "", _ cursor: Int = 0,
                       decision: [String:Any]? = nil, continuous: Bool = false) async {
    guard !busy, visible, store.account != nil else { return }
    let session = store.sessionID
    let terms = forms
    let books = Set(titles.keys)
    var data: [String:Any] = ["mode":action, "editions":books.sorted(), "question":question,
                              "terms":terms, "spacing":compact ? "ignore_space" : "exact"]
    if action != "status" {
      guard let value = state else { return }
      data["seal"] = value.seal
    }
    if !edition.isEmpty { data["edition"] = edition; data["cursor"] = cursor }
    if let decision { data["decision"] = decision }
    busy = true
    running = continuous
    failure = ""
    defer { running = false; busy = false }
    repeat {
      do {
        let result = try await store.client.call(SurveyPage.self, ["op":"researchDesk","survey":data])
        guard visible, session == store.sessionID, !Task.isCancelled else { return }
        guard result.valid(books:books, forms:terms.count, edition:edition, offset:cursor),
              action == "status" || result.seal == state?.seal,
              action != "step" || result.done.count > (state?.done.count ?? 0) else {
          throw LocalError(code:409, text:"排查回执与本次范围不一致。")
        }
        current = edition
        offset = cursor
        state = result
        if !running || result.done.count == result.total { return }
        try await Task.sleep(for:.milliseconds(450))
      } catch {
        guard session == store.sessionID, visible else { return }
        state = nil
        current = ""
        failure = ((error as? LocalError)?.text ?? "排查已暂停。") + " 请核对版本、词形与资源，重新读取进度。"
        return
      }
    } while running && visible && session == store.sessionID && !Task.isCancelled
  }

  private func choice(_ hit: SurveyPage.Hit) -> String {
    if let c = SurveyChoice.all.first(where:{ $0.id == hit.grade }),
       let reason = c.reasons.first(where:{ $0.0 == hit.reason }) {
      return "\(c.label) · \(reason.1) · 第 \(hit.version) 次"
    }
    return "记下本处判断"
  }

  private func passage(_ hit: SurveyPage.Hit) -> some View {
    VStack(alignment:.leading, spacing:7) {
      HStack {
        Text("第 \(hit.num+1) 处 · \(forms[hit.form])").font(.headline).lineLimit(2)
        Spacer()
        Menu(choice(hit)) {
          ForEach(SurveyChoice.all) { c in
            Menu(c.label) {
              ForEach(c.reasons.indices, id:\.self) { i in
                Button("记为\(c.label) · \(c.reasons[i].1)") {
                  Task { await request("save",current,offset,decision:[
                    "version":hit.version, "id":hit.id, "grade":c.id, "reason":c.reasons[i].0]) }
                }
              }
            }
          }
        }.fixedSize()
      }
      ForEach(hit.parts) { piece in
        HStack {
          if let link = piece.target.url {
            Link("PDF 第 \(piece.target.page) 页", destination:link)
          }
          if !piece.label.isEmpty { Text("印刷页 \(piece.label)") }
          Text("字符 [\(piece.start), \(piece.end))").foregroundStyle(.secondary)
        }.font(.caption)
        (Text(verbatim:piece.before) + Text(verbatim:piece.exact).bold().foregroundColor(.accentColor)
          + Text(verbatim:piece.after)).textSelection(.enabled).fixedSize(horizontal:false,vertical:true)
      }
      Divider()
    }
  }

  @ViewBuilder private func results(_ value: SurveyPage) -> some View {
    let count = value.done.reduce(0) { $0 + $1.total }
    let blank = value.done.reduce(0) { $0 + $1.blank }
    HStack {
      Text("已查 \(value.done.count)/\(value.total) 版 · 词形命中 \(count) 次 · 无文字 \(blank) 页")
      Spacer()
      if running {
        Button("本版后暂停") { running = false }
      } else if value.done.count < value.total {
        Button("查下一版") { Task { await request("step") } }.disabled(busy)
        Button("依次查完") { Task { await request("step",continuous:true) } }.disabled(busy)
      }
      if busy { ProgressView().controlSize(.small) }
    }
    if let notice = value.gapNotice {
      Label(notice, systemImage:"doc.text.magnifyingglass").font(.callout)
        .fixedSize(horizontal:false, vertical:true)
    }
    HSplitView {
      List {
        ForEach(value.done) { row in
          VStack(alignment:.leading, spacing:5) {
            Button(titles[row.id] ?? "") { Task { await request("read",row.id) } }
              .disabled(row.total == 0)
            Text("\(row.pages) 页 · 无文字 \(row.blank) 页 · 命中 \(row.total) 次 · 跨页 \(row.crossing)")
            if row.needsOriginal {
              Text("未命中，仍需核对无文字页").foregroundStyle(.secondary)
            } else if row.total > 0 {
              Text("已判断 \(row.reviewed) 条 · 待核 \(row.grades["open",default:0]) 条")
            }
          }.font(.callout).padding(.vertical,4)
        }
        ForEach(titles.keys.sorted().filter { key in !value.done.contains { $0.id == key } },id:\.self) { key in
          Text("未查 · \(titles[key] ?? "")").foregroundStyle(.secondary)
        }
      }.frame(minWidth:230, idealWidth:260, maxWidth:320)
      if let row = value.done.first(where: { $0.id == current }) {
        VStack(alignment:.leading, spacing:8) {
          Text(titles[current] ?? "").font(.headline)
          Text(forms.indices.map { "\(forms[$0])（\(row.variants[$0])）" }.joined(separator:"  "))
            .lineLimit(2).font(.caption)
          HStack {
            Button("上一页") { Task { await request("read",current,offset-value.limit) } }.disabled(offset == 0)
            Text("\(offset+1)–\(offset+value.hits.count) / \(row.total)")
            Button("下一页") { Task { await request("read",current,offset+value.limit) } }
              .disabled(offset+value.limit >= row.total)
          }
          ScrollView {
            LazyVStack(alignment:.leading,spacing:12) {
              ForEach(value.hits) { hit in passage(hit) }
            }.padding(6)
          }.id(current+String(offset))
        }.padding(.leading,10).frame(minWidth:380)
      } else {
        Text("点击有命中的书名，回读原文并记录本问题下的判断。").frame(maxWidth:.infinity)
      }
    }.disabled(busy)
  }

  var body: some View {
    VStack(alignment:.leading, spacing:10) {
      HStack {
        Text("原文逐版排查").font(.title2)
        Text("限定 \(titles.count) 版")
        Spacer()
        Button("关闭") { dismiss() }.disabled(busy)
      }
      VStack(alignment:.leading, spacing:6) {
        TextField("研究问题", text:$question)
        Text("逐行输入原句或不同译名，最多 12 项，大小写、标点和繁简分别匹配。")
        TextEditor(text:$input).frame(height:64).border(.secondary.opacity(0.4))
        Toggle("匹配时忽略空白，仍按原字显示",isOn:$compact)
      }.disabled(state != nil || busy)
      if let value = state {
        Button("修改问题或词形") { state = nil; current = "" }.disabled(busy)
        results(value)
      } else {
        Button("读取进度") { Task { await request("status") } }
          .disabled(busy || !(1...12).contains(forms.count) || question.trimmingCharacters(in:.whitespaces).isEmpty)
        if !failure.isEmpty { Text(failure).foregroundStyle(.red) }
        Spacer()
      }
      Text("当前修订按词形计次，重叠也分别统计。无文字页需核原图，跨页需核语境。判断仅存本机，问题、词序、范围和规则一致可续查。")
        .font(.caption).foregroundStyle(.secondary)
    }.padding(20).frame(minWidth:775, idealWidth:875, minHeight:555, idealHeight:690)
      .interactiveDismissDisabled(busy)
      .onAppear { visible = true; input = seed }
      .onDisappear { visible = false; running = false }
      .onChange(of:store.sessionID) { _,_ in state = nil; running = false; dismiss() }
  }
}
