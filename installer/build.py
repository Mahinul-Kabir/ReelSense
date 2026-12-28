"""Builds dist/ReelSense-Setup.exe: the app, its own copy of Python and everything it needs in one file.

Run it with the project's Python:  .venv\\Scripts\\python.exe installer\\build.py
It uses the Python and packages of this PC and the C# compiler that comes with Windows.
"""
import compileall
import fnmatch
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
import core  # noqa: E402

PYTHON, PACKAGES = Path(sys.base_prefix), Path(sys.prefix) / "Lib" / "site-packages"
CSC = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
BUILD, DIST = ROOT / "build", ROOT / "dist"
STAGE = BUILD / "ReelSense"

APP = ["app.pyw", "ai.py", "bridge.py", "card.py", "chat_reader.py", "core.py", "floating.py", "widgets.py",
       "app.ico", "platforms.json", "hearing_test.mp4", "extension"]
# Parts of Python that ReelSense and yt-dlp never use
NOT_LIB = ["test", "idlelib", "tkinter", "turtledemo", "turtle.py", "ensurepip", "venv", "pydoc_data", "profiling",
           "_pyrepl", "site-packages", "__pycache__", "lib2to3"]
NOT_DLL = ["_test*", "*test.pyd", "_tkinter*", "tcl*", "libtommath*", "zlib1.dll", "*.ico", "*.cat"]
QT = ["__init__.py", "_config.py", "_git_pyside_version.py", "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd",
      "pyside6.abi3.dll", "Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "msvcp140*.dll", "vcruntime140*.dll",
      "concrt140.dll", "support"]
QT_PLUGINS = ["platforms/qwindows.dll", "styles/*.dll", "imageformats/qjpeg.dll", "imageformats/qwebp.dll",
              "imageformats/qico.dll", "imageformats/qgif.dll"]


def skip(patterns):
    return lambda folder, names: [n for n in names if any(fnmatch.fnmatch(n.lower(), p) for p in patterns)]


def pick(source, target, patterns):
    for pattern in patterns:
        found = list(source.glob(pattern))
        for f in found:
            to = target / f.relative_to(source)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(f, to, ignore=skip(["__pycache__"])) if f.is_dir() else shutil.copy2(f, to)
        if not found and "*" not in pattern and pattern != "support":
            raise SystemExit(f"Missing: {source / pattern}")


def stage():
    # Have comtypes describe Windows' reading functions now, so the app need not do it at every start
    subprocess.run([sys.executable, "-c", "import comtypes.client; comtypes.client.GetModule('UIAutomationCore.dll')"],
                   check=True)
    shutil.rmtree(STAGE, ignore_errors=True)
    pick(ROOT, STAGE / "app", APP)
    python = STAGE / "python"
    pick(PYTHON, python, ["python3.dll", f"python{sys.version_info[0]}{sys.version_info[1]}.dll", "vcruntime140*.dll"])
    top = str(PYTHON / "Lib")
    shutil.copytree(PYTHON / "Lib", python / "Lib",
                    ignore=lambda d, names: skip(NOT_LIB if d == top else ["__pycache__", "test", "tests"])(d, names))
    shutil.copytree(PYTHON / "DLLs", python / "DLLs", ignore=skip(NOT_DLL))
    packages = python / "Lib" / "site-packages"
    pick(PACKAGES / "PySide6", packages / "PySide6", QT)
    pick(PACKAGES / "PySide6" / "plugins", packages / "PySide6" / "plugins", QT_PLUGINS)
    for name, no in (("shiboken6", ["*.pyi", "*.lib", "include", "lib", "vcamp*", "vcomp*"]), ("comtypes", ["test"]),
                     ("yt_dlp", ["__pyinstaller"])):
        shutil.copytree(PACKAGES / name, packages / name, ignore=skip([*no, "__pycache__"]))
    # Compiled now, because the app cannot write in Program Files. Without the date check, as copying changes dates.
    if not compileall.compile_dir(STAGE, quiet=1, workers=0, invalidation_mode=UNCHECKED, stripdir=str(STAGE)):
        raise SystemExit("Some files could not be compiled")
    licenses()


UNCHECKED = __import__("py_compile").PycInvalidationMode.UNCHECKED_HASH


def licenses():
    texts = ["ReelSense contains the following software, each under its own license.\n"
             "Qt and PySide6 are used under the LGPL version 3. Their files are in python\\Lib\\site-packages\\PySide6 and "
             "may be replaced with your own build. Source: https://code.qt.io\n",
             "=== Python ===\n" + (PYTHON / "LICENSE.txt").read_text("utf-8", "replace")]
    for info in sorted(PACKAGES.glob("*.dist-info")):
        name = info.name.split("-")[0]
        if name in ("pyside6_essentials", "comtypes", "yt_dlp"):
            for f in sorted((info / "licenses").rglob("*")):
                if f.is_file():
                    texts.append(f"=== {name}: {f.name} ===\n" + f.read_text("utf-8", "replace"))
    (STAGE / "LICENSES.txt").write_text("\n\n".join(texts), "utf-8")


def compile_cs(source, target, *extra):
    info = BUILD / "version.cs"
    info.write_text('using System.Reflection;\n[assembly: AssemblyTitle("ReelSense")]\n[assembly: AssemblyProduct("ReelSense")]\n'
                    f'[assembly: AssemblyCompany("ReelSense")]\n[assembly: AssemblyVersion("{core.VERSION}.0.0")]\n', "utf-8")
    done = subprocess.run([CSC, "/nologo", "/target:winexe", "/platform:x64", "/optimize", f"/win32icon:{ROOT / 'app.ico'}",
                           f"/out:{target}", *extra, source, info], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stdout)


def main():
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    stage()
    compile_cs(HERE / "launcher.cs", STAGE / "ReelSense.exe")
    window = [f"/win32manifest:{HERE / 'setup.manifest'}", "/reference:System.IO.Compression.dll",
              "/reference:System.IO.Compression.FileSystem.dll", "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll"]
    compile_cs(HERE / "setup.cs", STAGE / "Uninstall.exe", *window)
    if subprocess.run([STAGE / "ReelSense.exe", "--check"], timeout=90).returncode:
        raise SystemExit("The packed app does not start")
    payload, files = BUILD / "payload.zip", [f for f in sorted(STAGE.rglob("*")) if f.is_file()]
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            z.write(f, f.relative_to(STAGE).as_posix())
    setup = DIST / "ReelSense-Setup.exe"
    compile_cs(HERE / "setup.cs", setup, *window, f"/resource:{payload},payload.zip")
    print(f"{setup}  {setup.stat().st_size / 1e6:.0f} MB, installed {sum(f.stat().st_size for f in files) / 1e6:.0f} MB, "
          f"{len(files)} files")


if __name__ == "__main__":
    main()
