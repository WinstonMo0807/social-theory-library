"""Build a standalone macOS window that integrates with this Mac's STL runtime."""

import argparse
from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import tempfile
import tarfile
import sys
from urllib.parse import urlsplit
import json

src = Path(__file__).resolve().parent
root = src.parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument(
    "--records-dir",
    type=Path,
    help="Prepare dated reports in this Mac runtime’s private data directory.",
)
parser.add_argument(
    "--serial-review", action="store_true",
    help="Build a non-optimized local validation bundle one Swift source file at a time.",
)
args = parser.parse_args()
if args.serial_review and args.records_dir:
    parser.error("Local review bundles do not install runtime records.")
app = args.output.resolve()
if app.exists():
    raise SystemExit("目标已存在，请另选输出目录。")
app.parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=app.parent) as directory:
    tmp = Path(directory)
    bundle = tmp / app.name
    contents = bundle / "Contents"
    bin_dir, resources = contents / "MacOS", contents / "Resources"
    bin_dir.mkdir(parents=True)
    resources.mkdir()
    # Bundle the backend revision matched to this client. Runtime data and credentials stay on the Mac.
    base = "2338088b9116c68737b1836c9f0fd2cc865021c0"
    packages = ("accounts", "catalog", "common", "config", "distribution", "ingestion", "reading")
    archive = tmp / "backend.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(archive), base, "--",
         *(f"api/{package}" for package in packages),
         "web/public/brand/stl-symbol-20261027.svg"],
        cwd=root, check=True,
    )
    mark = tmp / "LibraryMark.svg"
    with tarfile.open(archive) as files:
        for item in files:
            if not item.isfile():
                continue
            if item.name.endswith(".svg") and item.name.startswith("web/"):
                destination = mark
            elif item.name.endswith(".py"):
                destination = resources / item.name
            else:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(files.extractfile(item).read())
    api = resources / "api"
    for package in packages:
        for source in (src / "api" / package).rglob("*.py"):
            destination = api / source.relative_to(src / "api")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    # Keep the pinned runtime and copy only the pilot read-side helpers.
    for module in ("research_review", "exact_reading", "wiki_match", "academic_exact", "word_survey", "scholarly_context",
                   "context_dossiers", "context_names", "source_reading", "speech_evidence", "speech_links",
                   "speaker_index", "speaker_choice", "report_wiki", "argument_reading",
                   "discourse_reading", "discourse_notes", "wording_passages", "reading_extent",
                   "edition_proofs", "page_witness", "chapter_map", "chapter_reading",
                   "chapter_revisit", "chapter_notes", "clause_review", "chapter_graph", "chapter_gap",
                   "argument_return", "term_navigation", "section_recall", "chapter_routes",
                   "comparison_reading", "continuous_reading", "continuous_notes", "continuous_focus",
                   "continuous_review", "continuous_links", "quotation_scope", "continuous_clauses",
                   "reported_passages", "report_origin", "report_book", "report_introduction", "report_backlinks",
                   "report_margin", "chapter_sequence", "chapter_dialogue", "chapter_questions",
                   "reading_queue", "reading_progress", "definition_reading",
                   "argument_transitions", "argument_evidence", "transition_locations", "chapter_inquiry",
                   "correction_impact", "inquiry_locations", "attribution_scope", "quote_continuation",
                   "ordered_compilation", "ordered_recall", "ordered_review", "review_cues", "claim_witness",
                   "argument_ranges", "argument_paths", "argument_roles", "argument_comparison", "chapter_lookups",
                   "section_notebook", "chapter_threads", "chapter_passages", "route_documents",
                   "chapter_supplement", "ordered_wiki",
                   "reading_routes", "route_search", "excerpt_windows", "excerpt_readback",
                   "reading_dependencies", "parallel_reading", "correction_history", "citation_changes"):
        relative = Path("catalog/services/retrieval") / (module + ".py")
        shutil.copy2(root / "api" / relative, api / relative)
    for module in ("reading_context", "context_reread", "context_backlinks", "book_compilation",
                   "compilation_receipts", "compilation_intake", "subscription_review", "book_review", "selected_notebook", "context_retry", "context_changes", "context_review",
                   "reading_markers", "marker_comparison", "marker_layout", "reading_gaps",
                   "scan_layout", "scan_queue", "scan_worklist", "source_use_impact", "worksheet_sources",
                   "selection_readings", "result_readings", "unseen_sources", "work_mentions", "edition_labels",
                   "worksheet_review", "worksheet_evidence", "repeat_review", "pending_context", "chapter_qualifiers", "source_neighbours",
                   "chapter_followups", "reading_interruptions", "reading_register", "reading_attribution",
                   "reading_sections", "reading_passages", "chapter_arguments", "argument_steps", "argument_history",
                   "book_revisit", "book_wording", "wording_inventory", "sentence_uses", "scope_evidence", "increment_review",
                   "scan_excerpts", "scan_dependencies", "reading_alternatives", "reading_terms", "reading_echoes"):
        relative = Path("catalog/services/research") / (module + ".py")
        shutil.copy2(root / "api" / relative, api / relative)
    for module in ("academic_links", "academic_reading", "academic_wiki", "academic_units", "academic_notebook"):
        relative = Path("catalog/services") / (module + ".py")
        shutil.copy2(root / "api" / relative, api / relative)
    shutil.copy2(root / "api/reading/academic_reference.py", api / "reading")
    shutil.copy2(api / "catalog/services/operations_host.py", resources)
    shutil.copy2(root / "api/distribution/intelligent_budget.py", resources / "ops_meter.py")
    shutil.copy2(root / "api/distribution/intelligent_monitor.py", resources)
    for filename in ("host.py", "bridge.py", "monitor.py", "weknora_control.py", "research_desk.py", "survey_desk.py", "compilation_status.py", "reading_conditions.py", "blind_review.py", "context_desk.py", "voice_review.py", "discourse_desk.py", "wording_desk.py", "edition_desk.py"):
        shutil.copy2(src / filename, resources)
    shutil.copy2(src / "proof_desk.py", resources)
    shutil.copy2(src / "chapter_desk.py", resources)
    shutil.copy2(src / "chapter_catalog.py", resources)
    shutil.copy2(src / "ordered_desk.py", resources)
    shutil.copy2(src / "book_review_desk.py", resources)
    shutil.copy2(src / "increment_desk.py", resources)
    shutil.copy2(src / "evidence_notes_desk.py", resources)
    shutil.copy2(src / "marker_review.py", resources)
    shutil.copy2(src / "scan_followup.py", resources)
    shutil.copy2(src / "scan_page_desk.py", resources)
    shutil.copy2(src / "scan_preview.py", resources)
    shutil.copy2(src / "selection_desk.py", resources)
    shutil.copy2(src / "work_trace_desk.py", resources)
    shutil.copy2(src / "wiki_review_desk.py", resources)
    shutil.copy2(src / "wiki_increment_desk.py", resources)
    shutil.copy2(src / "repeat_desk.py", resources)
    shutil.copy2(src / "ordered_units_desk.py", resources)
    shutil.copy2(src / "route_desk.py", resources)
    shutil.copy2(src / "compiled_sources_desk.py", resources)
    shutil.copy2(src / "argument_ranges_desk.py", resources)
    shutil.copy2(src / "chapter_lookup_desk.py", resources)
    shutil.copy2(src / "section_notebook_desk.py", resources)
    shutil.copy2(src / "chapter_thread_desk.py", resources)
    shutil.copy2(src / "chapter_passage_desk.py", resources)
    shutil.copy2(src / "unit_judgment.py", resources)
    shutil.copy2(src / "transition_desk.py", resources)
    shutil.copy2(src / "inquiry_desk.py", resources)
    shutil.copy2(src / "voice_scope_desk.py", resources)
    shutil.copy2(src / "continuous_desk.py", resources)
    shutil.copy2(src / "passage_desk.py", resources)
    shutil.copy2(src / "sequence_desk.py", resources)
    shutil.copy2(src / "return_desk.py", resources)
    plist = dict(
        CFBundleIdentifier="com.winston.stl.operations.mac",
        CFBundleName="书库运行台",
        CFBundleDisplayName="书库运行台",
        CFBundleExecutable="STLOperations",
        CFBundlePackageType="APPL",
        CFBundleShortVersionString="1.6",
        CFBundleVersion="7",
        CFBundleDevelopmentRegion="zh_CN",
        CFBundleLocalizations=["zh_CN"],
        CFBundleIconFile="Operations",
        LSMinimumSystemVersion="14.0",
        NSHighResolutionCapable=True,
        NSPrincipalClass="NSApplication",
        LSApplicationCategoryType="public.app-category.utilities",
    )
    if args.serial_review:
        plist["STLSerialReview"] = True
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    cmd = [
        "xcrun",
        "swiftc",
        "-swift-version",
        "5",
        "-target",
        os.uname().machine + "-apple-macos14.0",
    ]
    if args.serial_review:
        cmd += ["-Onone", "-j", "1", "-disable-batch-mode", "-num-threads", "1"]
    else:
        cmd += ["-O", "-whole-module-optimization"]
    subprocess.run(
        cmd
        + [str(f) for f in sorted((src / "Sources").glob("*.swift"))]
        + ["-o", str(bin_dir / "STLOperations")],
        check=True,
    )
    shutil.copy2(mark, resources / "LibraryMark.svg")
    (resources / "LibraryMarkNight.svg").write_text(
        mark.read_text().replace('color="#242424"', 'color="#eee9df"')
    )
    png = tmp / "icon.png"
    subprocess.run(["swift", str(src / "Icon.swift"), str(png), str(mark)], check=True)
    icons = tmp / "Operations.iconset"
    icons.mkdir()
    for side in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            n = str(side * scale)
            name = f"icon_{side}x{side}" + ("@2x" if scale == 2 else "") + ".png"
            subprocess.run(
                ["sips", "-z", n, n, str(png), "--out", str(icons / name)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
    subprocess.run(
        [
            "iconutil",
            "-c",
            "icns",
            str(icons),
            "-o",
            str(resources / "Operations.icns"),
        ],
        check=True,
    )
    subprocess.run(
        [
            "codesign",
            "--force",
            "--sign",
            "-",
            "--identifier",
            plist["CFBundleIdentifier"],
            str(bundle),
        ],
        check=True,
    )
    subprocess.run(["codesign", "--verify", "--strict", str(bundle)], check=True)
    bundle.rename(app)
if args.records_dir:
    # Keep local evidence outside both the signed bundle and macOS-protected Documents.
    sys.path.insert(0, str(src / "api"))
    from catalog.services.operations_report_files import REPORTS

    records = args.records_dir.expanduser()
    records.mkdir(parents=True, exist_ok=True, mode=0o700)

    def install_record(name, content):
        with tempfile.NamedTemporaryFile(dir=records, delete=False) as f:
            f.write(content)
        os.replace(f.name, records / name)

    for _, filename, _ in REPORTS.values():
        path = root.parent.parent / "audit" / (filename + ".json")
        if path.is_file():
            install_record(path.name, path.read_bytes())
    trial = root.parent / "social-theory-library-index-recovery/.runtime/services/candidate-58.env"
    if trial.exists():
        url = next(
            (
                s.partition("=")[2].strip().strip(chr(34) + chr(39))
                for s in trial.read_text().splitlines()
                if s.startswith("DATABASE_URL=")
            ),
            "",
        )
        u = urlsplit(url)
        if (
            u.scheme in {"postgres", "postgresql"}
            and u.hostname in {"localhost", "127.0.0.1", "::1"}
            and u.path == "/stl_candidate_58"
            and not u.query
        ):
            # The recovered cluster holds the current subscriptions. The original worktree instance is older.
            directory = (
                records.parent / "private/pre-intelligence-deploy-20261128/candidate-58-recovery/data"
            )
            if (directory / "postmaster.opts").is_file() and u.username:
                import shlex

                args = shlex.split((directory / "postmaster.opts").read_text())
                port = int(args[args.index("-p") + 1])
                install_record(
                    "candidate.json",
                    json.dumps(
                        {"role": u.username, "port": port, "directory": str(directory.resolve())}
                    ).encode(),
                )
print(app)
