"""Pull the 15 basic poses out of the yoga workbook PDF into la-vie's private content folder.

For each pose: the short description, the Beginner / Intermediate / Advanced instructions, the
cues printed beside the picture, and the picture itself (rendered from the page with the body
text removed, so its labels and cue lines stay).

The output is paid workbook material, so it goes in the data folder (data/content/ locally, then
copied to /volume1/docker/lavie/data/content/ on the NAS), never in the repo:

    <out>/yoga_poses.yaml        "yoga:" section in the format of app/content.py
    <out>/yoga/NN-<name>.png     one picture per pose

Poses are matched to content/yoga.yaml (the public file with the order and warm-ups) by their
workbook number. The tool needs PyMuPDF, which the app itself doesn't:

    pip install pymupdf
    python tools/yoga_to_yaml.py docs/DF_workbook_Final_en-GB.pdf data/content
"""

import re
import sys
from pathlib import Path

import yaml

try:
    import pymupdf
except ImportError:  # pragma: no cover - a hint for the one-off run
    sys.exit("This tool needs PyMuPDF: pip install pymupdf")

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "content" / "yoga.yaml"
POSE_PAGES = range(9, 17)  # 0-based: printed pages 17-32, two facing pages per PDF page
LEVELS = {"BEGINNER", "INTERMEDIATE", "ADVANCED", "INTERMEDIATE & ADVANCED", "ALL LEVELS"}
DPI = 150


def clean(text: str) -> str:
    """Undo the layout: soft hyphens at line ends, hard line breaks, doubled spaces."""
    text = re.sub("\u00ad\\s*\n\\s*", "", text)  # "di\u00ad\nversity" -> "diversity"
    text = text.replace("\u00ad", "")
    text = re.sub(r"(\w-)\s*\n\s*(?=\w)", r"\1", text)  # "rolled-\nup" -> "rolled-up"
    text = re.sub(r"\s*\n\s*", " ", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def chunks(page) -> list[dict]:
    """Text blocks split at the fold: a heading that runs across both pages becomes two chunks."""
    mid = page.rect.width / 2
    out = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        halves: dict[int, list[list[dict]]] = {}
        for line in b["lines"]:
            for side in (0, 1):
                spans = [sp for sp in line["spans"] if ((sp["bbox"][0] + sp["bbox"][2]) / 2 >= mid) == bool(side)]
                if spans and "".join(sp["text"] for sp in spans).strip():
                    halves.setdefault(side, []).append(spans)
        for side, lines in halves.items():
            spans = [sp for line in lines for sp in line]
            rect = pymupdf.Rect(spans[0]["bbox"])
            for sp in spans[1:]:
                rect |= sp["bbox"]
            raw = "\n".join("".join(sp["text"] for sp in line) for line in lines)
            out.append({"side": side, "rect": rect, "size": max(sp["size"] for sp in spans),
                        "font": spans[0]["font"], "text": clean(raw), "raw": raw})
    return out


def kind(c: dict) -> str:
    size, font, text = round(c["size"]), c["font"], c["text"]
    if c["rect"].y0 > 750:
        return "footer"
    if size >= 27:
        return "title"
    if size == 13:
        return "sanskrit"
    if size == 12:
        return "summary"
    if size == 10 and text.upper() in LEVELS:
        return "level"
    if size == 9 and "Fett" in font and text.isdigit():
        return "number"
    if size == 9 and text.upper() == text:
        return "label"  # names printed on the picture ("FORWARD FOLD"): left in the image
    return "text"


def parse_side(cs: list[dict]) -> dict | None:
    by = {k: [c for c in cs if c["kind"] == k] for k in ("number", "title", "sanskrit", "summary", "level", "text")}
    if not by["number"]:
        return None  # the introduction page
    levels = sorted(by["level"], key=lambda c: (c["rect"].x0, c["rect"].y0))
    body: dict[int, list[dict]] = {i: [] for i in range(len(levels))}
    loose = []
    for c in by["text"]:
        # Body text sits under its level heading, in the same column.
        above = [i for i, h in enumerate(levels) if abs(h["rect"].x0 - c["rect"].x0) < 6 and h["rect"].y1 <= c["rect"].y0 + 1]
        if above:
            body[max(above, key=lambda i: levels[i]["rect"].y1)].append(c)
        else:
            loose.append(c)
    # Cues beside the picture are printed a few words per block: join blocks that touch.
    loose.sort(key=lambda c: (c["rect"].y0, c["rect"].x0))
    cues: list[list[dict]] = []
    for c in loose:
        last = cues[-1][-1] if cues else None
        if last and 0 <= c["rect"].y0 - last["rect"].y1 < 4 and abs(c["rect"].x1 - last["rect"].x1) < 40:
            cues[-1].append(c)
        else:
            cues.append([c])
    return {
        "number": int(by["number"][0]["text"]),
        "title": " ".join(c["text"] for c in by["title"]),
        "summary": clean(" ".join(c["text"] for c in sorted(by["summary"], key=lambda c: c["rect"].y0))),
        "levels": [{"level": h["text"].capitalize().replace("& advanced", "& Advanced"),
                    "text": "\n\n".join(c["text"] for c in sorted(body[i], key=lambda c: c["rect"].y0))}
                   for i, h in enumerate(levels)],
        "cues": [clean("\n".join(c["raw"] for c in group)) for group in cues],
        "cue_rects": [c["rect"] for group in cues for c in group],
        "label_rects": [c["rect"] for c in cs if c["kind"] == "label"],
    }


def picture(doc, pno: int, side: int, cs: list[dict], keep: list, out: Path) -> None:
    """Render the pose's picture: images on that side of the spread, with every text block except
    the picture's own labels and cues removed, cropped to the images (and their cues)."""
    tmp = pymupdf.open()
    tmp.insert_pdf(doc, from_page=pno, to_page=pno)
    page = tmp[0]
    half = pymupdf.Rect(0, 0, page.rect.width / 2, page.rect.height) if side == 0 else \
        pymupdf.Rect(page.rect.width / 2, 0, page.rect.width, page.rect.height)
    for c in cs:
        if not any(c["rect"] == r for r in keep):
            page.add_redact_annot(c["rect"], fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    area = None
    for img in page.get_images(full=True):
        for r in page.get_image_rects(img[0]):
            if (r.x0 + r.x1) / 2 < half.x0 or (r.x0 + r.x1) / 2 > half.x1:
                continue
            area = r if area is None else area | r
    if area is None:
        raise RuntimeError(f"no picture found on page {pno + 1}, side {side}")
    for r in keep:
        if half.contains(r):
            area |= r
    clip = (area + (-8, -8, 8, 8)) & half
    # Leave out the thin rule printed under the page heading, above some pictures.
    for d in page.get_drawings():
        r = d["rect"]
        # (A zero-height line is an "empty" rect, so compare coordinates rather than intersects().)
        if r.height < 2 and r.width > 150 and clip.y0 <= r.y0 < 240 and r.x0 < clip.x1 and r.x1 > clip.x0:
            clip.y0 = max(clip.y0, r.y1 + 2)
    page.get_pixmap(clip=clip, dpi=DPI).save(out)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def main(pdf: Path, out_dir: Path) -> None:
    public = {p["number"]: p for p in yaml.safe_load(PUBLIC.read_text(encoding="utf-8"))["yoga"]["poses"]}
    doc = pymupdf.open(pdf)
    img_dir = out_dir / "yoga"
    img_dir.mkdir(parents=True, exist_ok=True)
    found = {}
    for pno in POSE_PAGES:
        cs = chunks(doc[pno])
        for c in cs:
            c["kind"] = kind(c)
        for side in (0, 1):
            pose = parse_side([c for c in cs if c["side"] == side])
            if pose is None:
                continue
            meta = public.get(pose["number"])
            if meta is None:
                raise RuntimeError(f"pose {pose['number']} ({pose['title']}) is not in {PUBLIC.name}")
            image = f"yoga/{pose['number']:02d}-{slug(meta['name'])}.png"
            picture(doc, pno, side, cs, pose["cue_rects"] + pose["label_rects"], out_dir / image)
            found[pose["number"]] = {
                "key": meta["key"],
                "summary": pose["summary"],
                "levels": pose["levels"],
                "cues": pose["cues"],
                "image": image,
            }
            print(f"{pose['number']:2d} {pose['title']}: {len(pose['levels'])} levels, {len(pose['cues'])} cues")
    missing = sorted(set(public) - set(found))
    if missing:
        raise RuntimeError(f"poses not found in the PDF: {missing}")
    data = {"yoga": {"source": f"{pdf.name}, Basic Poses", "poses": [found[n] for n in sorted(found)]}}
    (out_dir / "yoga_poses.yaml").write_text(
        "# Private: pose text and pictures from the yoga workbook (tools/yoga_to_yaml.py). Not for the repo.\n"
        + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110),
        encoding="utf-8",
    )
    print(f"Wrote {out_dir / 'yoga_poses.yaml'} and {len(found)} pictures in {img_dir}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
