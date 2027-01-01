"""ROI calibration on a screenshot.

    python -m tools.calibrate shot.png                  # show all ROIs
    python -m tools.calibrate shot.png expedition_list  # select a new ROI with the mouse
    python -m tools.calibrate shot.png inventory_grid --anchor right

The new values are saved to user_settings.json (in normalized coordinates, so they fit any resolution with the same
aspect ratio/anchor).
"""
from __future__ import annotations

import argparse

import cv2

import config
from core.geometry import Rect, UIScaler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("roi", nargs="?")
    ap.add_argument("--anchor", choices=["center", "left", "right", "stretch", "bottom"], default=None)
    args = ap.parse_args()
    img = cv2.imread(args.image)
    if img is None:
        raise SystemExit(f"cannot read {args.image}")
    h, w = img.shape[:2]
    sc = UIScaler(w, h, config.settings.ui_scale)
    s = config.settings

    if not args.roi:
        vis = img.copy()
        for name in config.DEFAULT_ROIS:
            r = sc.to_px(s.roi(name))
            cv2.rectangle(vis, (r.x, r.y), (r.x2, r.y2), (32, 32, 255), 2)
            cv2.putText(vis, name, (r.x + 3, r.y + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (90, 90, 255), 1, cv2.LINE_AA)
        out = "calibration_preview.png"
        cv2.imwrite(out, vis)
        print("saved", out)
        return

    if args.roi not in config.DEFAULT_ROIS:
        raise SystemExit(f"unknown ROI {args.roi}; known: {', '.join(config.DEFAULT_ROIS)}")
    anchor = args.anchor or s.roi(args.roi).anchor
    x, y, rw, rh = cv2.selectROI(f"select {args.roi} (Enter=ok, c=cancel)", img, showCrosshair=True)
    cv2.destroyAllWindows()
    if rw == 0 or rh == 0:
        print("cancelled")
        return
    nr = sc.to_norm(Rect(int(x), int(y), int(rw), int(rh)), anchor)
    s.rois[args.roi] = nr.to_list()
    s.save()
    print(f"{args.roi} = {nr.to_list()}  -> saved to {config.USER_SETTINGS_FILE.name}")


if __name__ == "__main__":
    main()
