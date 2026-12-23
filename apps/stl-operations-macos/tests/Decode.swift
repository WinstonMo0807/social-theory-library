import SwiftUI

// Run outside the app with one isolated v1 snapshot. Never load production bodies.
@main struct Decode {
  @MainActor static func main() throws {
    _ = NSApplication.shared
    let path = URL(fileURLWithPath: CommandLine.arguments[1])
    let v = try JSONDecoder().decode(AssistantSnapshot.self, from: Data(contentsOf: path))
    precondition(v.version == 1 && v.quota?.lanes.count == 9 && v.quota?.history.count == 32)
    precondition(SectionID.allCases.prefix(9).map(\.rawValue) == [
      "知识总览", "RAG 与索引", "知识编纂", "知识成果", "运行概览", "后台任务", "后台服务", "Mac 资源", "告警记录",
    ])
    precondition(SectionID.allCases.count == 11)
    let sample = ["id":"r", "submitted":["question":"合成问题"], "visible":["text":"合成结果"], "attempts":[]] as [String:Any]
    let body = String(decoding: try JSONSerialization.data(withJSONObject: sample), as: UTF8.self)
    let value = try JSONSerialization.data(withJSONObject: ["id":"r","version":1,"body":body])
    let data = try JSONDecoder().decode(ArchiveDetail.self, from:value)
    precondition(data.sections.count == 4 && data.sections[0].contains("合成问题") && data.sections[1].contains("合成结果"))
    for bad in [["id":"other","version":1,"body":body], ["id":"r","version":2,"body":body],
                ["id":"r","version":1,"body":"{}"]] as [[String:Any]] {
      let bytes = try JSONSerialization.data(withJSONObject: bad)
      precondition((try? JSONDecoder().decode(ArchiveDetail.self, from: bytes)) == nil)
    }

    let store = Store()
    for code in [401, 403] {
      store.account = "fixture"
      store.monitor = v
      store.alertChanges = ["fixture"]
      store.accountPage = 2
      let session = store.sessionID
      for tab in [SectionID.intelligent, .activity] {
        store.go(tab)
        let view = NSHostingView(rootView: VStack { IntelligencePanel() }.environmentObject(store).frame(width: 740))
        precondition(view.fittingSize.height > 0)
      }
      store.fail(LocalError(code: code, text: "已注销"))
      precondition(store.account == nil && store.monitor == nil && store.sessionID != session)
      precondition(store.accountPage == 1 && store.alertChanges.isEmpty)
    }
    print("snapshot, navigation, native views, detail, identity and session checks OK")
  }
}
