import SwiftUI
import UniformTypeIdentifiers

struct NotebookDownload: Decodable {
  let stamp: String
  let keys: [String]
  let markdown: String
}

enum NotebookSelection {
  @MainActor static func destination(_ count: Int) -> URL? {
    let dialog = NSSavePanel()
    dialog.nameFieldStringValue = "STL-引据核读.md"
    dialog.allowedContentTypes = [UTType(filenameExtension: "md") ?? .plainText]
    dialog.message = "导出勾选的 \(count) 份机器稿与原页链接。请使用本机受保护目录中的新文件名。"
    return dialog.runModal() == .OK ? dialog.url : nil
  }

  static func save(_ body: String, to url: URL) throws {
    guard url.isFileURL, url.pathExtension.lowercased() == "md", !body.isEmpty else {
      throw CocoaError(.fileWriteInvalidFileName)
    }
    let fd = Darwin.open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
    guard fd >= 0 else { throw CocoaError(.fileWriteFileExists) }
    let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    try handle.write(contentsOf: Data(body.utf8))
    try handle.close()
  }
}
