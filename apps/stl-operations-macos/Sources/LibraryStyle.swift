import AppKit
import SwiftUI

// Values follow STL's design, typeface, appearance and brand-identity styles.
enum LibraryColor {
  static func adaptive(_ light: Int, _ dark: Int) -> Color {
    Color(
      nsColor: NSColor(name: nil) { appearance in
        let value = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light
        return NSColor(
          srgbRed: CGFloat((value >> 16) & 255) / 255, green: CGFloat((value >> 8) & 255) / 255,
          blue: CGFloat(value & 255) / 255, alpha: 1)
      })
  }
  static let paper = adaptive(0xf7f4ee, 0x201f1d)
  static let surface = adaptive(0xfdfcf9, 0x292724)
  static let side = adaptive(0xefebe4, 0x25231f)
  static let ink = adaptive(0x1b1b18, 0xeee9df)
  static let text = adaptive(0x343b3c, 0xe8e7e0)
  static let muted = adaptive(0x5c6267, 0xc2c4bd)
  static let line = adaptive(0xd6d1c7, 0x49443c)
  static let wash = adaptive(0xeeeae2, 0x35312b)
  static let gold = adaptive(0xcc9847, 0xd9b568)
  static let ochre = adaptive(0x785b1e, 0xe5c88b)
  static let danger = adaptive(0x993d33, 0xf0a296)
}

enum LibraryRole { case title, section, ui, strong, meta, prose, metric, brandEN, brandCN }

struct LibraryType {
  var family = "balanced"
  var size = "standard"
  var step: CGFloat { size == "large" ? 3 : size == "comfortable" ? 1 : 0 }
  static func installed(_ choices: [String]) -> String {
    choices.first(where: { NSFont(name: $0, size: 16) != nil }) ?? choices.last!
  }
  static let sans = installed([
    "NotoSansSC-Regular", "SourceHanSansSC-Regular", "PingFangSC-Regular",
  ])
  static let serif = installed(["NotoSerifSC-Regular", "SourceHanSerifSC-Regular", "Songti SC"])
  static let kai = installed(["LXGWWenKai-Regular", "Kaiti SC"])
  func font(_ role: LibraryRole) -> Font {
    let heading = family == "sans" ? Self.sans : family == "wenkai" ? Self.kai : Self.serif
    let body = family == "song" ? Self.serif : family == "wenkai" ? Self.kai : Self.sans
    switch role {
    case .title: return .custom(heading, fixedSize: 36 + step).weight(.bold)
    case .section: return .custom(heading, fixedSize: 22 + step).weight(.semibold)
    case .metric: return .custom("Georgia", fixedSize: 34 + step).weight(.medium).monospacedDigit()
    case .brandEN: return .custom("TimesNewRomanPS-BoldMT", fixedSize: 16)
    case .brandCN: return .custom(Self.serif, fixedSize: 22).weight(.bold)
    case .meta: return .custom(body, fixedSize: 14 + step)
    case .ui: return .custom(body, fixedSize: 16 + step)
    case .strong: return .custom(body, fixedSize: 16 + step).weight(.semibold)
    case .prose: return .custom(body, fixedSize: 17 + step)
    }
  }
}
private struct LibraryTypeKey: EnvironmentKey { static let defaultValue = LibraryType() }
extension EnvironmentValues {
  var libraryType: LibraryType {
    get { self[LibraryTypeKey.self] }
    set { self[LibraryTypeKey.self] = newValue }
  }
}
private struct RoleStyle: ViewModifier {
  @Environment(\.libraryType) var type
  let role: LibraryRole
  func body(content: Content) -> some View {
    content.font(type.font(role)).lineSpacing(role == .prose ? 6 : role == .meta ? 3 : 2)
  }
}
extension View {
  func libraryStyle(_ role: LibraryRole) -> some View { modifier(RoleStyle(role: role)) }
}

struct Hairline: View {
  var body: some View {
    Rectangle().fill(LibraryColor.line).frame(height: 1).accessibilityHidden(true)
  }
}

struct LibrarySidebar: View {
  @EnvironmentObject var store: Store
  @Environment(\.colorScheme) var scheme
  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      ScrollView {
        VStack(alignment: .leading, spacing: 16) {
          VStack(spacing: 4) {
            if let url = Bundle.main.url(
              forResource: scheme == .dark ? "LibraryMarkNight" : "LibraryMark",
              withExtension: "svg"),
              let mark = NSImage(contentsOf: url)
            {
              Image(nsImage: mark).resizable().interpolation(.high).scaledToFit().frame(
                width: 62, height: 42
              ).accessibilityHidden(true)
            }
            Text("Social Theory Library").libraryStyle(.brandEN)
            Text("社会理论书库").tracking(1.1).libraryStyle(.brandCN)
          }.frame(maxWidth: .infinity).padding(.vertical, 14).accessibilityElement(
            children: .combine)
          Hairline()
          nav("知识工作", [.knowledge, .index, .compilation, .outputs])
          nav("智能助手", [.intelligent, .activity])
          nav("运行管理", [.overview, .runs, .services, .resources, .events])
        }.padding(.horizontal, 12)
      }
      Hairline()
      if let name = store.account {
        HStack {
          Image(systemName: "person.crop.circle")
          Text(name).lineLimit(1).help(name)
          Spacer()
          Button("退出") { Task { await store.signOut() } }.buttonStyle(.link)
        }.libraryStyle(.meta).padding(12)
      } else {
        Button {
          store.loginSheet = true
        } label: {
          Label("登录书库", systemImage: "person.crop.circle")
        }
        .buttonStyle(.plain).libraryStyle(.ui).padding(14)
      }
    }.background(LibraryColor.side).foregroundStyle(LibraryColor.ink)
      .navigationSplitViewColumnWidth(min: 190, ideal: 205, max: 250)
  }
  private func nav(_ label: String, _ tabs: [SectionID]) -> some View {
    VStack(alignment: .leading, spacing: 3) {
      Text(label).libraryStyle(.meta).foregroundStyle(LibraryColor.muted).padding(.leading, 9)
      ForEach(tabs) { tab in
        let selected = store.tab == tab
        Button {
          store.go(tab)
        } label: {
          HStack(spacing: 10) {
            RoundedRectangle(cornerRadius: 1).fill(selected ? LibraryColor.gold : .clear).frame(
              width: 3, height: 19)
            Image(systemName: tab.icon).frame(width: 20)
            Text(tab.rawValue).libraryStyle(selected ? .strong : .ui)
            Spacer(minLength: 2)
          }.padding(.vertical, 6).padding(.trailing, 6).frame(minHeight: 36).contentShape(
            Rectangle()
          )
          .background(
            selected ? LibraryColor.gold.opacity(0.16) : .clear,
            in: RoundedRectangle(cornerRadius: 4))
        }.buttonStyle(.plain).accessibilityIdentifier("nav-" + tab.icon)
          .accessibilityAddTraits(selected ? .isSelected : [])
      }
    }
  }
}

struct LibraryMetrics: View {
  let values: [DeskMetric]
  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      Hairline()
      LazyVGrid(
        columns: [
          GridItem(.adaptive(minimum: 142, maximum: 240), spacing: 16, alignment: .leading)
        ], alignment: .leading, spacing: 16
      ) {
        ForEach(values.indices, id: \.self) { i in
          VStack(alignment: .leading, spacing: 4) {
            Text(values[i].label).libraryStyle(.meta).foregroundStyle(LibraryColor.muted)
            Text(values[i].value).libraryStyle(.metric).foregroundStyle(LibraryColor.ink)
              .textSelection(.enabled)
          }.frame(maxWidth: .infinity, alignment: .leading)
        }
      }.padding(.vertical, 15)
      Hairline()
    }.accessibilityElement(children: .contain)
  }
}
