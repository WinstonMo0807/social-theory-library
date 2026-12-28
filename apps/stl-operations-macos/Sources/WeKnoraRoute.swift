import Foundation

// Only native pages exercised on the isolated loopback console. No bearer in URLs.
func nativeConsoleRoute(_ section: String, knowledgeID: String?, documentID: String? = nil, wikiSlug: String? = nil) -> URL? {
  let root = "http://127.0.0.1:59446/platform/"
  if documentID != nil && section != "edition" { return nil }
  if let slug = wikiSlug {
    guard section == "wiki", slug.utf8.count == 36, slug.hasPrefix("stl-d2-auto-"),
          slug.suffix(24).allSatisfy({ "0123456789abcdef".contains($0) }) else { return nil }
  }
  switch section {
  case "":
    return URL(string: root + "knowledge-bases")
  case "models":
    return URL(string: root + "settings?section=models")
  case "kb", "wiki", "edition":
    guard let id = knowledgeID, let uuid = UUID(uuidString: id) else { return nil }
    var suffix = section == "wiki" ? "?tab=wiki" : ""
    if let slug = wikiSlug { suffix += "&slug=" + slug }
    if let documentID {
      guard let doc = UUID(uuidString: documentID) else { return nil }
      suffix = "?knowledge_id=" + doc.uuidString.lowercased()
    }
    return URL(string: root + "knowledge-bases/" + uuid.uuidString.lowercased() + suffix)
  default:
    return nil
  }
}
