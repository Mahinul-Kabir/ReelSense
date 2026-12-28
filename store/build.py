"""Builds dist/ReelSense-Extension.zip for the Chrome Web Store:  .venv\\Scripts\\python.exe store\\build.py

The store gives the extension its own ID, so the "key" that fixes the ID of the unpacked one is left out.
"""
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QBuffer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from widgets import logo_pixmap  # noqa: E402

SIZES = (16, 48, 128)


def icon(size):
    image = logo_pixmap(size).toImage()
    image.setDevicePixelRatio(1)
    if image.width() != size:
        from PySide6.QtCore import Qt
        image = image.scaled(size, size, mode=Qt.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def main():
    app = QGuiApplication([])  # noqa: F841, needed for drawing
    manifest = json.loads((ROOT / "extension" / "manifest.json").read_text("utf-8"))
    manifest.pop("key")
    manifest["icons"] = {str(s): f"icon{s}.png" for s in SIZES}
    target = ROOT / "dist" / "ReelSense-Extension.zip"
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
        for s in SIZES:
            z.writestr(f"icon{s}.png", icon(s))
        for f in sorted((ROOT / "extension").glob("*.js")):
            z.write(f, f.name)
    print(target, manifest["version"])


if __name__ == "__main__":
    main()
