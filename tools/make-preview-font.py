"""Rebuild the offline settings-drawer subset with fonttools[woff]."""
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont


FONTS = Path(__file__).resolve().parents[1] / "desktop/static/fonts"
CAPTIONS = "设置深色浅色屏幕亮度轮播间隔旋转角度秒关闭仅电脑预览·°⚡"


def main():
    font = TTFont(FONTS / "NotoSansSC-Sans2.004.ttf", recalcTimestamp=False)
    options = subset.Options()
    options.name_IDs = ["*"]  # Keep the upstream copyright and OFL records.
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(unicodes=set(range(32, 127)) | set(map(ord, CAPTIONS)))
    subsetter.subset(font)
    font.flavor = "woff2"
    font.save(FONTS / "panel-settings.woff2")


if __name__ == "__main__":
    main()
