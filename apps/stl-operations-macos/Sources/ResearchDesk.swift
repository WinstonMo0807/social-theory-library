import SwiftUI

struct ReportFields: Decodable {
  let speaker, reporting, proposition: String
  let negative, reaction: String?
}

struct WorkTraceSeed: Decodable {
  let id, seal: String
  let editions: [String]
  var payload: [String:Any] { ["id":id, "seal":seal, "editions":editions] }
}

private struct DeskSnapshot: Decodable {
  struct NameCard: Identifiable, Decodable {
    let id, name: String
    let works, editions, reports, other, ambiguous: Int
  }
  let directory: [NameCard]?
  struct WorkCard: Identifiable, Decodable {
    let id, name: String
    let sources, total: Int
  }
  let workDirectory: [WorkCard]?
  struct Report: Decodable {
    let works, locations: Int
    let block: String
    let fields: ReportFields
  }
  struct Reading: Decodable {
    struct Part: Identifiable, Decodable {
      let id, role, exact: String
      let start, end: Int
      let pageTarget: ContextPage
    }
    let notes: [String]
    let parts: [Part]
  }
  struct Item: Identifiable, Decodable {
    let id, title, info, url: String
    let pilot: Bool?
    let cue, before, after, address, pairLabel, wording: String?
    let pageTarget: ContextPage?
    let report: Report?
    let reading: Reading?
    let selection: PassageSelection?
    let workTrace: WorkTraceSeed?
  }
  struct Cursor: Decodable {
    let ordinal: Int
    let edition: String
    let stamp: String?
  }
  struct Proof: Decodable {
    let key, url, exact, role, voice: String
    let page: Int
    let edition: String
  }
  struct Block: Identifiable, Decodable {
    struct Origin: Identifiable, Decodable {
      struct Path: Identifiable, Decodable {
        let id, label: String
        let proofKeys: [String]
      }
      let id, question, statement, scope: String
      let paths: [Path]
    }
    let origins: [Origin]?
    struct Judgment: Decodable {
      let size: Int
      let roles, grades, voices, stances: [String]
    }
    let id, title, text, kind: String
    let proofs: [Proof]
    let judgment: Judgment?
    let passageDetail: String?
  }
  let shelf, hits: [Item]
  let blocks: [Block]
  let message, stamp: String
  let cursor: Cursor?
}

struct ResearchDesk: View {
  @EnvironmentObject var store: Store
  @NativeState private var data: DeskSnapshot?
  @NativeState private var survey = false
  @NativeState private var query = ""
  @NativeState private var filter = ""
  @NativeState private var selected = Set<String>()
  @NativeState private var literal = false
  @NativeState private var panel = 0
  @NativeState private var section = "notes"
  @NativeState private var atlasMode = "headings"
  @NativeState private var transitionKind = "all"
  @NativeState private var voiceScope = "focus"
  @NativeState private var continuousView = "lines"
  @NativeState private var passageSpeaker = ""
  @NativeState private var submittedSpeaker = ""
  @NativeState private var passageGroup = "all"
  @NativeState private var chapterGroup = "decisions"
  @NativeState private var reviewFocus = "all"
  @NativeState private var chosenNotes: [String] = []
  @NativeState private var noteMessage = ""
  @NativeState private var busy = false
  @NativeState private var issue = ""
  @NativeState private var selection = ""
  @NativeState private var requested = ""
  @NativeState private var role = "definition"
  @NativeState private var expand = false
  @NativeState private var trail = [DeskSnapshot.Cursor]()
  private struct PassageOrigin {
    let session: UUID
    let listQuery, detail, card, edition: String
    let editions: Set<String>
    let cursors: [DeskSnapshot.Cursor]
  }
  @NativeState private var passageOrigin: PassageOrigin?
  @NativeState private var nameFilter = ""
  @NativeState private var personText = ""
  @NativeState private var withinSpeech = false
  @NativeState private var submittedText = ""
  @NativeState private var firstQuestion = ""
  @NativeState private var secondQuestion = ""
  @NativeState private var submittedPair: [String] = []

  private var personMode: Bool { panel == 4 && role.hasPrefix("person_") }
  private var passages: Bool {
    panel == 5 && section == "atlas" && atlasMode == "continuous" && continuousView == "passages"
  }
  private var sequenceView: Bool {
    panel == 5 && section == "atlas" && atlasMode == "continuous" && continuousView == "sequence"
  }
  private var reviewingSubscription: Bool {
    sequenceView && chapterGroup == "book_review" && reviewFocus == "subscription_gaps"
  }
  private var selectingNotes: Bool {
    sequenceView && chapterGroup == "book_review" && reviewFocus == "notebook"
  }
  private var scopedSpeech: Bool { panel == 5 && section == "atlas" && atlasMode == "turns" }
  private var dual: Bool { panel == 4 && role == "comparison" }
  private var hasText: Bool { !personText.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty }
  private var edited: Bool {
    query != requested || (personMode && personText != submittedText) ||
      ((passages || scopedSpeech) && passageSpeaker != submittedSpeaker) ||
      (dual && [firstQuestion, secondQuestion] != submittedPair)
  }

  private var searchHint: String {
    if panel == 5 && section == "atlas" {
      if passages { return "只查引号内的原词，可跨页" }
      if scopedSpeech { return voiceScope.hasPrefix("continued") ? "在跨句引号内查原词，可从中间一句查起" : "只查所述内容中的原词，可跨页" }
      if sequenceView && chapterGroup == "unit_links" { return "筛共有原词或另处原句。选两版时只查跨版线索" }
      if sequenceView && chapterGroup == "chapter_lookups" { return "筛原词、问题、条件项、受限项、否定项、另说项、发言主语或所述内容" }
      if sequenceView && chapterGroup == "book_sources" { return "输入理论问题或原词，查当前机稿的依据、限定与反证" }
      if sequenceView && chapterGroup == "route_search" { return "查早期试读的引据和同词线索" }
      if sequenceView && chapterGroup == "route_impact" { return "输入原词或问题，预查暂撤引据会影响哪些工作稿" }
      if sequenceView && chapterGroup == "adopted_changes" { return "按书名或 PDF 页码查当前版本采用的勘误" }
      if sequenceView && chapterGroup == "range_words" { return "筛原句、例外、修正、推论受限、条件项或否定项" }
      if sequenceView && chapterGroup == "range_paths" { return "按拟问、原句或线索筛选，如前文、后文、同一写法" }
      if sequenceView && chapterGroup == "section_notes" { return "筛原文、拟问、共用摘录、作用分歧或待补读" }
      if sequenceView && chapterGroup == "chapter_threads" { return "输入章目编号连读，或查跨节、补查、原文含问号、机器拟问、需核语境" }
      if sequenceView && chapterGroup == "book_review" {
        if reviewFocus == "notebook" { return "按拟问、释义、范围或引文筛选，换书或改筛选会清空勾选" }
        if reviewFocus == "register" { return "查原句，或用 #仅初读 #限定、#归属、#题文" }
        if reviewFocus == "sequence_notes" { return "查原话、机器释义或 #限定、#引述，按原序连读" }
        if reviewFocus == "source_arguments" { return "查原句或 #反证与修正、#旧线索、#改判、#发言待核、#理由待核、#曾截断" }
        if reviewFocus == "attribution" { return "查篇题、署名、原句、引述或发言者建议" }
        if reviewFocus == "sentence_uses" { return "查同句原话、问题或释义，可在词前加 #共用、#作用不同、#归属不同、#发言、#回应、#跨界、#跨句 和空格" }
        if reviewFocus == "increments" { return "在新增稿中查原话、问题或释义，可选更新次数和核查项目" }
        if reviewFocus == "scope_check" { return "输入范围、问题、释义或所引原句，按核查项目筛选" }
        if reviewFocus == "subscription_gaps" { return "在订阅任务的待核原句和邻句中查找" }
        if reviewFocus == "interruptions" { return "查待核原句，或输入“人工核读”" }
        if ["qualifiers", "neighbours", "followups"].contains(reviewFocus) {
          return "按原词、释义或范围查找，留空按章查看"
        }
        if reviewFocus == "book_terms" { return "查定义、限定或反例，输入 #异页原话 补查其他页的相同字串" }
        if reviewFocus == "terms" { return "选两个版本，筛选甲乙原句，或加引号查原话" }
        if reviewFocus == "columns" { return "输入 PDF 页码或原词，留空按页查看" }
        if reviewFocus == "held_sources" { return "查页码或原话，可在词前加 #选段、#原句 或 #语境 和空格" }
        if reviewFocus == "scan" { return "按 PDF 页码、原文或释义查找" }
        if reviewFocus == "scan_pages" { return "按 PDF 页码、原文、问题或释义查找，可选核图项目" }
        return "查原文、机器拟问或释义，留空看选中版本"
      }
      if sequenceView && chapterGroup == "units" { return "输入 #核引 按原句对照释义，或输入“原句复查”找抽核稿" }
      if sequenceView && chapterGroup == "unit_delta" { return "只查早期试读的新增稿，输入“原句复查”找抽核稿" }
      if sequenceView && chapterGroup == "unit_reviews" { return "查原句或疑点，如原依据全部改判、归属改判缺出处" }
      if sequenceView && chapterGroup == "argument_compare" { return "查原文、问题、共用分句、同句改选、换到另句或无替代依据" }
      if sequenceView && chapterGroup == "unit_first" { return "只按待查释义或原句筛选，不显示已有标签" }
      if sequenceView { return ["questions", "inquiries", "units"].contains(chapterGroup) ? "筛机器拟问、待查项或原句" : "筛原文，留空查看指定版本的连续区间" }
      if atlasMode == "continuous" { return "筛原句、问题或提示，留空看全部" }
      if atlasMode == "gaps" { return "PDF 页码，或 #文字层、#重复、#前后有文" }
      if atlasMode == "usages" { return "筛选原词，留空查看界定或命名的原句" }
      if atlasMode == "transitions" { return "按两句中的原词筛选，留空查看全部" }
      if atlasMode == "routes" { return "在目标区间查原词，留空看全部回指" }
    }
    if dual { return "两处讨论共用的原词" }
    if personMode { return "姓名写法，可留空" }
    if panel == 4 && role.hasPrefix("work_") { return "查完整书名写法，留空看全部。选择两部作品或全馆" }
    return panel >= 4 ? "原文词句，可留空" : "输入问题，清空后查看专题"
  }

  private var passageDrill: PassageOrigin? {
    guard sequenceView, chapterGroup == "chapter_threads", let origin = passageOrigin,
          origin.session == store.sessionID, query == origin.detail, selected == [origin.edition] else { return nil }
    return origin
  }

  private func passageButton(_ b: DeskSnapshot.Block) -> some View {
    Group {
      if sequenceView, chapterGroup == "chapter_threads", let detail = b.passageDetail,
         let edition = b.proofs.first?.edition, selected.contains(edition) {
        Button("查看出发原文与解释") {
          passageOrigin = PassageOrigin(session: store.sessionID, listQuery: requested, detail: detail,
                                        card: b.id, edition: edition, editions: selected, cursors: trail)
          selected = [edition]
          query = detail
          Task { await load() }
        }.controlSize(.small).disabled(edited || busy)
      }
    }
  }

  private func load(_ key: String = "", hold: String = "", step: Int = 0, decision: [String:Any]? = nil,
                    returning: [DeskSnapshot.Cursor]? = nil) async {
    guard !busy, store.account != nil else { return }
    let session = store.sessionID
    var target = trail
    if let decision {
      guard sequenceView, chapterGroup == "unit_first", !edited,
            let stamp = decision["stamp"] as? String, stamp == data?.stamp else { return }
    } else if step > 0 {
      guard let cursor = data?.cursor else { return }
      target.append(cursor)
    } else if step < 0 {
      guard !target.isEmpty else { return }
      target.removeLast()
    } else { target = returning ?? [] }
    if passageDrill == nil { passageOrigin = nil }
    busy = true
    defer { busy = false }
    var payload: [String: Any] = ["op": "researchDesk", "query": query,
      "theory": panel > 0, "linksOnly": panel == 2, "heldOnly": panel == 3,
      "holdPage": hold, "restore": panel == 3, "literal": literal, "editions": Array(selected), "stamp": data?.stamp ?? "", "confirm": key]
    if panel == 5 {
      payload = ["op": "researchDesk", "discourse": true, "section": section,
        "editions": Array(selected), "query": query]
      if section == "atlas" && atlasMode == "continuous" {
        payload["section"] = "continuous"
        payload["view"] = continuousView
        if passages {
          payload["speaker"] = passageSpeaker
          payload["sampled"] = passageGroup == "sample"
          payload["linked"] = passageGroup == "wiki"
        }
        if sequenceView {
          payload["mode"] = chapterGroup
          if chapterGroup == "book_review" { payload["focus"] = reviewFocus }
          if let origin = passageDrill { payload["query"] = query + " @" + origin.card }
          if let decision { payload["decision"] = decision }
        }
        if passages || sequenceView {
          if let cursor = target.last {
            payload["cursor"] = [cursor.ordinal, cursor.edition, cursor.stamp ?? ""] as [Any]
          }
        }
      } else if section == "atlas" && (atlasMode == "transitions" || scopedSpeech) {
        payload["section"] = atlasMode
        payload["category"] = scopedSpeech ? voiceScope : transitionKind
        if scopedSpeech { payload["speaker"] = passageSpeaker }
        if let cursor = target.last {
          payload["cursor"] = [cursor.ordinal, cursor.edition, cursor.stamp ?? ""] as [Any]
        }
      } else if section == "atlas" {
        payload["gaps"] = atlasMode == "gaps"
        payload["routes"] = atlasMode == "routes"
        if atlasMode == "usages" { payload["usages"] = true }
      }
    } else if panel == 4 && (role == "return" || dual) {
      payload = ["op":"researchDesk", "context":true, "role":role, "query":query, "editions":Array(selected)]
      if dual { payload["focus"] = [firstQuestion, secondQuestion] }
    } else if panel == 4 {
      payload["context"] = true
      payload["role"] = role
      payload["expand"] = expand
      if personMode {
        payload["personText"] = personText
        payload["withinSpeech"] = role == "person_report" && hasText && withinSpeech
      }
      if let cursor = target.last {
        payload["cursor"] = [cursor.ordinal, cursor.edition] as [Any]
      }
    }
    do {
      let fresh = try await store.client.call(DeskSnapshot.self, payload)
      guard session == store.sessionID else { return }
      if !selectingNotes || data?.stamp != fresh.stamp {
        chosenNotes = []
        noteMessage = ""
      }
      data = fresh
      trail = target
      issue = ""
      requested = query
      submittedSpeaker = passageSpeaker
      submittedText = personText
      if dual { submittedPair = [firstQuestion, secondQuestion] }
    } catch {
      guard session == store.sessionID else { return }
      data = nil
      trail = []
      issue = (error as? LocalError)?.text ?? "核对失败，请刷新版本和权限。"
    }
  }

  private func exportNotes(_ stamp: String) async {
    guard selectingNotes, !edited, !busy, !chosenNotes.isEmpty, data?.stamp == stamp else { return }
    let keys = chosenNotes, session = store.sessionID
    let scope = selected, phrase = requested
    busy = true
    defer { busy = false }
    noteMessage = ""
    guard let url = NotebookSelection.destination(keys.count), session == store.sessionID,
          data?.stamp == stamp, selectingNotes else { return }
    let payload: [String: Any] = [
      "op":"researchDesk", "discourse":true, "section":"continuous", "view":"sequence",
      "mode":"book_review", "focus":"notebook", "editions":Array(scope), "query":phrase,
      "notebook":["keys":keys,"stamp":stamp] as [String:Any]
    ]
    do {
      let reply = try await store.client.call(NotebookDownload.self, payload)
      guard session == store.sessionID, data?.stamp == stamp, selectingNotes,
            selected == scope, query == phrase, chosenNotes == keys,
            reply.keys == keys, reply.stamp == stamp else { return }
      do {
        try NotebookSelection.save(reply.markdown, to: url)
        noteMessage = "已保存 \(keys.count) 份机器稿。"
        chosenNotes = []
      } catch {
        noteMessage = "保存未完成，请换用可写目录和未占用的文件名。"
      }
    } catch {
      guard session == store.sessionID else { return }
      chosenNotes = []
      data = nil
      issue = "未导出。请刷新并核对权限、原文修订及编纂进度。"
    }
  }

  @ViewBuilder private func noteControls(_ d: DeskSnapshot) -> some View {
    HStack {
      Text("已勾选 \(chosenNotes.count) / 24 份")
      Button("清空勾选") { chosenNotes = [] }.disabled(chosenNotes.isEmpty)
      Button("导出 Markdown…") { Task { await exportNotes(d.stamp) } }
        .disabled(edited || chosenNotes.isEmpty)
    }
    if !noteMessage.isEmpty { Text(noteMessage).foregroundStyle(.secondary) }
  }

  @ViewBuilder private func open(_ url: String, label: String) -> some View {
    if let link = URL(string: url), isLibraryCitation(link) {
      Link(label, destination: link)
    } else {
      Text("位置待核").foregroundStyle(.secondary)
    }
  }

  private var filteredBooks: [DeskSnapshot.Item] {
    guard let current = data else { return [] }
    if filter.isEmpty { return current.shelf }
    return current.shelf.filter { item in item.title.localizedStandardContains(filter) }
  }

  private var shelf: some View {
    VStack(alignment: .leading) {
      HStack {
        Text("馆藏版本  \(data?.shelf.count ?? 0)").font(.headline)
        Spacer()
        Button(panel == 5 && !passages ? (section == "atlas" ? "重选" : "全部试读") : "全馆") { selected.removeAll(); literal = false; Task { await load() } }
      }
      TextField("筛书名", text: $filter)
      List(filteredBooks) { b in
        VStack(alignment: .leading, spacing: 4) {
          Button {
            if selected.contains(b.id) { selected.remove(b.id) }
            else if selected.count < 2 { selected.insert(b.id) }
            if selected.isEmpty { literal = false }
            Task { await load() }
          } label: {
            Label(b.title, systemImage: selected.contains(b.id) ? "checkmark.circle.fill" : "circle")
          }.buttonStyle(.plain).disabled(selected.count == 2 && !selected.contains(b.id))
          Text(b.info).font(.caption).foregroundStyle(.secondary)
          if panel != 4 { open(b.url, label: panel == 5 ? (section == "atlas" && (!sequenceView || reviewingSubscription) ? "打开首页" : "打开试读起始页") : "回读抽检原页") }
        }.padding(.vertical, 4)
      }
    }.frame(minWidth: 200, idealWidth: 240, maxWidth: 300)
  }

  private func proofLabel(_ p: DeskSnapshot.Proof) -> String {
    let title = data?.shelf.first(where: { $0.id == p.edition })?.title ?? "原文"
    return "《\(title)》 · PDF \(p.page) · \(p.role)"
  }

  @ViewBuilder private func proofRow(_ p: DeskSnapshot.Proof) -> some View {
    HStack {
      open(p.url, label: proofLabel(p))
      Spacer()
      if panel != 5 { Button("已核位置…") { selection = p.key }.controlSize(.small) }
    }
    Text(p.exact.isEmpty ? p.voice : p.voice + "  ·  " + p.exact).font(.callout).textSelection(.enabled)
  }

  @ViewBuilder private func sourceRows(_ block: DeskSnapshot.Block) -> some View {
    if let origins = block.origins {
      let indexed = Dictionary(block.proofs.map { ($0.key, $0) }, uniquingKeysWith: { a,_ in a })
      if let target = block.proofs.first { proofRow(target) }
      ForEach(origins) { origin in
        DisclosureGroup("拟问 · " + origin.question) {
          VStack(alignment: .leading, spacing: 6) {
            Text("待核释义　" + origin.statement).textSelection(.enabled)
            Text("原稿范围　" + origin.scope).textSelection(.enabled)
            ForEach(origin.paths) { path in
              Text(path.label).font(.headline)
              ForEach(path.proofKeys, id: \.self) { key in
                if let proof = indexed[key] { proofRow(proof) }
                else { Text("缺少原文位置，请重新核对。").foregroundStyle(.red) }
              }
            }
          }.frame(maxWidth: .infinity, alignment: .leading)
        }
      }
    } else {
      ForEach(block.proofs, id: \.key) { p in proofRow(p) }
    }
  }

  private func follow(_ name: String, to group: String) {
    query = name
    nameFilter = ""
    if role == group { Task { await load() } }
    else { role = group }
  }

  @ViewBuilder private func nameRow(_ entry: DeskSnapshot.NameCard) -> some View {
    VStack(alignment:.leading, spacing:4) {
      Text(entry.name).font(.headline)
      Text("\(entry.works) 部作品 · \(entry.editions) 版 · 发言句式 \(entry.reports) · 其他提及 \(entry.other) · 歧义 \(entry.ambiguous)")
        .foregroundStyle(.secondary).font(.callout)
      HStack {
        Button("全部位置") { follow(entry.name, to:"person_all") }
        Button("发言句式") { follow(entry.name, to:"person_report") }.disabled(entry.reports == 0)
        Button("其他提及") { follow(entry.name, to:"person_mention") }.disabled(entry.other == 0)
        if entry.works > 1 && entry.reports > 1 {
          Button("跨书核读") { follow(entry.name, to:"person_across") }
        }
        if entry.ambiguous > 0 {
          Button("待辨") { follow(entry.name, to:"person_ambiguous") }
        }
      }
    }
  }

  @ViewBuilder private func contextRows(_ d: DeskSnapshot) -> some View {
    if let entries = d.workDirectory, !entries.isEmpty {
      DisclosureGroup("反查书名 · \(entries.count) 个写法") {
        TextField("筛选书名", text:$nameFilter)
        ScrollView {
          LazyVStack(alignment: .leading, spacing: 8) {
            ForEach(entries.filter { nameFilter.isEmpty || $0.name.localizedCaseInsensitiveContains(nameFilter) }) { entry in
              HStack {
                Button(entry.name) { follow(entry.name, to:role) }
                  .disabled(busy || entry.name.count > 160)
                Text("见于其他 \(entry.sources) 部作品 · \(entry.total) 处")
                  .foregroundStyle(.secondary).font(.callout)
              }
            }
          }.frame(maxWidth:.infinity,alignment:.leading)
        }.frame(maxHeight:210)
      }
      Divider()
    }
    if let cards = d.directory, !cards.isEmpty {
      if cards.count == 1, let entry = cards.first {
        nameRow(entry)
      } else {
        DisclosureGroup("所选范围内的姓名 · \(cards.count) 个写法") {
          TextField("筛选姓名写法", text:$nameFilter)
          ScrollView {
            LazyVStack(alignment:.leading, spacing:10) {
              ForEach(cards.filter { nameFilter.isEmpty || $0.name.localizedCaseInsensitiveContains(nameFilter) }) { entry in
                nameRow(entry)
              }
            }.frame(maxWidth:.infinity,alignment:.leading)
          }.frame(height:210)
        }
      }
      Divider()
    }
    if d.hits.isEmpty && role != "other_work" && role != "same_edition" && role != "return" && !dual {
      Text("此范围未找到相符句段。可改为不限类型，或取消异名扩展。").foregroundStyle(.secondary)
    }
    ForEach(d.hits) { hit in
      if let label = hit.pairLabel {
        Text(label).font(.headline).textSelection(.enabled)
      }
      if let link = hit.pageTarget?.url {
        Link(hit.title + " · 仅回原页", destination: link)
      } else if hit.url.isEmpty {
        Text(hit.title).font(.headline)
        Text("当前没有覆盖这处文字的原页锚点。").font(.caption).foregroundStyle(.secondary)
      } else {
        open(hit.url, label: hit.title)
      }
      if let cue = hit.cue, !cue.isEmpty {
        Text(cue).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
      }
      if let word = hit.wording {
        Button("查所选范围内「\(word)」的同形命名") {
          query = word
          Task { await load() }
        }
        Button("在当前范围查「\(word)」的其他用法") {
          query = word
          expand = false
          role = "any"
        }
      }
      if let reading = hit.reading {
        DisclosureGroup("分开核对原句、发言和限定") {
          VStack(alignment:.leading, spacing: 8) {
            Text("用词相同可能含义不同。发言范围、回应者和立场都待核。")
              .font(.callout).foregroundStyle(.secondary)
            if !reading.notes.isEmpty {
              Text(reading.notes.joined(separator: " · ")).font(.callout)
            }
            ForEach(reading.parts) { part in
              HStack {
                Text(part.role).font(.subheadline).bold()
                if let page = part.pageTarget.url {
                  Link("PDF \(part.pageTarget.page) · 回原页", destination: page)
                }
                Text("字符 [\(part.start), \(part.end))").font(.caption).monospacedDigit()
              }
              Text(part.exact).textSelection(.enabled)
            }
            if let source = hit.selection {
              ReadingSources(focus: source, origin: hit.id)
                .environmentObject(store).id(hit.id + source.stamp + String(describing: store.sessionID))
            }
          }.frame(maxWidth: .infinity, alignment: .leading)
        }
      }
      if let report = hit.report {
        VStack(alignment:.leading, spacing:5) {
          Text("待核发言 · 所选范围内同一词条 \(report.works) 部作品，\(report.locations) 处")
            .font(.subheadline).foregroundStyle(.secondary)
          Text(report.fields.proposition)
          if let negative = report.fields.negative {
            Text("否定用词「\(negative)」，请核对它否定的对象。").font(.callout)
          }
          if let reaction = report.fields.reaction {
            Text("随后回应「\(reaction)」，需结合下文核读。").font(.callout)
          }
          Text("所在句段").font(.subheadline).foregroundStyle(.secondary)
        }.textSelection(.enabled)
      }
      Text(hit.info).textSelection(.enabled)
      if let seed = hit.workTrace {
        WorkTrace(seed:seed, source:hit.title).id(seed.seal)
      }
      if let selection = hit.selection {
        ArgumentReading(seed:selection.payload, title:hit.title)
      }
      DisclosureGroup("查看同页前后文") {
        VStack(alignment: .leading, spacing: 6) {
          Text(hit.before ?? "").foregroundStyle(.secondary)
          Text(hit.info)
          Text(hit.after ?? "").foregroundStyle(.secondary)
          Text(hit.address ?? "").font(.caption).foregroundStyle(.secondary)
        }.textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
      }
      Divider()
    }
  }

  private var contextControls: some View {
    HStack {
      Picker("查读线索", selection: $role) {
        Text("不限类型").tag("any")
        Text("原词与论证补读").tag("return")
        Text("同词两问").tag("comparison")
        Text("原书命名与释义").tag("naming")
        Text("跨书对读").tag("other_work")
        Text("同版远距离对读").tag("same_edition")
        Divider()
        Text("概念界定").tag("definition")
        Text("条件与例外").tag("condition")
        Text("否定").tag("negation")
        Text("批评与反例").tag("objection")
        Text("修正").tag("revision")
        Text("引语与转述").tag("reported")
        Text("发言者").tag("speaker")
        Text("发言与引述范围").tag("speech")
        Text("人物 · 全部提及").tag("person_all")
        Text("人物 · 发言句式").tag("person_report")
        Text("人物 · 跨书核读").tag("person_across")
        Text("人物 · 其他提及").tag("person_mention")
        Text("人物 · 待辨").tag("person_ambiguous")
        Divider()
        Text("书名 · 其他作品中的写法").tag("work_mentions")
        Text("书名 · 书名号内").tag("work_brackets")
        Text("书名 · 邻近页码").tag("work_pages")
        Text("书名 · 邻近引号").tag("work_quotes")
        Divider()
        Text("方法与材料").tag("method")
        Text("注释线索").tag("note")
      }.frame(maxWidth: 230).onChange(of: role) { _, _ in
        if panel == 4 { Task { await load() } }
      }
      Toggle("含已核异名", isOn: $expand).disabled(query.isEmpty || ["naming","speech","return","comparison"].contains(role))
        .onChange(of: expand) { _, _ in
          if panel == 4 { Task { await load() } }
        }
      Spacer()
      Button("上一批") { Task { await load(step: -1) } }
        .disabled(trail.isEmpty || edited)
      Text("第 \(trail.count + 1) 批").monospacedDigit()
      Button("下一批") { Task { await load(step: 1) } }
        .disabled(data?.cursor == nil || edited)
    }
  }

  private var reading: some View {
    ScrollView {
      LazyVStack(alignment: .leading, spacing: 12) {
        if let d = data {
          Text(d.message).foregroundStyle(.secondary)
          if selectingNotes { noteControls(d) }
          if panel == 4 {
            contextRows(d)
          } else if panel != 5 && !requested.isEmpty {
            Text("原文 · \(requested)").font(.headline)
            ForEach(d.hits) { r in
              open(r.url, label: r.title)
              Text(r.info).textSelection(.enabled)
              Divider()
            }
          }
          if panel == 5 {
            if d.blocks.isEmpty && !(section == "atlas" && selected.isEmpty) {
              Text("在当前试读范围内没有符合条件的记录。")
            }
          } else if panel != 4 {
            Text(["问题专题", "学术 Wiki", "图谱对读", "我的暂搁"][panel] + " · 机器草稿").font(.headline)
            if d.blocks.isEmpty { Text("没有可显示的专题段落。") }
          }
          ForEach(d.blocks) { b in
            HStack {
              if selectingNotes {
                Toggle("选择此稿", isOn: Binding(get: { chosenNotes.contains(b.id) }, set: { on in
                  noteMessage = ""
                  chosenNotes.removeAll { $0 == b.id }
                  if on && chosenNotes.count < 24 { chosenNotes.append(b.id) }
                })).toggleStyle(.checkbox).labelsHidden()
                  .disabled(edited || (chosenNotes.count == 24 && !chosenNotes.contains(b.id)))
              }
              Text(b.title).font(.headline)
              passageButton(b)
              if (panel == 1 || panel == 3) && requested.isEmpty && query.isEmpty {
                Spacer()
                Button(panel == 3 ? "恢复到我的核读列表" : "暂搁此页和关联对读") {
                  Task { await load(hold: b.id) }
                }.controlSize(.small)
              }
            }
            Text(b.kind).font(.caption).foregroundStyle(.secondary)
            if sequenceView && chapterGroup == "book_review" && reviewFocus == "scan_pages" {
              DisclosureGroup("逐块查看原文与比对结果") {
                Text(b.text).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
              }
            } else {
              Text(b.text).textSelection(.enabled)
            }
            sourceRows(b)
            if sequenceView, chapterGroup == "unit_first", let form = b.judgment {
              UnitFirstForm(block: b, form: form, stamp: d.stamp) { value in
                Task { await load(decision: value) }
              }.id(b.id).disabled(edited)
            }
            Divider()
          }
        }
      }.frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal)
    }
  }

  private var comparisonMenu: some View {
    Menu("补读核引") {
      ForEach(["全部对照", "归属", "范围", "用法", "选段", "多稿", "重试"], id: \.self) { key in
        let labels = ["归属":"发言者建议不同", "范围":"范围或语气不同", "用法":"引据作用不同",
                      "选段":"仅一遍选用", "多稿":"同处多稿", "重试":"首次未完成"]
        Button(labels[key] ?? key) {
          query = key == "全部对照" ? "#补读核引" : "#补读核引 " + key
          Task { await load() }
        }
      }
      Divider()
      Button("逐条核查截断段落的原稿") {
        query = "#补读核引 原稿"
        Task { await load() }
      }
      Button("查看首次补读记录") {
        query = "#补读对照"
        Task { await load() }
      }
    }.fixedSize().disabled(busy)
  }

  private var comparisonPhrase: String {
    let input = query.trimmingCharacters(in: .whitespacesAndNewlines)
    for tag in ["#补查 #四字", "#补查 #较长", "#补查"] {
      if input == tag { return "" }
      if input.hasPrefix(tag + " ") {
        return String(input.dropFirst(tag.count + 1))
      }
    }
    for pair in ["“”", "「」", "\"\""] {
      if input.count >= 2 && input.first == pair.first && input.last == pair.last {
        return String(input.dropFirst().dropLast())
      }
    }
    return input
  }

  private func compareUsing(_ mode: String) {
    let phrase = comparisonPhrase
    if mode == "literal" {
      query = "“" + phrase + "”"
    } else {
      query = [mode, phrase].filter { !$0.isEmpty }.joined(separator: " ")
    }
    data = nil
    Task { await load() }
  }

  private var termComparisonMenu: some View {
    Menu("对读方式") {
      Button("查词表与异名") { compareUsing("") }
      Button("逐字查输入的原话") { compareUsing("literal") }
        .disabled(comparisonPhrase.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
      Divider()
      Button("补查词表外的相同表达") { compareUsing("#补查") }
      Button("只看重合五个字符及以上") { compareUsing("#补查 #较长") }
      Button("只看重合四个字") { compareUsing("#补查 #四字") }
    }.fixedSize().disabled(busy)
  }

  private var registerMenu: some View {
    Menu("初读范围") {
      ForEach(["全部初读", "仅初读", "论点", "概念", "限定", "异议", "自我修正", "引述", "访谈",
               "归属", "标题", "题文", "目录", "未归章", "跨页", "异常"], id: \.self) { label in
        Button(label) {
          let phrase = query.split(separator: " ").drop(while: { $0.hasPrefix("#") }).joined(separator: " ")
          query = [label == "全部初读" ? "" : "#" + label, phrase].filter { !$0.isEmpty }.joined(separator: " ")
          data = nil
          Task { await load() }
        }
      }
    }.fixedSize().disabled(busy)
  }

  private let incrementSpans = ["#近一次", "#近三次", "#近六次"]
  private let incrementFilters = ["#发言待核", "#邻句转折", "#反证与修正", "#同段异用", "#限定待查", "#范围空白", "#提示补读"]

  private var incrementQuery: (span: String, topic: String, raw: String) {
    var span = ""
    var topic = ""
    var raw = query.trimmingCharacters(in: .whitespacesAndNewlines)
    for _ in 0..<2 {
      let word = String(raw.prefix { $0 != " " })
      if incrementSpans.contains(word) && span.isEmpty {
        span = word
      } else if incrementFilters.contains(word) && topic.isEmpty {
        topic = word
      } else {
        break
      }
      raw = String(raw.dropFirst(word.count)).trimmingCharacters(in: .whitespacesAndNewlines)
    }
    return (span.isEmpty ? incrementSpans[0] : span, topic, raw)
  }

  private var incrementMenu: some View {
    let (span, topic, raw) = incrementQuery
    return Menu("查看更新") {
      Section("比较目录") {
        ForEach(incrementSpans, id: \.self) { label in
          Button {
            updateIncrement(label, topic, raw)
          } label: {
            Text((label == span ? "✓ " : "") + String(label.dropFirst()) + "更新")
          }
        }
      }
      Section("核查项目") {
        ForEach([""] + incrementFilters, id: \.self) { label in
          Button {
            updateIncrement(span, label, raw)
          } label: {
            Text((label == topic ? "✓ " : "") + (label.isEmpty ? "全部新增稿" : String(label.dropFirst())))
          }
        }
      }
    }.fixedSize().disabled(busy)
  }

  private func updateIncrement(_ span: String, _ topic: String, _ phrase: String) {
    query = [span, topic, phrase].filter { !$0.isEmpty }.joined(separator: " ")
    data = nil
    Task { await load() }
  }

  private var scopeMenu: some View {
    Menu("核查项目") {
      ForEach(["全部范围", "范围空白", "写有范围", "选段原话", "范围待核", "限定引据",
               "选段有线索", "同句另有", "未引措辞", "邻句同文", "释义原话", "字段写满", "标为未明或无"], id: \.self) { label in
        Button(label) {
          let phrase = query.split(separator: " ").drop(while: { $0.hasPrefix("#") }).joined(separator: " ")
          query = [label == "全部范围" ? "" : "#" + label, phrase].filter { !$0.isEmpty }.joined(separator: " ")
          data = nil
          Task { await load() }
        }
      }
    }.fixedSize().disabled(busy)
  }

  private var scanPageMenu: some View {
    let holds = reviewFocus == "held_sources"
    let choices = holds ? ["全部稿", "选段", "原句", "语境"] :
      ["全部页", "文字差异", "未比对", "多稿共用", "用途不同", "同段异用", "仅作语境"]
    let reasons = ["选段": "选段触及疑点", "原句": "所引原句待核", "语境": "仅输入语境待核"]
    return Menu(holds ? "暂缓原因" : "核图项目") {
      ForEach(choices, id: \.self) { label in
        Button(reasons[label] ?? label) {
          let phrase = query.split(separator: " ").drop(while: { $0.hasPrefix("#") }).joined(separator: " ")
          query = [label == choices.first ? "" : "#" + label, phrase].filter { !$0.isEmpty }.joined(separator: " ")
          data = nil
          Task { await load() }
        }
      }
    }.fixedSize().disabled(busy)
  }

  private var bookReviewFilters: some View {
    Picker("查看", selection: $reviewFocus) {
      Text("全部工作稿").tag("all")
      Text("近期新增机稿").tag("increments")
      Text("引据卡片与导出").tag("notebook")
      Text("初读与引据").tag("register")
      Text("原文与释义连读").tag("sequence_notes")
      Text("论证依据对照").tag("source_arguments")
      Text("篇章、署名与发言归属").tag("attribution")
      Text("范围未明").tag("scope")
      Text("范围核引").tag("scope_check")
      Text("需要补读").tag("revisit")
      Text("多稿共引").tag("shared")
      Text("同一依据").tag("basis")
      Text("同句用法与发言").tag("sentence_uses")
      Text("书内跨页追读").tag("book_terms")
      Text("两书词语对读").tag("terms")
      Text("用法不同").tag("roles")
      Text("发言与限定").tag("markers")
      Text("回查限定与反证").tag("qualifiers")
      Text("章内追读").tag("followups")
      Text("对照上下文").tag("neighbours")
      Text("原文待查").tag("gaps")
      Text("订阅任务待核原句").tag("subscription_gaps")
      Text("二读截断").tag("interruptions")
      Text("暂缓与待查").tag("pending")
      Text("重复编号").tag("repeats")
      Divider()
      Text("暂缓稿查因").tag("held_sources")
      Text("引据核图").tag("scan")
      Text("按页核图").tag("scan_pages")
      Text("逐页查栏序").tag("columns")
    }
    .pickerStyle(.menu).fixedSize().disabled(busy)
    .onChange(of: reviewFocus) { previous,_ in
      if reviewFocus == "subscription_gaps" || previous == "subscription_gaps" { filter = "" }
      if reviewFocus == "notebook" || reviewFocus == "subscription_gaps" || previous == "subscription_gaps" {
        selected.removeAll()
        query = ""
      } else if previous == "increments" {
        query = incrementQuery.raw
      } else if ["register", "sequence_notes", "sentence_uses", "scope_check", "scan_pages", "held_sources"].contains(previous) {
        query = query.split(separator: " ").drop(while: { $0.hasPrefix("#") }).joined(separator: " ")
      }
      data = nil
      Task { await load() }
    }
  }

  var body: some View {
    VStack(alignment: .leading) {
      HStack {
        Picker("编纂", selection: $panel) {
          Text("专题").tag(0)
          Text("Wiki").tag(1)
          Text("图谱对读").tag(2)
          Text("暂搁").tag(3)
          Text("语境").tag(4)
          Text("顺读").tag(5)
        }.pickerStyle(.segmented).frame(maxWidth: 420)
          .onChange(of: panel) { previous, current in
            if previous == 5 || current == 5 {
              selected.removeAll()
              literal = false
              query = ""
            }
            data = nil
            selection = ""
            Task { await load() }
          }
        Text(selected.isEmpty ? (scopedSpeech ? "待选版" : (panel == 5 && !passages ? "试读" : "全馆")) : "限定 \(selected.count) 版")
        TextField(searchHint, text: $query)
          .onSubmit { Task { await load() } }
        if panel < 4 { Toggle("逐字查找", isOn: $literal).disabled(selected.isEmpty) }
        Button("查找") { Task { await load() } }
        if panel == 4 {
          Button("逐版排查") { survey = true }.disabled(data?.shelf.isEmpty != false)
        }
        if panel >= 4 {
          Button("清空词句") {
            query = ""
            personText = ""
            if passages || scopedSpeech { passageSpeaker = "" }
            if dual { firstQuestion = ""; secondQuestion = "" }
            Task { await load() }
          }
        } else {
          Button("看专题") { query = ""; selected.removeAll(); literal = false; Task { await load() } }
        }
        if busy { ProgressView().controlSize(.small) }
      }
      if panel == 4 { contextControls }
      if dual {
        HStack {
          TextField("第一问，例如概念怎样界定", text: $firstQuestion)
            .onSubmit { Task { await load() } }
          TextField("第二问，例如适用范围有何限制", text: $secondQuestion)
            .onSubmit { Task { await load() } }
          if edited { Text("新问题尚未应用").font(.caption).foregroundStyle(.secondary) }
        }
        Text("只查当前可读原文。按问题分开选读，可限定一版或两版。每问最多 160 字。")
          .font(.caption).foregroundStyle(.secondary)
      }
      if panel == 5 {
        Picker("试读记录",selection: $section) {
          Text("问题和释义").tag("notes")
          Text("句间关系").tag("edges")
          Text("核读提示").tag("check")
          Text("发言分歧").tag("voices")
          Text("全部句段").tag("all")
          Text("核对章题").tag("atlas")
          Text("按章核读").tag("chapter")
        }.pickerStyle(.segmented)
          .disabled(busy)
          .onChange(of: section) { old, current in
            if [old, current].contains(where: { $0 == "chapter" || $0 == "atlas" }) {
              selected.removeAll()
              filter = ""
              query = ""
            }
            data = nil
            Task { await load() }
          }
        if section == "atlas" {
          Picker("核对范围", selection: $atlasMode) {
            Text("章题与区间").tag("headings")
            Text("词义对读").tag("usages")
            Text("句间论证").tag("transitions")
            Text("发言与回应").tag("turns")
            Text("按章号回查").tag("routes")
            Text("无正文页").tag("gaps")
            Text("连续核读").tag("continuous")
          }.pickerStyle(.segmented)
            .disabled(busy)
            .onChange(of: atlasMode) { old, current in
              if old == "continuous" || current == "continuous" { selected.removeAll(); filter = "" }
              if old == "turns" || current == "turns" { passageSpeaker = "" }
              data = nil
              query = ""
              Task { await load() }
            }
          if scopedSpeech {
            HStack {
              TextField("原文姓名或称谓，须完整匹配", text: $passageSpeaker)
                .disabled(busy).onSubmit { Task { await load() } }
              Picker("发言线索", selection: $voiceScope) {
                Text("先看有称谓的发言").tag("focus")
                Text("全部").tag("all")
                Text("姓名线索").tag("name")
                Text("角色或代词").tag("role")
                Text("引语").tag("quoted")
                Text("跨句引语").tag("continued")
                Text("跨句引语 · 有主语线索").tag("continued_actor")
                Text("跨句引语 · 含限定提示").tag("continued_condition")
                Text("回应").tag("reply")
                Text("需辨别").tag("check")
              }.disabled(busy).onChange(of: voiceScope) { _,_ in Task { await load() } }
            }
          }
          if atlasMode == "transitions" || scopedSpeech {
            HStack {
              if !scopedSpeech {
                Picker("句首提示", selection: $transitionKind) {
                  Text("全部").tag("all")
                  Text("举例").tag("example")
                  Text("原因").tag("reason")
                  Text("结论").tag("result")
                  Text("转折").tag("contrast")
                  Text("机器抽查").tag("review")
                }.labelsHidden().pickerStyle(.segmented).disabled(busy)
                  .onChange(of: transitionKind) { _,_ in Task { await load() } }
              } else {
                Text(voiceScope.hasPrefix("continued") ? "称谓可留空。引语来源和限定含义需核对原页。" :
                     "两项须出现在同一处发言中，归属待核。").foregroundStyle(.secondary)
              }
              if edited { Text("尚未应用").foregroundStyle(.secondary) }
              Button("上一批") { Task { await load(step: -1) } }.disabled(trail.isEmpty || edited || busy)
              Text("第 \(trail.count + 1) 批").monospacedDigit()
              Button("下一批") { Task { await load(step: 1) } }.disabled(data?.cursor == nil || edited || busy)
            }
          }
          if atlasMode == "continuous" {
            Picker("连续核读", selection: $continuousView) {
              Text("原句顺读").tag("lines")
              Text("问题与引据").tag("notes")
              Text("章节论证").tag("sequence")
              Text("引号核查").tag("quotes")
              Text("引文与回应").tag("passages")
              Text("远处对读").tag("links")
            }.pickerStyle(.segmented).disabled(busy)
              .onChange(of: continuousView) { _, current in
                if chapterGroup == "book_review" && reviewFocus == "subscription_gaps" {
                  selected.removeAll()
                  filter = ""
                } else if current != "links" && current != "passages" {
                  let available = Set(data?.shelf.filter { $0.pilot == true }.map { $0.id } ?? [])
                  selected.formIntersection(available)
                }
                data = nil
                query = ""
                passageSpeaker = ""
                if current != "passages" { passageGroup = "all" }
                Task { await load() }
              }
            if sequenceView {
              if chapterGroup == "book_review" {
                HStack {
                  bookReviewFilters
                  if reviewFocus == "terms" { termComparisonMenu }
                  if reviewFocus == "register" { registerMenu }
                  if reviewFocus == "increments" { incrementMenu }
                  if reviewFocus == "scope_check" { scopeMenu }
                  if reviewFocus == "scan_pages" || reviewFocus == "held_sources" { scanPageMenu }
                }
              }
              HStack {
                if chapterGroup == "chapter_threads" {
                  if let origin = passageDrill {
                    Button("返回原批次") {
                      selected = origin.editions
                      query = origin.listQuery
                      passageOrigin = nil
                      Task { await load(returning: origin.cursors) }
                    }
                  } else {
                    Button("跨节补查") {
                      query = "补查"
                      Task { await load() }
                    }.disabled(selected.isEmpty || edited)
                  }
                }
                if chapterGroup == "units" { comparisonMenu }
                Picker("核读", selection: $chapterGroup) {
                  Text("分句初评").tag("unit_first")
                  Text("逐段编纂").tag("units")
                  Text("全书引据核读").tag("book_review")
                  Text("早期试读新增稿").tag("unit_delta")
                  Text("分句复核").tag("unit_reviews")
                  Text("同段论据对读").tag("argument_compare")
                  Text("远处论据追读").tag("chapter_lookups")
                  Text("论断前后文").tag("range_paths")
                  Text("连续片段核读稿").tag("section_notes")
                  Text("整章连读与跨节追查").tag("chapter_threads")
                  Text("按问题查当前引据").tag("book_sources")
                  Text("早期试读 · 按问题追读原文").tag("route_search")
                  Text("引据撤回预查").tag("route_impact")
                  Text("已采用勘误").tag("adopted_changes")
                  Text("原文限定与修正").tag("range_words")
                  Text("原词追读").tag("unit_links")
                  Text("问题工作稿").tag("inquiries")
                  Text("关系复查").tag("decisions")
                  Text("未决问题").tag("questions")
                  Text("对读线索").tag("pairs")
                  Text("限定与异议").tag("limits")
                  Text("逐句回看").tag("lines")
                }.pickerStyle(.menu).disabled(busy)
                  .onChange(of: chapterGroup) { previous, current in
                    if previous == "chapter_threads" || current == "chapter_threads" ||
                        previous == "book_review" || current == "book_review" {
                      selected.removeAll()
                      query = ""
                      data = nil
                    }
                    if !["unit_links","chapter_lookups","range_words","book_sources","route_search","route_impact","adopted_changes"].contains(chapterGroup) {
                      let available = Set(data?.shelf.filter { $0.pilot == true }.map { $0.id } ?? [])
                      selected.formIntersection(available)
                    }
                    if previous == "unit_first" || current == "unit_first" ||
                        previous == "unit_delta" || current == "unit_delta" ||
                        previous == "argument_compare" || current == "argument_compare" ||
                        previous == "chapter_lookups" || current == "chapter_lookups" ||
                        previous == "adopted_changes" || current == "adopted_changes" {
                      query = ""
                      data = nil
                    }
                    if sequenceView { Task { await load() } }
                  }
                if edited { Text("尚未应用").foregroundStyle(.secondary) }
                Button("上一批") { Task { await load(step: -1) } }.disabled(trail.isEmpty || edited || busy)
                Text("第 \(trail.count + 1) 批").monospacedDigit()
                Button("下一批") { Task { await load(step: 1) } }.disabled(data?.cursor == nil || edited || busy)
              }
            }
            if passages {
              HStack {
                TextField("发言人原文写法或称谓，须完整匹配，可留空", text: $passageSpeaker)
                  .onSubmit { Task { await load() } }
                Picker("范围", selection: $passageGroup) {
                  Text("全部引文").tag("all")
                  Text("归属抽查").tag("sample")
                  Text("关联草稿").tag("wiki")
                }.labelsHidden().pickerStyle(.segmented).fixedSize().disabled(busy)
                  .onChange(of: passageGroup) { _,_ in
                    if passages { Task { await load() } }
                  }
                if edited { Text("尚未应用").foregroundStyle(.secondary) }
                Button("上一批") { Task { await load(step: -1) } }.disabled(trail.isEmpty || edited)
                Text("第 \(trail.count + 1) 批").monospacedDigit()
                Button("下一批") { Task { await load(step: 1) } }.disabled(data?.cursor == nil || edited)
              }
            }
          }
        }
      }
      if personMode {
        HStack {
          TextField(role == "person_across" ? "在至少两部作品的待核发言内查原词，可留空" : "在姓名所在句段中再查原词，可留空", text:$personText)
            .onSubmit { Task { await load() } }
          if role == "person_report" {
            Toggle("限于待核发言范围", isOn:$withinSpeech).disabled(!hasText)
              .onChange(of:withinSpeech) { _,_ in Task { await load() } }
          }
          if edited { Text("尚未应用").font(.caption).foregroundStyle(.secondary) }
        }
      }
      if !issue.isEmpty { Text(issue).foregroundStyle(.red) }
      HSplitView { shelf; reading.id(panel == 4 ? data?.hits.first?.id : nil).frame(minWidth: 380) }
    }
    .disabled(busy)
    .task { await load() }
    .sheet(isPresented:$survey) {
      if let shelf = data?.shelf {
        let books = shelf.filter { selected.isEmpty || selected.contains($0.id) }
        if !books.isEmpty && (selected.isEmpty || Set(books.map(\.id)) == selected) {
          WordSurvey(titles:Dictionary(uniqueKeysWithValues:books.map { ($0.id,$0.title) }),seed:query)
            .environmentObject(store)
        } else {
          Button("所选范围已变化，请重新选书") { survey = false }.padding()
        }
      }
    }
    .confirmationDialog("已打开原页并核过这处位置？只记在本机副本，观点仍待审核。",
      isPresented: Binding(get: { !selection.isEmpty }, set: { if !$0 { selection = "" } }),
      presenting: selection) { key in
        Button("只确认位置") { Task { await load(key) } }
      }
  }
}

private struct UnitFirstForm: View {
  let block: DeskSnapshot.Block
  let form: DeskSnapshot.Block.Judgment
  let stamp: String
  let submit: ([String:Any]) -> Void
  @NativeState private var grade = ""
  @NativeState private var voice = ""
  @NativeState private var stance = ""
  @NativeState private var speaker = -2
  @NativeState private var scope = -2
  @NativeState private var uses = [Int:String]()
  @NativeState private var checked = false
  @NativeState private var opened = Date()
  @NativeState private var confirming = false

  private func choose(_ label: String, _ values: [String], _ choice: Binding<String>) -> some View {
    Picker(label, selection: choice) {
      Text("请选择").tag("")
      ForEach(values, id: \.self) { Text($0).tag($0) }
    }.pickerStyle(.menu)
  }

  private func locate(_ label: String, _ choice: Binding<Int>) -> some View {
    Picker(label, selection: choice) {
      Text("请选择").tag(-2)
      Text("暂难判断").tag(-1)
      Text("未明说").tag(0)
      ForEach(0..<form.size, id: \.self) { n in Text("分句 \(n+1)").tag(n+1) }
    }.pickerStyle(.menu)
  }

  private var complete: Bool {
    checked && !grade.isEmpty && !voice.isEmpty && !stance.isEmpty && speaker >= -1 && scope >= -1
      && (0..<form.size).allSatisfy { !(uses[$0] ?? "").isEmpty }
  }

  var body: some View {
    VStack(alignment:.leading, spacing:8) {
      Text("我的初评").font(.headline)
      Text("请判断原文对待查释义的作用。发言身份和语气按原话填写。").foregroundStyle(.secondary)
      ForEach(0..<form.size, id:\.self) { i in
        let label = "分句 \(i+1)"
        Text(block.proofs.filter { $0.role == label }.map(\.exact).joined())
          .textSelection(.enabled)
        choose(label, form.roles, Binding(get: { uses[i] ?? "" }, set: { uses[i] = $0 }))
      }
      choose("释义与原文", form.grades, $grade)
      choose("发言身份", form.voices, $voice)
      choose("语气", form.stances, $stance)
      locate("发言者明示位置", $speaker)
      locate("适用范围明示位置", $scope)
      Toggle("我已回读原页并核对这里的分句", isOn: $checked)
      Button("记录个人初评…") { confirming = true }.disabled(!complete)
        .confirmationDialog("这份初评只保留首次提交，存入本机个人记录，不发布。", isPresented:$confirming) {
          Button("记录本次初评") {
            guard complete else { return }
            submit(["stamp":stamp, "id":block.id, "grade":grade, "voice":voice, "stance":stance,
                    "speaker":speaker, "scope":scope, "roles":(0..<form.size).map { uses[$0] ?? "" },
                    "checked":checked, "seconds":Date().timeIntervalSince(opened)])
          }
        }
    }
  }
}
