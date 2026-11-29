"""Rebuild the licensed webfont assets with fonttools[woff]. Run from any directory."""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from fontTools import subset
from fontTools.ttLib import TTFont

WEB = Path(__file__).resolve().parents[1]
OUTPUT = WEB / "public/assets/kai"
SOURCE = WEB / "public/fonts/stl-type/wenkai-regular.woff2"


def build(job):
    source, points = job
    font = TTFont(source, recalcTimestamp=False)
    options = subset.Options()
    options.name_IDs = ["*"]
    selector = subset.Subsetter(options=options)
    selector.populate(unicodes=points)
    selector.subset(font)
    font.flavor = "woff2"
    from io import BytesIO
    buf = BytesIO()
    font.save(buf)
    data = buf.getvalue()
    name = "kai-" + sha256(data).hexdigest()[:24] + ".woff2"
    (OUTPUT / name).write_bytes(data)
    output_font = TTFont(BytesIO(data))
    mapped = {code for table in output_font["cmap"].tables if table.isUnicode() for code in table.cmap}
    assert set(points) <= mapped, sorted(set(points) - mapped)
    ranges = []
    for _, group in groupby(enumerate(sorted(points)), lambda pair: pair[1] - pair[0]):
        values = [point for _, point in group]
        ranges.append(f"U+{values[0]:X}" + (f"-{values[-1]:X}" if len(values) > 1 else ""))
    return f'@font-face{{font-family:"STL Reading Kai";src:url("/assets/kai/{name}") format("woff2");font-weight:400;font-style:normal;font-display:swap;unicode-range:{",".join(ranges)}}}'


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    font = TTFont(SOURCE, recalcTimestamp=False)
    points = set(font.getBestCmap())
    freq = Counter()
    for folder in ("app", "components", "lib"):
        for file in sorted((WEB / folder).rglob("*")):
            if file.suffix in (".ts", ".tsx") and "generated" not in str(file):
                freq.update(map(ord, file.read_text()))
    common = sorted(points & freq.keys(), key=lambda p: (-freq[p], p))
    rare = sorted(points - set(common))
    groups = [common[i:i+256] for i in range(0,len(common),256)]
    groups += [rare[i:i+512] for i in range(0,len(rare),512)]
    assert sum(map(len,groups)) == len(points)
    with TemporaryDirectory() as directory:
        source = Path(directory) / "source.ttf"
        font.flavor = None
        font.save(source)
        with ProcessPoolExecutor(max_workers=2) as pool:
            rules = list(pool.map(build, ((source, group) for group in groups)))
    (WEB / "public/fonts/stl-type/kai-faces-v41.css").write_text("\n".join(rules) + "\n")
    print(f"{len(groups)} subsets cover all {len(points)} Unicode code points")


if __name__ == "__main__":
    main()
