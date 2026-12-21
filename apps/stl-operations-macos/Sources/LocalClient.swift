import Foundation

// One serialized pipe per signed-in app. No HTTP listener or credential on the command line.
final class LocalClient: @unchecked Sendable {
  private let queue = DispatchQueue(label: "org.stl.operations.business", qos: .userInitiated)
  private var worker: Process?
  private var input: FileHandle?
  private var output: FileHandle?
  static let files = Bundle.main.resourceURL!
  static let runtime = URL(
    fileURLWithPath: ProcessInfo.processInfo.environment["STL_NATIVE_RUNTIME"]
      ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
        ".local/share/stl/native-lan-20261122"
      ).path)
  private func start() throws {
    if worker?.isRunning == true { return }
    let process = Process()
    let send = Pipe()
    let receive = Pipe()
    process.executableURL = Self.runtime.appendingPathComponent("runtime/venv/bin/python")
    process.arguments = [
      "-u", "-B", Self.files.appendingPathComponent("bridge.py").path, Self.runtime.path,
    ]
    process.standardInput = send
    process.standardOutput = receive
    process.standardError = FileHandle.nullDevice
    do { try process.run() } catch { throw LocalError(code: 503, text: "找不到本机书库运行环境，请检查书库安装。") }
    worker = process
    input = send.fileHandleForWriting
    output = receive.fileHandleForReading
  }
  func call<T: Decodable>(_ type: T.Type, _ data: [String: Any]) async throws -> T {
    let action = data["name"] as? String ?? ""
    let longCheck =
      action.hasPrefix("trial.") || ["testNas", "activateIndex", "runProbe"].contains(action)
    let bytes = try JSONSerialization.data(withJSONObject: data) + Data([10])
    return try await withCheckedThrowingContinuation { cont in
      queue.async {
        do {
          try self.start()
          guard let process = self.worker, let input = self.input, let output = self.output else {
            throw LocalError(code: 401, text: "请重新登录书库。")
          }
          let timeout = DispatchWorkItem { if process.isRunning { process.terminate() } }
          DispatchQueue.global().asyncAfter(
            deadline: .now() + (longCheck ? 150 : 25), execute: timeout)
          defer { timeout.cancel() }
          try input.write(contentsOf: bytes)
          var answer = Data()
          while answer.last != 10 {
            let chunk = output.availableData
            guard !chunk.isEmpty, answer.count + chunk.count <= 8_000_000 else {
              if process.isRunning { process.terminate() }
              throw LocalError(code: 401, text: "本机书库连接已断开，请重新登录。")
            }
            answer.append(chunk)
          }
          let reply = try JSONDecoder().decode(Reply<T>.self, from: answer)
          if let value = reply.value {
            cont.resume(returning: value)
          } else {
            cont.resume(
              throwing: LocalError(code: reply.code ?? 500, text: reply.error ?? "未收到处理结果。"))
          }
        } catch { cont.resume(throwing: error) }
      }
    }
  }
  func host(hours: Int) async throws -> Host {
    try await Task.detached(priority: .utility) {
      let p = Process()
      let pipe = Pipe()
      p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
      p.arguments = ["-B", Self.files.appendingPathComponent("host.py").path, String(hours)]
      p.standardOutput = pipe
      p.standardError = FileHandle.nullDevice
      try p.run()
      let data = pipe.fileHandleForReading.readDataToEndOfFile()
      p.waitUntilExit()
      guard p.terminationStatus == 0 else {
        throw LocalError(code: 503, text: "未能读取 Mac 资源，请刷新重试。")
      }
      return try JSONDecoder().decode(Host.self, from: data)
    }.value
  }
}
