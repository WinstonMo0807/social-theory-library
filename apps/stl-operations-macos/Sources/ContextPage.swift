import Foundation

// A typed destination from the signed-in STL research bridge only.
// No URL, host, query text or authentication material comes from the web view.
struct ContextPage: Decodable {
  let asset: UUID
  let revision: UUID
  let page: Int

  var url: URL? {
    guard (1...99_999_999).contains(page) else { return nil }
    let file = asset.uuidString.lowercased()
    let source = revision.uuidString.lowercased()
    return URL(string: "https://books.winstonmo.com/reader/\(file)?page=\(page)&revision=\(source)")
  }
}
