"""Package the frozen desktop app for the corresponding native host.

Asset names follow ``voxbridge-<version>-<os>-<arch>.<ext>`` (the Windows
installer is ``voxbridge-setup-<version>-windows-<arch>.exe``), the same scheme
as the Hex releases: Linux .deb/.rpm/.tar.gz, macOS .dmg/.zip, Windows .zip and
an optional single-file portable .exe.
"""
import argparse
from pathlib import Path
import platform
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import zipfile

ARCHES = {"AMD64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64", "ARM64": "arm64"}
DEB_ARCH = {"x64": "amd64", "arm64": "arm64"}
RPM_ARCH = {"x64": "x86_64", "arm64": "aarch64"}
ICON_SVG = Path(__file__).resolve().parents[1] / "voxbridge/ui/favicon.svg"
DESKTOP_ENTRY = ("[Desktop Entry]\nType=Application\nName=VoxBridge\nExec=/opt/voxbridge/VoxBridge\n"
                 "Terminal=false\nIcon=voxbridge\nStartupWMClass=VoxBridge\nCategories=AudioVideo;Utility;\n")


def version_ok(version):
    return re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?", version) is not None


def asset_base(version, os_name, arch):
    """Common stem of every asset of one platform, e.g. voxbridge-0.3.0-linux-x64."""
    return f"voxbridge-{version}-{os_name}-{arch}"


def rpm_version(version):
    """RPM forbids '-' in Version: pre-releases sort below the final via Release 0.<pre>."""
    base, _, pre = version.partition("-")
    return base, ("0." + re.sub(r"[^A-Za-z0-9.]", ".", pre) if pre else "1")


def rpm_spec(version, arch, stage):
    ver, release = rpm_version(version)
    return f"""%global debug_package %{{nil}}
%global _build_id_links none
%global __os_install_post %{{nil}}
%global __strip /bin/true
Name: voxbridge
Version: {ver}
Release: {release}
Summary: VoxBridge local voice assistant
License: GPL-3.0-or-later
BuildArch: {RPM_ARCH[arch]}
AutoReqProv: no
Requires: pulseaudio-utils
Recommends: ffmpeg
Recommends: speexdsp
%description
VoxBridge compiled desktop distribution (CPython and local inference libraries embedded).
%install
mkdir -p %{{buildroot}}
cp -a {stage}/. %{{buildroot}}/
%files
/opt/voxbridge
/usr/bin/voxbridge
/usr/share/applications/voxbridge.desktop
/usr/share/icons/hicolor/scalable/apps/voxbridge.svg
"""


def stage_linux_tree(src, root):
    installed = root / "opt/voxbridge"
    installed.parent.mkdir(parents=True)
    shutil.copytree(src, installed, symlinks=True)
    bin_dir = root / "usr/bin"; bin_dir.mkdir(parents=True)
    (bin_dir / "voxbridge").symlink_to("/opt/voxbridge/VoxBridge")
    applications = root / "usr/share/applications"; applications.mkdir(parents=True)
    (applications / "voxbridge.desktop").write_text(DESKTOP_ENTRY)
    icons = root / "usr/share/icons/hicolor/scalable/apps"; icons.mkdir(parents=True)
    shutil.copy2(ICON_SVG, icons / "voxbridge.svg")


def build_deb(src, dest, name, version, arch):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        stage_linux_tree(src, root)
        control = root / "DEBIAN"; control.mkdir()
        (control / "control").write_text(
            f"Package: voxbridge\nVersion: {version.replace('-', '~', 1)}\nArchitecture: {DEB_ARCH[arch]}\n"
            "Maintainer: VoxBridge AI\nDepends: libc6 (>= 2.35), ffmpeg, pulseaudio-utils\n"
            "Recommends: bubblewrap, libspeexdsp1, zenity | kdialog\nDescription: VoxBridge local voice assistant\n")
        subprocess.run(["dpkg-deb", "-Zgzip", "-z3", "--root-owner-group", "--build", str(root), str(dest / (name + ".deb"))], check=True)


def build_rpm(src, dest, name, version, arch):
    if not shutil.which("rpmbuild"):
        raise RuntimeError("rpmbuild not found; install the 'rpm' package")
    with tempfile.TemporaryDirectory() as temp:
        top = Path(temp) / "top"
        stage = Path(temp) / "stage"
        stage_linux_tree(src, stage)
        for folder in ("SPECS", "RPMS", "BUILD", "BUILDROOT", "SOURCES", "SRPMS"):
            (top / folder).mkdir(parents=True)
        spec = top / "SPECS/voxbridge.spec"
        spec.write_text(rpm_spec(version, arch, stage))
        subprocess.run(["rpmbuild", "-bb", "--target", RPM_ARCH[arch] + "-linux", "--define", f"_topdir {top}",
                        "--define", "_binary_payload w2.xzdio", str(spec)], check=True)
        built = sorted((top / "RPMS").rglob("*.rpm"))
        if len(built) != 1:
            raise RuntimeError("Expected exactly one RPM")
        shutil.copy2(built[0], dest / (name + ".rpm"))


def build_macos(src, dest, name, version):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        built = src.with_suffix(".app")
        if not built.is_dir():
            raise RuntimeError("PyInstaller application bundle missing")
        shutil.copytree(built, root / "VoxBridge.app", symlinks=True)
        app = root / "VoxBridge.app/Contents"
        short = version.split("-")[0]
        icons = sorted((app / "Resources").glob("*.icns"))
        if len(icons) != 1:
            raise RuntimeError("Expected one application icon in the bundle")
        with (app / "Info.plist").open("wb") as file:
            plistlib.dump({"CFBundleExecutable": "VoxBridge", "CFBundleIdentifier": "com.voxbridge.desktop",
                "CFBundleName": "VoxBridge", "CFBundlePackageType": "APPL", "CFBundleIconFile": icons[0].name,
                "CFBundleShortVersionString": short, "CFBundleVersion": short,
                "NSMicrophoneUsageDescription": "VoxBridge processes authorized call audio.",
                "LSMinimumSystemVersion": "13.0"}, file)
        # Preserve PyInstaller's existing signatures and symlinks. No Developer ID/notarization.
        subprocess.run(["codesign", "--force", "--sign", "-", str(app.parent)], check=True)
        # A .zip of the signed .app is what Homebrew casks and in-place updaters consume.
        subprocess.run(["ditto", "-c", "-k", "--keepParent", str(app.parent), str(dest / (name + ".zip"))], check=True)
        (root / "Applications").symlink_to("/Applications")
        dmg = dest / (name + ".dmg")
        # hdiutil intermittently fails with "Resource busy" on CI macOS
        # runners; clear any partial artifact and retry before giving up.
        for attempt in range(3):
            dmg.unlink(missing_ok=True)
            result = subprocess.run(["hdiutil", "create", "-volname", "VoxBridge", "-srcfolder", str(root),
                                     "-format", "UDZO", str(dmg)], capture_output=True, text=True)
            if result.returncode == 0:
                break
            if attempt == 2:
                raise RuntimeError(f"hdiutil create failed: {result.stderr.strip()[:300]}")
            time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--bundle", type=Path, default=Path("dist/VoxBridge"))
    parser.add_argument("--portable-exe", type=Path,
                        help="Single-file Windows executable to publish as the portable .exe")
    parser.add_argument("--output", type=Path, default=Path("release-assets"))
    parser.add_argument("--asset-suffix", default="",
                        help="Extra stem suffix for variant assets, e.g. -clone for the NeuTTS variant")
    args = parser.parse_args()
    if not version_ok(args.version):
        parser.error("Use a semantic version such as 0.3.0 or 0.3.0-rc.1")
    if args.asset_suffix and not re.fullmatch(r"-[A-Za-z0-9-]*", args.asset_suffix):
        parser.error("Asset suffix must look like -clone")
    src = args.bundle.resolve()
    dest = args.output.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    system = platform.system()
    arch = ARCHES.get(platform.machine())
    if not arch:
        raise RuntimeError("Unsupported architecture")
    os_name = "macos" if system == "Darwin" else system.lower()
    name = asset_base(args.version, os_name, arch) + args.asset_suffix
    exe = src / ("VoxBridge.exe" if system == "Windows" else "VoxBridge")
    if not exe.is_file() or not (src / "_internal").is_dir():
        raise RuntimeError("Frozen runtime bundle missing")
    if system == "Windows":
        with zipfile.ZipFile(dest / (name + ".zip"), "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for path in sorted(src.rglob("*")):
                if path.is_file():
                    z.write(path, Path("VoxBridge") / path.relative_to(src))
        if args.portable_exe:
            if not args.portable_exe.is_file():
                raise RuntimeError("Portable executable missing")
            shutil.copy2(args.portable_exe, dest / (name + ".exe"))
    elif system == "Linux":
        with tarfile.open(dest / (name + ".tar.gz"), "w:gz", compresslevel=3) as archive:
            archive.add(src, arcname="VoxBridge")
        build_deb(src, dest, name, args.version, arch)
        build_rpm(src, dest, name, args.version, arch)
    elif system == "Darwin":
        build_macos(src, dest, name, args.version)
    else:
        raise RuntimeError("Unsupported host")


if __name__ == "__main__":
    main()
