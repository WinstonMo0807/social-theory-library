"""Text extraction for small journal PDFs. Run only in a time-limited, isolated subprocess."""
if __name__ == "__main__":
    import json
    import resource
    import sys
    import pymupdf

    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768*1024*1024, 768*1024*1024))
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(stream=sys.stdin.buffer.read(2500001), filetype="pdf") as doc:
        if doc.needs_pass or doc.page_count > 50 or not doc.permissions & pymupdf.PDF_PERM_COPY:
            raise SystemExit(2)
        pages = []
        for page in doc:
            text = " ".join(page.get_text().split())
            if len(text)>32_000 or sum(map(len,pages))+len(text)>600_000:
                raise SystemExit(3)
            pages.append(text)
            if sys.platform == "darwin" and resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > 384*1024*1024:
                raise SystemExit(3)
    print(json.dumps(pages, ensure_ascii=False))
