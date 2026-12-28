#!/usr/bin/env python3
"""Which Macs the built app opens on, read from the programs and libraries inside it: the processors every one of
them has code for, and the oldest macOS all of them were built for.

ELI v3 3.0.199's app had code for Apple chips only and said it ran on macOS 12. On an Intel Mac it was refused at the
first double-click ("not supported on this Mac"), after every check had passed on an Apple-chip runner.

Every ELI product carries this file; ELI v3's tests run it.

usage: python packaging/macos/app_check.py dist/ELI.app --arch arm64 --macos 14.0
       fails when a file has no code for that processor or was built for a newer macOS, or the app does not
       say which macOS it needs (an older one then tells the user, instead of failing inside the app)
"""
from __future__ import annotations

import argparse
import importlib.metadata
import plistlib
import re
import struct
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

CPUS = {0x01000007: "x86_64", 0x0100000C: "arm64", 7: "i386", 12: "arm"}
BUILD_VERSION, VERSION_MIN_MACOSX = 0x32, 0x24

Version = Tuple[int, int]


def _version(packed: int) -> Version:
    return packed >> 16, (packed >> 8) & 0xFF


def _one(data: bytes, at: int) -> Tuple[str, Version]:
    """(processor, oldest macOS) of the 64-bit program or library at that place in the file."""
    cpu, _sub, _kind, commands = struct.unpack_from("<iiII", data, at + 4)
    oldest, place = (0, 0), at + 32
    for _ in range(commands):
        command, size = struct.unpack_from("<II", data, place)
        if command == BUILD_VERSION:
            oldest = _version(struct.unpack_from("<I", data, place + 12)[0])
        elif command == VERSION_MIN_MACOSX:
            oldest = _version(struct.unpack_from("<I", data, place + 8)[0])
        place += size
    return CPUS.get(cpu, hex(cpu)), oldest


def mach_o(path: Path) -> Dict[str, Version]:
    """{processor: oldest macOS} of a program or library; {} for any other file."""
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
            return {}
        data = magic + f.read()
    if magic == b"\xcf\xfa\xed\xfe":
        return dict([_one(data, 0)])
    count = struct.unpack_from(">I", data, 4)[0]
    wide = magic[3] == 0xBF
    if count > 16:   # a Java class starts with the same four bytes, then its version
        return {}
    starts = (struct.unpack_from(">iiQQII" if wide else ">iiIII", data, 8 + i * (32 if wide else 20))[2] for i in range(count))
    return dict(_one(data, at) for at in starts if data[at:at + 4] == b"\xcf\xfa\xed\xfe")


def programs(app: Path) -> Iterator[Tuple[str, Dict[str, Version]]]:
    for path in sorted(Path(app).rglob("*")):
        if path.is_file() and not path.is_symlink():
            has = mach_o(path)
            if has:
                yield path.relative_to(app).as_posix(), has


def made_for(site: Optional[Path] = None) -> Dict[str, Version]:
    """{file: oldest macOS its package's maker names} for the packages installed ready-made. PySide6's binding files
    say 15.0, the SDK they were built with, in a package made and tested for 13. One built here has only what
    its files say: llama.cpp's said 26.0, the build machine's own."""
    out: Dict[str, Version] = {}
    for package in importlib.metadata.distributions(**({"path": [str(site)]} if site else {})):
        tags = [(int(a), int(b)) for a, b in re.findall(r"macosx_(\d+)_(\d+)", package.read_text("WHEEL") or "")]
        if tags and not package.read_text("direct_url.json"):
            out.update({f.as_posix(): min(tags) for f in package.files or ()})
    return out


def refused(app: Path, arch: str, macos: Version, made: Optional[Dict[str, Version]] = None) -> List[str]:
    """Why the app would not open, or not all of it, on a Mac with this processor and macOS."""
    said = made_for() if made is None else made

    def of_its_maker(name: str) -> str:   # PyInstaller's place for it: Contents/Frameworks/faiss/__dot__dylibs/...
        return "/".join(name.split("/")[2:]).replace("__dot__", ".")
    found = [(name, {a: said.get(of_its_maker(name), v) for a, v in has.items()}) for name, has in programs(app)]
    if not found:
        return [f"{app} has no program in it"]
    out = [f"{name} has code for {', '.join(sorted(has))} only, not {arch}" for name, has in found if arch not in has]
    out += [f"{name} was built for macOS {has[arch][0]}.{has[arch][1]}, newer than {macos[0]}.{macos[1]}"
            for name, has in found if arch in has and has[arch] > macos]
    plist = plistlib.loads((Path(app) / "Contents" / "Info.plist").read_bytes())
    says = str(plist.get("LSMinimumSystemVersionByArchitecture", {}).get(arch) or plist.get("LSMinimumSystemVersion"))
    return out + ([] if re.fullmatch(rf"{macos[0]}(\.0?{macos[1]})?", says) else [f"it says it needs macOS {says}, not {macos[0]}.{macos[1]}"])


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description="Which Macs the built app opens on.")
    ap.add_argument("app", type=Path)
    ap.add_argument("--arch", required=True, choices=("arm64", "x86_64"))
    ap.add_argument("--macos", required=True, help="the oldest macOS the app is for, as 14.0")
    args = ap.parse_args(argv)
    major, _, minor = args.macos.partition(".")
    macos = (int(major), int(minor or 0))
    why = refused(args.app, args.arch, macos)
    if why:
        print(f"{args.app} does not open on every {args.arch} Mac with macOS {args.macos}:", file=sys.stderr)
        print("\n".join(f"  {line}" for line in why), file=sys.stderr)
        return 1
    print(f"{args.app}: every program in it runs on {args.arch} from macOS {args.macos}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
