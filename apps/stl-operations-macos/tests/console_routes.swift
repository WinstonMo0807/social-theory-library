import Foundation

@main
enum ConsoleRouteTests {
  static func main() {
    let id = "00000000-0000-0000-0000-000000000001"
    let root = "http://127.0.0.1:59446/platform/"
    let kb = root + "knowledge-bases/" + id
    precondition(nativeConsoleRoute("kb", knowledgeID: id)?.absoluteString == kb)
    precondition(nativeConsoleRoute("wiki", knowledgeID: id)?.absoluteString == kb + "?tab=wiki")
    precondition(nativeConsoleRoute("models", knowledgeID: nil)?.absoluteString == root + "settings?section=models")
    precondition(nativeConsoleRoute("", knowledgeID: nil)?.absoluteString == root + "knowledge-bases")
    precondition(nativeConsoleRoute("wiki", knowledgeID: nil) == nil)
    precondition(nativeConsoleRoute("kb", knowledgeID: id + "?tab=wiki") == nil)
    precondition(nativeConsoleRoute("desk", knowledgeID: id) == nil)
    precondition(nativeConsoleRoute("edition", knowledgeID: id)?.absoluteString == kb)
    precondition(nativeConsoleRoute("edition", knowledgeID: id + "/") == nil)
    precondition(nativeConsoleRoute("edition", knowledgeID: id, documentID: id)?.absoluteString == kb + "?knowledge_id=" + id)
    precondition(nativeConsoleRoute("edition", knowledgeID: id, documentID: id + "&next=https://other") == nil)
    precondition(nativeConsoleRoute("wiki", knowledgeID: id, documentID: id) == nil)
    let slug = "stl-d2-auto-0123456789abcdef01234567"
    precondition(nativeConsoleRoute("wiki", knowledgeID: id, wikiSlug: slug)?.absoluteString == kb + "?tab=wiki&slug=" + slug)
    precondition(nativeConsoleRoute("edition", knowledgeID: id, wikiSlug: slug) == nil)
    for bad in ["", slug + "&id=2", "stl-d2-auto-0123456789abcdef0123456/", String(slug.dropLast())] {
      precondition(nativeConsoleRoute("wiki", knowledgeID: id, wikiSlug: bad) == nil)
    }
    print("18 routes checked")
  }
}
