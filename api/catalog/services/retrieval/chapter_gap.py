"""Compare textless RevisionPages to the verified reader PDF, without OCR or exports."""
from hashlib import sha256
from pathlib import Path
import subprocess

from ..academic_reading import ensure

VERSION = "chapter-gap-1"
LONG_EDGE = 1100
INK = bytes(int(n < 180) for n in range(256))


def signature(path):
    s = path.stat()
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def fingerprint(path, root, expected, check):
    source = Path(path).resolve(strict=True)
    ensure(source.is_relative_to(Path(root).resolve(strict=True)) and source.is_file(), "invalid_file")
    before = signature(source)
    h = sha256()
    with source.open("rb") as file:
        while chunk := file.read(1024*1024):
            h.update(chunk)
            if not file.tell() % (8*1024*1024):
                check()
    check()
    ensure(h.hexdigest()==expected and before==signature(source), "changed_file")
    return source, before


def coverage(pixels, width, height):
    ensure(0<width<=LONG_EDGE+2 and 0<height<=LONG_EDGE+2 and
           len(pixels)==width*height, "unsupported_raster")
    mask = pixels.translate(INK)
    x,y = width//10, height//10
    center = sum(mask[j*width+x:(j+1)*width-x].count(1) for j in range(y,height-y))
    return dict(width=width,height=height,dark=mask.count(1),inside=center,
                raster=sha256(pixels).hexdigest())


def poppler(path, number):
    raw = subprocess.run(["pdftoppm","-f",str(number),"-l",str(number),"-singlefile",
                          "-scale-to",str(LONG_EDGE),"-gray","-cropbox",str(path)],
                         stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                         check=True,timeout=12).stdout
    kind, size, depth, pixels = raw.split(b"\n",3)
    ensure(kind==b"P5" and depth==b"255","bad_render")
    return coverage(pixels,*map(int,size.split()))


def inspect(book, path, stamp, pages, check, *, compare=()):
    import fitz
    ensure(pages and sorted(set(pages))==pages and
           all(not book.pages[n-1].text.strip() for n in pages), "wrong_gap")
    controls = [p.number for p in book.pages if len(p.text.strip())>=200][:1]
    values = []
    with fitz.open(path) as pdf:
        ensure(not pdf.needs_pass and pdf.page_count==len(book.pages), "unknown_pdf")
        for n in sorted(set(pages+controls)):
            check()
            p = pdf[n-1]
            revision = book.pages[n-1]
            scale = LONG_EDGE/max(p.rect.width,p.rect.height)
            img = p.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csGRAY,alpha=False)
            data = coverage(img.samples,img.width,img.height)
            text = p.get_text("text")
            data.update(n=n, page=revision.key, page_hash=revision.checksum,
                        control=n in controls, glyphs=len("".join(text.split())),
                        images=len(p.get_images()), vectors=len(p.get_drawings()))
            if n in compare:
                check()
                data["poppler"] = poppler(path,n)
            values.append(data)
            check()
    ensure(signature(path)==stamp,"file_changed")
    return dict(version=VERSION,snapshot=book.snapshot,asset=book.source["asset_hash"],
                backend=list(fitz.version),rows=values)
