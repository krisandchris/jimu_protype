"""Quality measurement for the opaque PNG parking example; run with host Pillow."""

import hashlib
import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageStat

if sys.argv[1:] == ["identity"]:
    import PIL

    print(
        json.dumps(
            {
                "pillow": PIL.__version__,
                "code": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            }
        )
    )
else:
    with Image.open(io.BytesIO(sys.stdin.buffer.read())) as source:
        if source.format != "PNG":
            raise ValueError("the parking deployment accepts only PNG")
        src = source.convert("RGBA")
        invisible = src.getchannel("A").histogram()[0] / (src.width * src.height)
        edge_var = ImageStat.Stat(src.convert("L").filter(ImageFilter.FIND_EDGES)).var[
            0
        ]
        print(
            json.dumps(
                {
                    "width": src.width,
                    "height": src.height,
                    "occlusion_ratio": invisible,
                    "usable_area_ratio": 1 - invisible,
                    "blur": 1 / (1 + edge_var),
                }
            )
        )
