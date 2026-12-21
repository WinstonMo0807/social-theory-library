import SwiftUI

struct LibraryOverviewFocus: View {
  let data: DeskFocus
  let open: (DeskLink, String) -> Void
  var body: some View {
    ViewThatFits(in: .horizontal) {
      HStack(alignment: .top, spacing: 24) {
        sampling.frame(minWidth: 290, maxWidth: .infinity, alignment: .leading)
        Rectangle().fill(LibraryColor.line).frame(width: 1)
        compilation.frame(minWidth: 185, maxWidth: 250, alignment: .leading)
      }
      VStack(alignment: .leading, spacing: 16) {
        sampling
        Hairline()
        compilation
      }
    }.padding(.vertical, 8).fixedSize(horizontal: false, vertical: true)
  }
  private var sampling: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack(alignment: .firstTextBaseline, spacing: 12) {
        Text("检索抽查").libraryStyle(.section)
        if data.tested > 0 { Text("\(data.passed) / \(data.tested)").libraryStyle(.metric) }
      }
      if data.tested > 0 {
        GeometryReader { g in
          ZStack(alignment: .leading) {
            Capsule().fill(LibraryColor.wash)
            Capsule().fill(LibraryColor.gold).frame(
              width: g.size.width * CGFloat(data.passed) / CGFloat(data.tested))
          }
        }.frame(height: 4).accessibilityHidden(true)
        Text("原句命中同一片段 · " + dateText(data.date)).libraryStyle(.meta).foregroundStyle(
          LibraryColor.muted)
      }
      Button {
        open(data.link, data.tested > data.passed ? "issues" : "")
      } label: {
        HStack {
          Text(
            data.tested == 0
              ? "开始抽查" : data.tested > data.passed ? "\(data.tested-data.passed) 个版本需核对" : "查看逐书结果")
          Spacer()
          Image(systemName: "arrow.right")
        }.libraryStyle(.strong).contentShape(Rectangle())
      }.buttonStyle(.plain).foregroundStyle(LibraryColor.ochre)
    }
  }
  private var compilation: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text("编纂记录").libraryStyle(.section)
      item("\(data.stopped) 次已取消", "runs", filter: "canceled")
      item("\(data.artifacts) 份阶段记录", "artifacts")
      item("\(data.drafts) 条策展草稿", "drafts")
    }
  }
  private func item(_ label: String, _ route: String, filter: String = "") -> some View {
    Button {
      open(DeskLink(route), filter)
    } label: {
      HStack {
        Text(label)
        Spacer()
        Image(systemName: "chevron.right").imageScale(.small)
      }
      .libraryStyle(.ui).contentShape(Rectangle())
    }.buttonStyle(.plain)
  }
}
