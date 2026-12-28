import SwiftUI
import UserNotifications

final class Delegate: NSObject, NSApplicationDelegate, UNUserNotificationCenterDelegate {
  func applicationDidFinishLaunching(_ notification: Notification) {
    UNUserNotificationCenter.current().delegate = self
    NSApp.setActivationPolicy(.regular)
    NSApp.activate(ignoringOtherApps: true)
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
  func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
    withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
  ) { completionHandler([.banner, .sound]) }
  func userNotificationCenter(
    _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
    withCompletionHandler completionHandler: @escaping () -> Void
  ) {
    DispatchQueue.main.async {
      NSApp.activate(ignoringOtherApps: true)
      NSApp.windows.first?.makeKeyAndOrderFront(nil)
      NotificationCenter.default.post(name: .openEvents, object: nil)
    }
    completionHandler()
  }
}
@main struct OperationsApp: App {
  @NSApplicationDelegateAdaptor(Delegate.self) var delegate
  @Environment(\.openWindow) private var openWindow
  @StateObject private var store = Store()
  @AppStorage("stlDesktopType") private var family = "balanced"
  @AppStorage("stlDesktopTextSize") private var size = "standard"
  @AppStorage("stlDesktopTheme") private var theme = "system"
  var body: some Scene {
    let type = LibraryType(family: family, size: size)
    Window("书库运行台", id: "operations") {
      Workspace().environmentObject(store).environment(\.libraryType, type).font(type.font(.ui))
        .foregroundStyle(LibraryColor.ink).tint(LibraryColor.ochre).preferredColorScheme(
          theme == "system" ? nil : theme == "dark" ? .dark : .light
        ).frame(minWidth: 800, minHeight: 520)
        .task {
          await store.refresh()
          var cycle = 0
          while !Task.isCancelled {
            do { try await Task.sleep(nanoseconds: 30_000_000_000) } catch { return }
            cycle += 1
            guard NSApp.isActive && NSApp.windows.contains(where: { $0.occlusionState.contains(.visible) })
              || (store.notify && cycle % 4 == 0) else { continue }
            await store.refresh()
            if NSApp.isActive { await store.loadView(poll: true) } else { await store.backgroundMonitor() }
          }
        }
    }.defaultSize(width: 1160, height: 800)
      .commands {
        CommandMenu("排版与外观") {
          Picker("字体", selection: $family) {
            Text("宋体标题与黑体正文").tag("balanced")
            Text("宋体").tag("song")
            Text("黑体").tag("sans")
            Text("楷体").tag("wenkai")
          }
          Picker("文字大小", selection: $size) {
            Text("标准").tag("standard")
            Text("舒适").tag("comfortable")
            Text("大字").tag("large")
          }
          Picker("外观", selection: $theme) {
            Text("跟随系统").tag("system")
            Text("浅色").tag("light")
            Text("深色").tag("dark")
          }
        }
        CommandMenu("工作台") {
          ForEach(Array(SectionID.allCases.prefix(9).enumerated()), id: \.offset) { i, tab in
            Button(tab.rawValue) { store.go(tab) }.keyboardShortcut(
              KeyEquivalent(Character(String(i + 1))), modifiers: .command)
          }
          Button("Intelligent") { store.go(.intelligent) }
          Button("WeKnora 技术管理") { openWindow(id: "weknora") }
          Button("账户活动") { store.go(.activity) }
          Divider()
          Button("刷新") { store.requestRefresh() }.keyboardShortcut("r", modifiers: .command)
        }
      }
    Window("WeKnora 技术管理", id: "weknora") {
      WeKnoraPanel().environmentObject(store).frame(minWidth: 900, minHeight: 600)
    }.defaultSize(width: 1260, height: 840)
  }
}
