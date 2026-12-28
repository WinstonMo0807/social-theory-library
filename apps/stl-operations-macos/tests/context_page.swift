import Foundation

@main
enum ContextPageTests {
  static func main() throws {
    let asset = UUID()
    let rev = UUID()
    let row = ContextPage(asset: asset, revision: rev, page: 53)
    let target = try JSONDecoder().decode(ContextPage.self, from: JSONSerialization.data(withJSONObject: [
      "page": 53, "asset": asset.uuidString, "revision": rev.uuidString
    ]))
    precondition(target.url == row.url)
    precondition(row.url?.absoluteString ==
      "https://books.winstonmo.com/reader/\(asset.uuidString.lowercased())?page=53&revision=\(rev.uuidString.lowercased())")
    precondition(ContextPage(asset: asset, revision: rev, page: 0).url == nil)
    precondition(ContextPage(asset: asset, revision: rev, page: 100_000_000).url == nil)
    if let url = row.url { precondition(!isLibraryCitation(url)) }
    print("5 typed reader destination assertions passed")
  }
}
