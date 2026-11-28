"""Isolated librsvg/Cairo worker. Its Python and native libraries belong to the host."""

import hashlib
import io
import json
import subprocess
import sys
import zlib
from importlib import import_module
from pathlib import Path


def raster(original: bytes, overlay: bytes) -> bytes:
    gi = import_module("gi")
    gi.require_version("Rsvg", "2.0")
    rsvg = import_module("gi.repository.Rsvg")
    cairo = import_module("cairo")
    image = import_module("PIL.Image")
    with image.open(io.BytesIO(original)) as source:
        if source.format != "PNG":
            raise ValueError("N04 source must be the original PNG")
        canvas = source.convert("RGBA")
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *canvas.size)
    rect = rsvg.Rectangle()
    rect.x, rect.y = 0, 0
    rect.width, rect.height = canvas.size
    handle = rsvg.Handle.new_from_data(overlay)
    handle.render_document(cairo.Context(surface), rect)
    alpha = io.BytesIO()
    surface.write_to_png(alpha)
    alpha.seek(0)
    with image.open(alpha) as marks:
        marked = image.alpha_composite(canvas, marks.convert("RGBA")).convert("RGB")
    result = io.BytesIO()
    marked.save(result, format="PNG", compress_level=6, optimize=False)
    return result.getvalue()


def fingerprint() -> dict[str, str]:
    gi = import_module("gi")
    gi.require_version("Rsvg", "2.0")
    gi.require_version("Pango", "1.0")
    rsvg = import_module("gi.repository.Rsvg")
    font = Path(
        subprocess.check_output(
            ["fc-match", "-f", "%{file}", "Times New Roman"], text=True
        )
    )
    # Fingerprint actual glyph rendering, including fontconfig substitution and hints.
    image = import_module("PIL.Image")
    sample = io.BytesIO()
    image.new("RGB", (160, 40)).save(sample, format="PNG")
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 40">'
        b'<text x="2" y="22" fill="white">OG0123456789</text></svg>'
    )
    return {
        "cairo": str(import_module("cairo").cairo_version_string()),
        "pango": str(import_module("gi.repository.Pango").version_string()),
        "rsvg": f"{rsvg.MAJOR_VERSION}.{rsvg.MINOR_VERSION}.{rsvg.MICRO_VERSION}",
        "pillow": str(import_module("PIL").__version__),
        "zlib": zlib.ZLIB_RUNTIME_VERSION,
        "font_sha256": hashlib.sha256(font.read_bytes()).hexdigest(),
        "glyph_probe_sha256": hashlib.sha256(
            raster(sample.getvalue(), svg)
        ).hexdigest(),
        "worker_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "codec": "PNG/RGB/compress_level=6/optimize=false",
    }


def main() -> None:
    if sys.argv[1:] == ["fingerprint"]:
        print(json.dumps(fingerprint(), sort_keys=True))
    elif sys.argv[1:] == ["render"]:
        raw = sys.stdin.buffer.read()
        size = int.from_bytes(raw[:8], "big")
        if not 0 < size < len(raw) - 8:
            raise ValueError("invalid original/overlay framing")
        sys.stdout.buffer.write(raster(raw[8 : 8 + size], raw[8 + size :]))
    else:
        raise SystemExit("expected fingerprint or render")


if __name__ == "__main__":
    main()
