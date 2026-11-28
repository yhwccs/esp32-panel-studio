"""Pinned source of the redistributable display font masks."""
import argparse
from hashlib import sha256
from pathlib import Path


FONT_SHA256 = "d68bafcb48a2707749396aa12bbbd833cb70401f3a9a689fd2902c7e0d295964"
FONT_NOTICE = [
    "// Noto Sans SC 2.004. Copyright 2014-2021 Adobe, with Reserved Font Name 'Source'.",
    "// Font data license: SIL OFL 1.1. See firmware/licenses/NotoSansSC-OFL.txt.",
]


def source_font(description):
    parser = argparse.ArgumentParser(description=description)
    default = Path(__file__).resolve().parents[1] / "desktop/static/fonts/NotoSansSC-Sans2.004.ttf"
    parser.add_argument("font", type=Path, nargs="?", default=default, help="NotoSansSC-VF.ttf from the Sans2.004 release")
    path = parser.parse_args().font
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != FONT_SHA256:
        parser.error(f"Expected the bundled Noto Sans SC Sans2.004 font (SHA-256 {FONT_SHA256}).")
    return str(path)
