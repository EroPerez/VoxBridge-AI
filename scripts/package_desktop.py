"""Package the frozen desktop app for the corresponding native host."""
import argparse
import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile


def version_ok(version):
    return re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?", version) is not None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--bundle", type=Path, default=Path("dist/VoxBridge"))
    parser.add_argument("--output", type=Path, default=Path("release-assets"))
    args = parser.parse_args()
    if not version_ok(args.version):
        parser.error("Use a semantic version such as 0.3.0 or 0.3.0-rc.1")
    src = args.bundle.resolve()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    system = platform.system()
    arch = {"AMD64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine())
    if not arch:
        raise RuntimeError("Unsupported architecture")
    os_name = "macos" if system == "Darwin" else system.lower()
    name = f"VoxBridge-{args.version}-{os_name}-{arch}"
    exe = src / ("VoxBridge.exe" if system == "Windows" else "VoxBridge")
    if not exe.is_file() or not (src / "_internal").is_dir():
        raise RuntimeError("Frozen runtime bundle missing")
    if system == "Windows":
        with zipfile.ZipFile(dest / (name + ".zip"), "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for path in sorted(src.rglob("*")):
                if path.is_file():
                    z.write(path, Path("VoxBridge") / path.relative_to(src))
    elif system == "Linux":
        with tarfile.open(dest / (name + ".tar.gz"), "w:gz", compresslevel=3) as archive:
            archive.add(src, arcname="VoxBridge")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installed = root / "opt/voxbridge"
            installed.parent.mkdir(parents=True)
            shutil.copytree(src, installed, symlinks=True)
            bin_dir = root / "usr/bin"; bin_dir.mkdir(parents=True)
            (bin_dir / "voxbridge").symlink_to("/opt/voxbridge/VoxBridge")
            applications = root / "usr/share/applications"; applications.mkdir(parents=True)
            (applications / "voxbridge.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=VoxBridge\nExec=/opt/voxbridge/VoxBridge\nTerminal=true\nCategories=AudioVideo;Utility;\n")
            control = root / "DEBIAN"; control.mkdir()
            deb_arch = "amd64" if arch == "x64" else "arm64"
            (control / "control").write_text(
                f"Package: voxbridge\nVersion: {args.version.replace('-', '~', 1)}\nArchitecture: {deb_arch}\n"
                "Maintainer: VoxBridge AI\nDepends: libc6 (>= 2.35), ffmpeg, pulseaudio-utils\n"
                "Recommends: bubblewrap, libspeexdsp1, zenity | kdialog\nDescription: VoxBridge local voice assistant\n")
            subprocess.run(["dpkg-deb", "-Zgzip", "-z3", "--root-owner-group", "--build", str(root), str(dest / (name + ".deb"))], check=True)
    elif system == "Darwin":
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app = root / "VoxBridge.app/Contents"
            app.mkdir(parents=True)
            shutil.copytree(src, app / "MacOS", symlinks=True)
            version = args.version.split("-")[0]
            with (app / "Info.plist").open("wb") as file:
                plistlib.dump({"CFBundleExecutable": "VoxBridge", "CFBundleIdentifier": "com.voxbridge.desktop",
                    "CFBundleName": "VoxBridge", "CFBundlePackageType": "APPL",
                    "CFBundleShortVersionString": version, "CFBundleVersion": version,
                    "NSMicrophoneUsageDescription": "VoxBridge processes authorized call audio.",
                    "LSMinimumSystemVersion": "13.0"}, file)
            # Preserve PyInstaller's existing signatures and symlinks. No Developer ID/notarization.
            subprocess.run(["codesign", "--force", "--sign", "-", str(app.parent)], check=True)
            (root / "Applications").symlink_to("/Applications")
            subprocess.run(["hdiutil", "create", "-volname", "VoxBridge", "-srcfolder", str(root),
                            "-format", "UDZO", str(dest / (name + ".dmg"))], check=True)
    else:
        raise RuntimeError("Unsupported host")


if __name__ == "__main__":
    main()
