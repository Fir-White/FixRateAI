"""Compare PNG captures by relative path without modifying the source folders."""

import argparse
from collections import Counter
import json
from pathlib import Path

from PIL import Image, ImageChops


RESULTS = ("unchanged", "changed", "baseline_only", "candidate_only", "size_mismatch", "read_error")


def png_files(root):
    return {path.relative_to(root).as_posix(): path for path in root.rglob("*")
            if path.suffix.lower() == ".png" and path.is_file()}


def read_png(path):
    with Image.open(path, formats=("PNG",)) as image:
        return image.convert("RGBA")


def save_diff(candidate, changed_mask, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    dark = Image.new("RGB", candidate.size)
    preview = Image.blend(candidate.convert("RGB"), dark, 0.65)
    preview.paste((255, 0, 148), (0, 0, *candidate.size), changed_mask)
    preview.save(path, format="PNG")


def compare_pair(name, baseline, candidate, tolerance, diff_dir):
    try:
        before, after = read_png(baseline), read_png(candidate)
    except (OSError, Image.DecompressionBombError) as error:
        return {"path": name, "status": "read_error", "error": str(error)}

    if before.size != after.size:
        return {"path": name, "status": "size_mismatch", "baseline_size": list(before.size),
                "candidate_size": list(after.size)}

    red, green, blue, alpha = ImageChops.difference(before, after).split()
    max_difference = ImageChops.lighter(ImageChops.lighter(red, green), ImageChops.lighter(blue, alpha))
    changed_mask = max_difference.point([0 if level <= tolerance else 255 for level in range(256)])
    changed = changed_mask.histogram()[255]
    pixels = after.width * after.height
    row = {"path": name, "status": "changed" if changed else "unchanged", "size": list(after.size),
           "total_pixels": pixels, "changed_pixels": changed, "changed_fraction": changed / pixels}
    if changed and diff_dir is not None:
        save_diff(after, changed_mask, diff_dir / name)
        row["diff"] = name
    return row


def compare(baseline, candidate, tolerance, diff_dir):
    before = png_files(baseline)
    after = png_files(candidate)
    frames = []
    for name in sorted(before.keys() | after.keys()):
        if name not in before:
            frames.append({"path": name, "status": "candidate_only"})
        elif name not in after:
            frames.append({"path": name, "status": "baseline_only"})
        else:
            frames.append(compare_pair(name, before[name], after[name], tolerance, diff_dir))
    counts = Counter(frame["status"] for frame in frames)
    return {"baseline": str(baseline), "candidate": str(candidate), "channel_tolerance": tolerance,
            "baseline_count": len(before), "candidate_count": len(after),
            "diff_dir": str(diff_dir) if diff_dir is not None else None,
            "summary": {status: counts[status] for status in RESULTS}, "frames": frames}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="Folder with reviewed reference captures")
    parser.add_argument("candidate", type=Path, help="Folder with captures to compare")
    parser.add_argument("--channel-tolerance", type=int, default=0, metavar="0..255",
                        help="Ignore pixels if all four RGBA channel differences are at most this value")
    parser.add_argument("--report", type=Path, help="Write JSON to a new file. Default: print JSON to stdout")
    parser.add_argument("--diff-dir", type=Path, help="Write changed frames with altered pixels highlighted in a new or empty folder")
    parser.add_argument("--fail-on-change", action="store_true",
                        help="Exit with status 1 for any changed, added, missing, or resized frame")
    args = parser.parse_args()
    if not 0 <= args.channel_tolerance <= 255:
        parser.error("--channel-tolerance must be between 0 and 255")

    baseline, candidate = args.baseline.resolve(), args.candidate.resolve()
    for root in (baseline, candidate):
        if not root.is_dir():
            parser.error(f"Input folder does not exist: {root}")

    report = args.report.resolve() if args.report is not None else None
    diff_dir = args.diff_dir.resolve() if args.diff_dir is not None else None
    for output in (report, diff_dir):
        if output is not None and any(output.is_relative_to(root) for root in (baseline, candidate)):
            parser.error("Output paths must be outside both input folders")
    if report is not None and report.exists():
        parser.error(f"Report already exists: {report}")
    if diff_dir is not None and diff_dir.exists() and (not diff_dir.is_dir() or any(diff_dir.iterdir())):
        parser.error(f"Diff folder must be new or empty: {diff_dir}")

    try:
        result = compare(baseline, candidate, args.channel_tolerance, diff_dir)
        if report is None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            report.parent.mkdir(parents=True, exist_ok=True)
            with report.open("x", encoding="utf-8") as stream:
                json.dump(result, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
    except OSError as error:
        parser.exit(2, f"Unable to write comparison output: {error}\n")

    counts = result["summary"]
    if counts["read_error"]:
        return 2
    return int(args.fail_on_change and any(counts[status] for status in RESULTS if status != "unchanged"))


if __name__ == "__main__":
    raise SystemExit(main())
