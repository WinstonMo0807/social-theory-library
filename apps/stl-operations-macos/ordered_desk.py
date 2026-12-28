"""Current reading checkpoint within the existing authorized chapter catalog."""
from hashlib import sha256
from pathlib import Path

from catalog.services.academic_reading import digest, ensure
from catalog.services.retrieval import reading_progress as rp
from blind_review import BASE, read, verify_directory, last
from context_desk import artifact
from continuous_desk import pieces

SHELF = "226c5635139486eb98b5710eb77bde98e2c94f309afab839e7c8ff11092bf5c7"
LOG = BASE / "ordered.status.jsonl"


def latest():
    log = last(LOG)
    if not log:
        ensure(not LOG.exists() and not LOG.is_symlink(), "missing_progress")
        return None
    verify_directory(BASE / "ordered-queue-1")
    source = read("ordered-queue-1/shelf.json", SHELF)
    ensure(source["protocol"] == sha256(Path(rp.rq.__file__).read_bytes()).hexdigest(), "queue_protocol")
    ensure(log["state"] in {"snapshot", "finished_batch", "paused", "failed"}, "invalid_status")
    data = artifact(log["checkpoint"])
    ensure(data["shelf"] == SHELF and data["counts"] == log["counts"] and
           data["state"] == "review_only" and data["books"].keys() == source["index"].keys(), "wrong_shelf")
    return log, source, data


def compilation(snapshot):
    from catalog.services.research import book_compilation as bc
    from chapter_thread_desk import current
    head = last(BASE / bc.STATUS)
    if not head:
        return None
    parent, inputs = current()
    receipt = artifact(head["checkpoint"])
    origin = receipt["origin"]
    ensure(inputs and origin["preview"] == parent["checkpoint"] and origin["reading"] == snapshot[0]["checkpoint"]
           and origin["shelf"] == SHELF and origin["model"] == snapshot[1]["model"]
           and origin["version"] == bc.VERSION and origin["code"] == bc.signature()
           and receipt["state"] == head["state"] == "private_compilation"
           and head["counts"] == receipt["counts"] and receipt["books"].keys() == snapshot[2]["books"].keys(),
           "stale_compilation")
    return head, receipt


def reading_detail(summary, index, book, rows, preview):
    run = summary["runs"][index]
    count = run["counts"]
    lines = [f'二读 {count["second"]} / {count["lines"]} 句，已初判待二读 {count["need_second"]} 句，'
             f'有 {count["drafts"]} 份待核稿。']
    for phase,_,a,_ in run["gaps"]:
        if phase == "second":
            preview.extend(pieces(book,rows[a].proof,"下一处待二读"))
            break
    if count["second"]:
        lines.append(f'有引据 {count.get("cited",0)} 句，仅作语境初判 {count.get("background",0)} 句，'
                     f'待补读 {count.get("revisit",0)} 句，原文异常 {count.get("anomaly",0)} 句。')
    if index == run["root"]:
        group = next(g for g in summary["groups"] if g["root"] == index)
        c = group["counts"]
        if group["kind"] == "chapter":
            lines.append(f'章内共 {len(group["runs"])} 个区间，初读 {c["first"]} / {c["lines"]} 句，'
                         f'二读 {c["second"]} / {c["lines"]} 句。')
        warnings = {"image_gap":"有页待查图像","missing_heading":"缺标题坐标","nested_chapter":"章内另有章",
                    "separate_descendant":"子节分离","unplaced_parent":"上级未定位","outside_chapter":"章外区间"}
        lines.extend(warnings[k] for k in group["issues"] if k in warnings)
    return "\n".join(lines)


def reopen(snapshot, book, plan, atlas, check, branch=None):
    _, source, data = snapshot
    ed = book.source["edition"]
    idx = source["index"][ed]
    history = artifact(idx["legacy"])
    report = artifact(data["books"][ed])
    queue = artifact(idx["queue"])
    summary = None
    read = artifact
    if branch:
        from catalog.services.research import book_compilation as bc, compilation_receipts
        row = artifact(branch[1]["books"][ed])
        ensure(row["edition"]==ed and row["queue"]==idx["queue"] and row["legacy"]==idx["legacy"]
               and row["ordinal"]==idx["ordinal"], "different_edition")
        entry = row["entry"]
        updated = artifact(entry["ledger"])
        ensure(report["replies"].items() <= updated["replies"].items(), "lost_progress")
        report = updated
        read = compilation_receipts.bound(artifact,report,entry)
        records, _ = bc.oc.replay(book,plan,atlas,queue,report,entry,read,check)
        summary = bc.summarize(atlas,queue,report,records)
        ensure(summary==row["summary"], "different_progress")
    rp.rq.anchors(book, plan, atlas)
    ensure(queue["snapshot"] == idx["snapshot"] == book.snapshot and
           queue["model"] == source["model"] and
           all(plan["parts"][i]["proof"] == s for i, s in history["visited"]) and
           report == rp.project(queue, atlas, history, report["replies"]), "changed_progress")
    loaded = []
    for i, (r, job) in enumerate(zip(report["runs"], queue["runs"], strict=True)):
        check()
        # Validate the route and body of the next pending sentence as well as every claimed answer.
        rebuilt, rows = rp.rq.describe(book, plan, atlas["runs"][i], source["model"], check)
        ensure(rebuilt == job, "changed_run")
        last_read = first_pending = None
        for j, packet in enumerate(job["packets"]):
            k = packet["input"]
            if k in report["replies"]:
                check()
                raw = read(k, report["replies"][k])
                _, labels = rp.inspect_answer(book, job, rows, source["model"], j, raw,
                                              report["replies"][k])
                if first_pending is None:
                    last_read = rows[packet["stop"]-1], labels[-1][1]
            elif first_pending is None:
                ensure(k == r["next_input"], "wrong_resume")
                first_pending = rows[packet["start"]]
        preview = []
        if last_read:
            line, role = last_read
            preview.extend(pieces(book, line.proof, "已读至此 · 机器初判为" + role))
        if first_pending:
            preview.extend(pieces(book, first_pending.proof, "下一处待顺读"))
        c = r["counts"]
        text = (f"窗口共 {c['windows']} 个，已遍历 {c['visited']}，部分遍历 {c['partial']}，"
                f"未遍历 {c['unread']}。已遍历内容均待核。\n"
                f"连续原句已初判 {c['covered']} / {c['sentences']}，还需 {c['pending']} 组初判。")
        if summary is not None:
            text += "\n" + reading_detail(summary,i,book,rows,preview)
        loaded.append((text, preview))
    return loaded


def notice(snapshot):
    state = snapshot[0]["state"]
    return {"failed": "最近一次顺读未通过。显示上次核对的进度。",
            "paused": "顺读已暂停。显示上次核对的进度。"}.get(state, "") + (
        " 窗口数包含旧试读。连续原句单独计，机器初判不确认发言者或学术关系。")


def usages(selected, allowed, manifest, statuses, titles, query, check, load):
    """Scan only selected authorized volumes. Build backlinks from exact current sentences."""
    from catalog.services.retrieval import definition_reading as usage
    from context_desk import LABELS
    verify_directory(BASE / "ordered-queue-1")
    frozen = read("ordered-queue-1/shelf.json", SHELF)
    ensure(frozen["protocol"] == sha256(Path(rp.rq.__file__).read_bytes()).hexdigest(), "protocol")
    books, candidates = {}, []
    for ed in selected:
        check()
        book = load(allowed[ed], statuses, check)
        books[ed] = book
        plan = book.plan(check, 780)
        queue = artifact(frozen["index"][ed]["queue"])
        atlas = artifact(manifest[ed]["atlas"])
        rp.rq.anchors(book, plan, atlas)
        ensure(book.snapshot == queue["snapshot"] and queue["atlas"] == manifest[ed]["atlas"], "revision")
        for run, job in zip(atlas["runs"], queue["runs"], strict=True):
            check()
            lines = list(rp.rq.cr.lines(book, plan, run, check))
            ensure(digest([vars(v) for v in lines]) == job["route"], "stale_sentences")
            candidates.extend(usage.collect(book, lines, run, check))
    notebook, groups = usage.project(candidates, books)
    blocks = []
    kinds = dict(explanation="引号后的解释", naming="名称用法", expression="所谓与解释")
    names = dict(word="原词", marker="用语提示", before="上文", source="原句", after="下文")
    needle = usage.spelling(query)
    for word, ids in sorted(groups.items(), key=lambda pair:(-len(pair[1]), pair[0])):
        if needle and needle not in word:
            continue
        for key in ids:
            check()
            node = notebook.graph.nodes[key]
            ed = node["edition"]
            proofs = [piece for item in node["evidence"]
                      for piece in pieces(books[ed], item["ref"], names[item["role"]])]
            cues = [LABELS[k] for k in node["context_signals"]]
            note = f"所选范围同词形 {len(ids)} 处。发言者、是否采取此义、适用范围均待核。"
            if cues:
                note += " 本句或邻句提示" + "、".join(cues) + "。"
            blocks.append(dict(id=key, title=word+" · "+titles[allowed[ed]["work"]],
                               kind=kinds[node["group"]], text=note, proofs=proofs))
    return blocks
