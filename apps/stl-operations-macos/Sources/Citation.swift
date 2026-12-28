import Foundation

// Only explicit reader links may leave the private WK session. Never forward credentials.
func isLibraryCitation(_ url: URL) -> Bool {
  let id = "[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"
  let path = #"^https://books\.winstonmo\.com/reader/\#(id)\?page=[1-9][0-9]{0,7}&anchor=\#(id)&revision=\#(id)\z"#
  return url.absoluteString.range(of: path, options: .regularExpression) != nil
}
