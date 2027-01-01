"""Without icon templates the overlay downloads them in the background and picks them up without a restart."""
import cv2
import numpy as np

from tools import fetch_assets
from vision.templates import IconMatcher


def test_templates_downloaded_and_reloaded(tmp_path, monkeypatch):
    icons = tmp_path / "icons"
    matcher = IconMatcher(icons)
    assert len(matcher) == 0

    monkeypatch.setattr(fetch_assets.config, "CACHE_DIR", tmp_path / "cache")

    async def fake_run(all_icons, league, say=print, only_missing=False):
        icons.mkdir()
        img = np.zeros((40, 40, 3), np.uint8)
        cv2.circle(img, (20, 20), 12, (0, 200, 255), -1)
        cv2.imwrite(str(icons / "Divine Orb.png"), img)
        return 1
    monkeypatch.setattr(fetch_assets, "run", fake_run)

    fetch_assets.start_icon_templates(matcher, "L").join(5)
    assert len(matcher) == 1
    cell = np.zeros((52, 52, 3), np.uint8)
    cv2.circle(cell, (26, 26), 16, (0, 200, 255), -1)
    assert matcher.match(cell)[0] == "Divine Orb"
    assert fetch_assets.start_icon_templates(matcher, "L") is None      # checked recently: no download


def test_accented_file_name(tmp_path):
    """cv2.imread on Windows does not open such names, so the icon was lost."""
    import cv2
    import numpy as np
    from vision.templates import IconMatcher
    icon = np.zeros((52, 52, 4), np.uint8)
    cv2.circle(icon, (26, 30), 17, (40, 90, 200, 255), -1)
    (tmp_path / "Mórrigan's Insight.png").write_bytes(cv2.imencode(".png", icon)[1].tobytes())
    (tmp_path / "Broken.png").write_bytes(b"")
    m = IconMatcher(tmp_path)
    assert len(m) == 1 and m._state[0] == ["Mórrigan's Insight"]


def test_downloaded_icon_keeps_its_accented_name(tmp_path):
    import cv2
    import numpy as np
    from tools.fetch_assets import _save_png
    png = cv2.imencode(".png", np.full((52, 52, 4), 200, np.uint8))[1].tobytes()
    assert _save_png(png, tmp_path / "Oisín's Oath.png") and not _save_png(b"", tmp_path / "Empty.png")
    assert [p.name for p in tmp_path.iterdir()] == ["Oisín's Oath.png"]
