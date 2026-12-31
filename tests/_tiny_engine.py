"""A llama-cpp-python of a few lines, for what installs, starts and chooses the engine: a folder, a wheel, and the
source pip builds that wheel from."""
from __future__ import annotations

import os
import zipfile
from pathlib import Path

VERSION = "1.2.3.4"


_ASKED = """
import sys
if "card_check.main(" in " ".join(sys.orig_argv):                               # ELI's card test, in a process of its own
    print('card-check {"cards": ["A card"]}', 'card-check {"step": "0 plain"}',
          'card-check {"step": "0 plain", "got": "%s"}', sep="\\n", flush=True)
    raise SystemExit(0)
"""


def _files(version: str = VERSION, starts: str = "pass", libs=(), card: str = "", package: str = "") -> dict:
    """`package` is what importing it does, `starts` what llama_backend_init() does, `card` what a card does with this
    engine, "" when it finds none."""
    return {"llama_cpp/__init__.py": f'__version__ = "{version}"\n{package}\n' + (_ASKED % card if card else ""),
            "llama_cpp/llama_cpp.py": f"import os\n\n\ndef llama_backend_init():\n    {starts}\n",
            **{f"llama_cpp/lib/{name}": "a library" for name in libs}}


def folder(root: Path, **about) -> Path:
    for name, text in _files(**about).items():
        (Path(root) / name).parent.mkdir(parents=True, exist_ok=True)
        (Path(root) / name).write_text(text, encoding="utf-8")
    return Path(root)


def wheel(path: Path, **about) -> Path:
    version = about.get("version", VERSION)
    info = f"llama_cpp_python-{version}.dist-info"
    with zipfile.ZipFile(path, "w") as z:
        for name, text in {**_files(**about), f"{info}/METADATA":
                           f"Metadata-Version: 2.1\nName: llama-cpp-python\nVersion: {version}\n",
                           f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: py3-none-any\n",
                           f"{info}/RECORD": ""}.items():
            z.writestr(name, text)
    return Path(path)


def source(packaging: Path, needs: str = "") -> None:
    """A packaging/llama_source.py that prepares this engine's source. Compiled without the setting `needs`, it does not
    start."""
    tiny = Path(packaging) / "tiny"
    tiny.mkdir(parents=True)
    (tiny / "needs.txt").write_text(needs, encoding="utf-8")
    (tiny / "_tiny_engine.py").write_bytes(Path(__file__).read_bytes())
    (tiny / "pyproject.toml").write_text(
        '[build-system]\nrequires = []\nbuild-backend = "_tiny_engine"\nbackend-path = ["."]\n', encoding="utf-8")
    (Path(packaging) / "llama_source.py").write_text(
        "import pathlib, shutil, sys\n"
        f"print({VERSION!r} if sys.argv[1] == '--pin' else shutil.copytree(\n"
        "    pathlib.Path(__file__).parent / 'tiny', pathlib.Path(sys.argv[1]) / 'llama-cpp-python'))\n", encoding="utf-8")


def build_wheel(into, config_settings=None, metadata_directory=None) -> str:
    """pip calls this in the source folder."""
    cmake = os.environ.get("CMAKE_ARGS", "")
    fits = Path("needs.txt").read_text(encoding="utf-8") in cmake
    return wheel(Path(into) / f"llama_cpp_python-{VERSION}-py3-none-any.whl",
                 starts="pass" if fits else f"raise OSError({'compiled with ' + cmake!r})").name
