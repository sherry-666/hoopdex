"""Makes ballstats/share_assets: the fonts of the share pictures, cut down to the characters share.py writes.

    pip install fonttools
    python scripts/share_assets.py <folder with Bangers.ttf Orbitron.ttf ZCOOLKuaiLe.ttf NotoSansSC.ttf>

The four fonts come from Google Fonts (SIL Open Font License); Orbitron in weight 900 and Noto Sans SC in weight 700.
The PNG files there are web/public/logo.svg and web/public/models/*.svg at 192 pixels.
"""

import string
import sys
from pathlib import Path

from fontTools import subset

from ballstats import seo, share

chars = set(string.printable.strip() + " ·’") | {c for names in seo.TEAMS.values() for name in names for c in name}
for texts in share.TEXT.values():
    for text in texts.values():
        chars |= set("".join(text))
for name in ("Bangers", "Orbitron", "ZCOOLKuaiLe", "NotoSansSC"):
    options = subset.Options(layout_features=["kern"], name_IDs=[0, 1, 2, 13, 14])
    font = subset.load_font(Path(sys.argv[1]) / f"{name}.ttf", options)
    cut = subset.Subsetter(options)
    cut.populate(text="".join(chars))
    cut.subset(font)
    out = share.ASSETS / f"{name}.ttf"
    subset.save_font(font, out, options)
    print(name, out.stat().st_size)
