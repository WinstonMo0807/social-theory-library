"""Compile the actual Mac desk DTOs. No credentials or response bodies in files."""
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from pressure_guard import TrialGuard, mac_level


def valid(test,issue):
    if not test:
        raise ValueError(issue)


SWIFT = r"""
private func readDesk() -> Int32 {
  let raw = FileHandle.standardInput.readDataToEndOfFile()
  if CommandLine.arguments.contains("--voice") {
    guard let r = try? JSONDecoder().decode(VoiceSample.self,from:raw),
          r.pageTarget.url != nil, !r.exact.isEmpty, r.available.isEmpty,
          (r.scopeReport != nil) == r.saved, r.total > r.index else { return 6 }
    return 0
  }
  guard let value = try? JSONDecoder().decode(DeskSnapshot.self, from: raw) else { return 1 }
  guard !value.stamp.isEmpty, Set(value.shelf.map(\.id)).count == value.shelf.count,
        Set(value.blocks.map(\.id)).count == value.blocks.count else { return 2 }
  let editions = Set(value.shelf.map(\.id))
  for block in value.blocks {
    guard !block.proofs.isEmpty, Set(block.proofs.map(\.key)).count == block.proofs.count else { return 3 }
    if block.kind.hasPrefix("书内跨页追读") {
      guard let origins = block.origins, !origins.isEmpty,
            Set(origins.map(\.id)).count == origins.count,
            block.proofs.first?.role == "同版另一页 · 待核原文" else { return 10 }
      let paths = origins.flatMap(\.paths)
      guard origins.allSatisfy({ !$0.paths.isEmpty && !$0.scope.isEmpty }),
            Set(paths.map(\.id)).count == paths.count,
            paths.allSatisfy({ !$0.proofKeys.isEmpty && Set($0.proofKeys).count == $0.proofKeys.count }),
            Set(paths.flatMap(\.proofKeys)) == Set(block.proofs.dropFirst().map(\.key)) else { return 11 }
    }
    if let detail = block.passageDetail {
      guard block.kind.hasPrefix(detail + " · "), block.id.count == 64,
            block.proofs.contains(where: { $0.role=="另处窗口" }) else { return 9 }
    }
    if let form = block.judgment {
      guard form.size > 0, form.roles.count == 9, !form.grades.isEmpty,
            !form.voices.isEmpty, !form.stances.isEmpty else { return 7 }
      for n in 1...form.size {
        guard block.proofs.contains(where: { $0.role == "分句 \(n)" }) else { return 8 }
      }
    }
    for p in block.proofs {
      guard p.page > 0, editions.contains(p.edition), let url = URL(string: p.url),
            url.scheme == "https", url.host == "books.winstonmo.com" else { return 4 }
    }
  }
  if let next = value.cursor {
    guard editions.contains(next.edition), next.ordinal >= 0, next.stamp?.isEmpty == false else { return 5 }
  }
  return 0
}
exit(readDesk())
"""


def swift():
    src=Path(__file__).resolve().parents[2]/"apps/stl-operations-macos/Sources"
    types=(src/"ResearchDesk.swift").read_text().split("struct ResearchDesk: View {",1)
    selection=(src/"ArgumentReading.swift").read_text().split("private struct ReadingPacket:",1)
    voice=(src/"VoiceReview.swift").read_text().split("struct VoiceReview: View {",1)
    valid(len(voice)==2 and "private struct VoiceSample:" in voice[0],"missing_voice")
    valid(len(types)==len(selection)==2 and "private struct DeskSnapshot:" in types[0] and
          "struct PassageSelection:" in selection[0],"missing_declarations")
    return "\n".join([types[0],voice[0],selection[0],(src/"ContextPage.swift").read_text(),SWIFT])


def build():
    from d2_ordered_read import BASE, desk
    from resource_cycle import inactive
    from d2_voice_cycle import resident
    with TrialGuard(BASE,"decode-types") as guard:
        def check():
            guard.check()
            if desk.request(BASE)!="release":
                raise InterruptedError("held")
        levels=[]
        for _ in range(5):
            check()
            levels.append(mac_level())
            time.sleep(1)
        if levels.count(1)<2 or not set(levels)<={1,2} or resident(check) or not inactive():
            raise InterruptedError("busy")
        folder=Path(tempfile.mkdtemp(prefix="desk-decoder-",dir=BASE))
        source=folder/"main.swift"
        source.write_text(swift())
        binary=folder/"decode"
        print("folder",folder.name,flush=True)
        with (folder/"compile.log").open("xb") as log:
            proc=subprocess.Popen(["swiftc","-j","1","-o",str(binary),str(source)],
                                  start_new_session=True,stdout=log,stderr=log)
            try:
                while proc.poll() is None:
                    check()
                    time.sleep(.3)
            except BaseException:
                if proc.poll() is None:
                    os.killpg(proc.pid,signal.SIGTERM)
                    proc.wait()
                raise
        check()
        valid(proc.returncode==0,"compiler")
        print("decoder",sha256(binary.read_bytes()).hexdigest(),flush=True)


def decode(payload,voice=False):
    # The build-only modules adjust sys.path to the development tree. Never load those in the bundle check.
    from blind_review import BASE
    import compilation_status as desk
    folder=BASE/os.environ["DESK_DECODER"]
    valid(folder.parent==BASE and folder.name.startswith("desk-decoder-"),"folder")
    desk.verify_directory(folder)
    exe=folder/"decode"
    valid(not exe.is_symlink() and (folder/"main.swift").read_text()==swift() and
          sha256(exe.read_bytes()).hexdigest()==os.environ["DESK_BINARY"],"decoder_changed")
    args=[str(exe),"--voice"] if voice else [str(exe)]
    p=subprocess.run(args,input=json.dumps(payload,ensure_ascii=False).encode(),timeout=10,
                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    valid(p.returncode==0,"decode_"+str(p.returncode))


if __name__=="__main__":
    from d2_ordered_read import safe
    safe(build)
