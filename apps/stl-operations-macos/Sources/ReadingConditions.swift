import Foundation

// Sampled on refresh in this window only. The live guard uses its own much shorter interval.
struct ReadingConditions: Decodable {
  struct Memory: Decodable {
    let room, stock, written: Int64
  }

  let at: TimeInterval
  let pressure, sync: String
  let memory: Memory?
  struct Scheduler: Decodable {
    let policy: String
    let site, lan, `public`, foreground: Bool?
    struct Recent: Decodable {
      let seconds, samples, low, high, above, warnings, written: Int
      var report: String {
        let delta = written == 0 ? "换出读数按 MiB 取整后持平" : "新增换出约 \(written) MiB"
        return "调度器近 \(seconds) 秒采样 \(samples) 次，余量 \(low)–\(high) MiB。" +
          "其中 \(above) 次达到余量线，\(warnings) 次压力偏高或严重，" + delta + "。"
      }
    }
    struct Activity: Decodable {
      let queued, loaded: Int
      let active, mlxBusy: Bool
      var report: String {
        let job = active ? "有任务执行中" : "调度器当前没有执行任务"
        let busy = mlxBusy ? "，oMLX 忙碌" : ""
        return job + "，\(queued) 项排队，模型驻留 \(loaded) 个" + busy
      }
    }
    var activity: Activity? = nil
    var recent: Recent? = nil
    var report: String {
      let mode = ["auto":"日常平衡","library":"限时书库优先","other":"其他策略"][policy] ?? "状态未知"
      func label(_ x: Bool?) -> String {
        guard let x else { return "未知" }
        return x ? "通过" : "未通过"
      }
      let services = ["调度器" + mode, "站点检查" + label(site), "内网" + label(lan),
              "公网" + label(self.public), "前台服务" + label(foreground)].joined(separator:" · ")
      return [services, activity?.report, recent?.report].compactMap { $0 }.joined(separator: "\n")
    }
  }
  var scheduler: Scheduler? = nil

  func report(since previous: Self?) -> String {
    let level = ["normal":"正常", "warning":"偏高", "critical":"严重"][pressure] ?? "未知"
    let health = ["fresh":"近期检查通过", "failed":"检查失败", "stale":"记录已过期"][sync] ?? "状态未知"
    var parts = ["内存压力" + level, "书库同步" + health]
    if let value = memory {
      parts.append(String(format: "估算余量 %.2f GiB，交换存量 %.2f GiB",
                          Double(value.room)/1073741824, Double(value.stock)/1073741824))
      if value.room >= 0 {
        let available = value.room / 1048576
        let minimum: Int64 = 7680
        if available < minimum {
          parts.append("模型和 Standard 冷启动还差 \(minimum - available) MiB 余量")
        } else {
          parts.append("本次余量达到冷启动线，启动仍需连续 8 次检查及服务预检")
        }
      }
      if let earlier = previous, let from = earlier.memory,
         earlier.at < at, at - earlier.at <= 120, value.written >= from.written {
        let increase = value.written - from.written
        let amount = increase > 0 && increase < 10486 ? "不足 0.01" :
          String(format: "%.2f", Double(increase)/1048576)
        parts.append("两次刷新间 \(Int(at - earlier.at)) 秒，整机新增换出 \(amount) MiB")
      } else {
        parts.append("暂无可比的换出读数")
      }
    } else {
      parts.append("无法读取内存用量")
    }
    return "刷新时" + parts.joined(separator: " · ") + "\n" + (scheduler?.report ?? "调度器状态未知")
  }
}
