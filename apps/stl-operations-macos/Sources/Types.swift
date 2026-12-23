import Foundation

struct Metrics: Decodable {
  var cpu, gpu, memory, capacity, swap, disk_free, disk_total, disk_read_bps,
    disk_write_bps, net_in_bps, net_out_bps: Double?
  var pressure: String?
}
struct Point: Decodable {
  let at: Double
  let cpu, gpu, memory, capacity: Double?
}
struct ServiceProcess: Decodable, Identifiable {
  let key, label, status: String
  let pid: Int?
  let cpu, rss: Double?
  var id: String { key }
}
struct HostEvent: Decodable, Identifiable {
  let id, key, label: String
  let start, last: Double
  let end: Double?
}
struct Host: Decodable {
  let fresh: Bool
  let at: Double?
  let metrics: Metrics?
  let history: [Point]
  let processes: [ServiceProcess]
  let events: [HostEvent]
  let gap_seconds: Double
}
struct Check: Decodable, Identifiable {
  let key, label, status, summary, code: String
  let latency: Int?
  let at: String?
  let stale: Bool
  var id: String { key }
}
struct Executor: Decodable, Identifiable {
  let key, label, status: String
  let at: String?
  let load, capacity: Int?
  var id: String { key }
}
struct Incident: Decodable, Identifiable {
  let id, source, target, episode, label, message, severity, status: String
  let at: String
  let first, last, end, read_at: String?
  let code: String
}
struct EventPage: Decodable {
  let rows: [Incident]
  let page, pages, total, open: Int
}
struct ProgressCount: Decodable {
  let done, total: Int
  let unit: String
}
struct Run: Decodable, Identifiable {
  let id, source, label, title, status, stage, activity, executor: String
  let error_code: String?
  let created, updated, started, ended, heartbeat: String?
  let attempt: Int?
  let progress: ProgressCount?
  var ref: String { source + "/" + id }
}
struct RunPage: Decodable {
  let total, page, pages: Int
  let counts: [String: Int]
  let kinds: [String: String]
  let rows: [Run]
}
struct Summary: Decodable {
  let checked: String
  let checks: [Check]
  let executors: [Executor]
  let events: EventPage
  let tasks: RunPage
}
struct Evidence: Decodable {
  let at, label: String
  let code: String?
}
struct Detail: Decodable {
  let run: Run
  let timeline: [Evidence]
  let metrics: Metrics?
  let sample_at: String?
  let version: String
  let actions: [String]
}
struct Account: Decodable { let name: String }
struct Done: Decodable {}
struct Reply<T: Decodable>: Decodable {
  let value: T?
  let error: String?
  let code: Int?
}
struct LocalError: LocalizedError {
  let code: Int
  let text: String
  var errorDescription: String? { text }
}
enum SectionID: String, CaseIterable, Identifiable {
  case knowledge = "知识总览"
  case index = "RAG 与索引"
  case compilation = "知识编纂"
  case outputs = "知识成果"
  case overview = "运行概览"
  case runs = "后台任务"
  case services = "后台服务"
  case resources = "Mac 资源"
  case events = "告警记录"
  case intelligent = "Intelligent"
  case activity = "账户活动"
  var deskRoot: String? {
    switch self {
    case .knowledge: return "home"
    case .index: return "index"
    case .compilation: return "compile"
    case .outputs: return "outputs"
    default: return nil
    }
  }
  var id: Self { self }
  var icon: String {
    switch self {
    case .knowledge: return "books.vertical"
    case .index: return "square.3.layers.3d"
    case .compilation: return "text.book.closed"
    case .outputs: return "doc.richtext"
    case .overview: return "square.grid.2x2"
    case .runs: return "square.stack.3d.up"
    case .services: return "server.rack"
    case .resources: return "cpu"
    case .events: return "bell"
    case .intelligent: return "gauge.with.dots.needle.50percent"
    case .activity: return "person.2"
    }
  }
}
let labels = [
  "normal": "正常", "healthy": "正常", "critical": "严重", "warning": "警告", "running": "运行中",
  "pending": "排队中", "failed": "失败", "partial": "部分完成", "succeeded": "已完成", "blocked": "等待条件",
  "paused": "已暂停", "canceled": "已取消", "open": "待处理", "resolved": "已恢复", "recovering": "恢复中",
  "unknown": "未知", "stopped": "已停止", "online": "在线", "offline": "离线", "draining": "停止接单",
  "degraded": "服务受限", "info": "提示", "pause": "暂停", "resume": "继续", "retry": "重试", "cancel": "取消任务",
  "recover": "恢复任务", "completed":"完成", "cancelled":"已取消",
]
func label(_ key: String) -> String { labels[key] ?? key }
func percent(_ n: Double?) -> String { n.map { String(format: "%.1f%%", $0) } ?? "未采集" }
func gib(_ n: Double?) -> String {
  n.map { String(format: "%.1f GiB", $0 / 1_073_741_824) } ?? "未采集"
}
func rate(_ n: Double?) -> String {
  n.map { String(format: "%.1f MiB/s", $0 / 1_048_576) } ?? "未采集"
}
private let clockFormat: DateFormatter = {
  let f = DateFormatter()
  f.locale = Locale(identifier: "zh_CN")
  f.dateFormat = "MM-dd HH:mm:ss"
  return f
}()
func dateText(_ epoch: Double?) -> String {
  epoch.map { clockFormat.string(from: Date(timeIntervalSince1970: $0)) } ?? "无记录"
}
func parseDate(_ value: String) -> Date? {
  let f = ISO8601DateFormatter()
  f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
  return f.date(from: value) ?? ISO8601DateFormatter().date(from: value)
}
func dateText(_ string: String?) -> String {
  guard let value = string else { return "无记录" }
  return parseDate(value).map { clockFormat.string(from: $0) } ?? value
}

func residentMemory(_ bytes: Double?) -> String {
  guard let bytes else { return "未采集" }
  return bytes < 1_073_741_824 ? String(format: "%.1f MiB", bytes / 1_048_576) : gib(bytes)
}
