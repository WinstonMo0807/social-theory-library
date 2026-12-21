import SwiftUI

struct DeskForm: View {
  @Environment(\.libraryType) private var type
  let action: DeskAction
  let title: String
  let submit: ([String: Any]) -> Void
  @Environment(\.dismiss) private var dismiss
  @NativeState private var scope = "current"
  @NativeState private var start = "1"
  @NativeState private var end = ""
  @NativeState private var notes = ""
  @NativeState private var executor = ""
  @NativeState private var problem = ""
  private var rangeAction: Bool { ["oneRun", "enable", "retryAsAgent"].contains(action.operation) }
  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Text(action.label).libraryStyle(.section)
      Text(title).libraryStyle(.strong)
      Subtle(action.detail)
      if rangeAction {
        Picker("处理范围", selection: $scope) {
          Text("沿用当前范围").tag("current")
          Text("整部文献").tag("whole")
          Text("指定页码").tag("pages")
        }.pickerStyle(.segmented)
        if scope == "pages" {
          HStack {
            Text("PDF 起始页")
            TextField("1", text: $start)
            Text("结束页")
            TextField("页码", text: $end)
          }.textFieldStyle(.roundedBorder)
        }
      } else if action.operation == "retryPages" {
        Text("PDF 页码").libraryStyle(.strong)
        TextField("例如 2、5、8–12", text: $notes).textFieldStyle(.roundedBorder)
      } else {
        if action.operation == "stageResult" {
          TextField("执行者名称", text: $executor).textFieldStyle(.roundedBorder)
          Text("阶段结果（JSON）").libraryStyle(.meta)
        } else {
          Text("审核意见（选填）").libraryStyle(.meta)
        }
        TextEditor(text: $notes).font(
          action.operation == "stageResult"
            ? .system(size: 16 + type.step, design: .monospaced) : type.font(.ui)
        )
        .frame(minHeight: 90, maxHeight: 250).border(.quaternary)
      }
      if !problem.isEmpty { Text(problem).foregroundStyle(LibraryColor.danger) }
      HStack {
        Spacer()
        Button("返回") { dismiss() }.keyboardShortcut(.cancelAction)
        Button(action.label) { finish() }.keyboardShortcut(.defaultAction)
      }
    }.padding(22).frame(width: 490)
  }
  private func finish() {
    var opts: [String: Any] = [:]
    if rangeAction {
      if scope == "whole" { opts["scope"] = ["mode": "whole"] }
      if scope == "pages" {
        guard let a = Int(start), let b = Int(end), a > 0, b >= a else {
          problem = "请填写有效的起止页码。"
          return
        }
        opts["scope"] = ["mode": "pages", "start": a, "end": b] as [String: Any]
      }
    } else if action.operation == "retryPages" {
      var pages = Set<Int>()
      let parts = notes.components(separatedBy: CharacterSet(charactersIn: ",，、 "))
      for part in parts where !part.isEmpty {
        let bounds = part.replacingOccurrences(of: "–", with: "-").split(
          separator: "-", omittingEmptySubsequences: false)
        guard (1...2).contains(bounds.count), let a = Int(bounds[0]), let last = bounds.last,
          let b = Int(last),
          a > 0, b >= a, b <= 200000, b - a < 20000, pages.count < 20000
        else {
          problem = "请核对失败页码和范围。"
          return
        }
        pages.formUnion(a...b)
      }
      guard !pages.isEmpty, pages.count <= 20000 else {
        problem = "请选择要重试的失败页。"
        return
      }
      opts["pages"] = pages.sorted()
    } else if action.operation == "stageResult" {
      let data = Data(notes.utf8)
      let name = executor.trimmingCharacters(in: .whitespacesAndNewlines)
      guard !name.isEmpty, name.count <= 160, data.count <= 2_000_000,
        let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
      else {
        problem = "请填写执行者名称，并粘贴 2 MB 以内的 JSON 对象。"
        return
      }
      opts = ["output": obj, "executor": name]
    } else {
      guard notes.count <= 1000 else {
        problem = "审核意见最多可写 1000 字。"
        return
      }
      opts["note"] = notes
    }
    submit(opts)
  }
}
