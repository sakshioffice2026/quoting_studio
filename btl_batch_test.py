import argparse
import csv
import json
import os
import sys
import time

REPO = r"d:\Quoting Studio\quoting_studio"
sys.path.insert(0, REPO)

import cv2  # noqa: E402

from app.services.btl import enhancer, pipeline  # noqa: E402

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
CORNER_KEYS = ("tl", "tr", "br", "bl")


def load_corners(path):
    with open(path, "r", encoding="utf-8") as handle:
        raw = json.load(handle)
    out = {}
    for name, c in raw.items():
        out[name] = {k: (float(c[k][0]), float(c[k][1])) for k in CORNER_KEYS}
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--photos", required=True)
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--corners", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--enhance", action="store_true")
    parser.add_argument("--strengths", default="0.25,0.35,0.45")
    parser.add_argument("--no-sam", action="store_true")
    parser.add_argument("--no-lama", action="store_true")
    parser.add_argument("--shadow", type=float, default=1.0)
    parser.add_argument("--reflection", type=float, default=1.0)
    parser.add_argument("--grain", type=float, default=1.0)
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)

    with open(args.overlay, "rb") as handle:
        overlay_png = handle.read()

    corners_map = load_corners(args.corners)
    strengths = [float(s) for s in args.strengths.split(",") if s.strip()]
    options = {"shadow": args.shadow, "reflection": args.reflection, "grain": args.grain}

    photos = sorted(
        f for f in os.listdir(args.photos)
        if os.path.splitext(f)[1].lower() in IMAGE_EXT
    )

    rows = []
    for name in photos:
        stem = os.path.splitext(name)[0]
        corners = corners_map.get(name) or corners_map.get(stem)
        if corners is None:
            rows.append([name, "no_corners", "", "", ""])
            print(f"SKIP  {name}: no corners")
            continue

        photo_path = os.path.join(args.photos, name)
        try:
            t0 = time.time()
            result = pipeline.run(
                photo_path, overlay_png, corners, options=options,
                use_sam=not args.no_sam, use_lama=not args.no_lama,
            )
            cpu_s = time.time() - t0
            cv2.imwrite(os.path.join(args.out, f"{stem}_cpu.png"), result)
            rows.append([name, "ok", "cpu", "", f"{cpu_s:.2f}"])
            print(f"OK    {name}: cpu {cpu_s:.1f}s")
        except Exception as exc:
            rows.append([name, f"error: {exc}", "", "", ""])
            print(f"FAIL  {name}: {exc}")
            continue

        if not args.enhance:
            continue

        quad = [corners[k] for k in CORNER_KEYS]
        for strength in strengths:
            try:
                t0 = time.time()
                enhanced = enhancer.enhance(result, quad, strength=strength)
                secs = time.time() - t0
                cv2.imwrite(os.path.join(args.out, f"{stem}_enh_{strength:.2f}.png"), enhanced)
                rows.append([name, "ok", "enhance", f"{strength:.2f}", f"{secs:.2f}"])
                print(f"OK    {name}: enhance {strength:.2f} {secs:.1f}s")
            except Exception as exc:
                rows.append([name, f"error: {exc}", "enhance", f"{strength:.2f}", ""])
                print(f"FAIL  {name}: enhance {strength:.2f}: {exc}")

    report = os.path.join(args.out, "report.csv")
    with open(report, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["photo", "status", "stage", "strength", "seconds"])
        writer.writerows(rows)

    ok = sum(1 for r in rows if r[1] == "ok" and r[2] == "cpu")
    print(f"Done: {ok}/{len(photos)} photos rendered. Report: {report}")


if __name__ == "__main__":
    main()
