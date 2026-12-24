import shutil
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from pkg_extractor_ui import native_theme
from scripts.collect_linux_licenses import find_library_package
from scripts.package_release import ROOT, create_source_archive, hdiutil
from scripts.runtime_files import is_needed


@pytest.mark.parametrize("owned_path", ["original", "resolved", "unknown"])
def test_linux_runtime_license_lookup_resolves_library_symlinks(monkeypatch, owned_path):
    library = Path("/lib/x86_64-linux-gnu/libX11-xcb.so.1")
    resolved = Path("/usr/lib/x86_64-linux-gnu/libX11-xcb.so.1.0.0")
    owner_path = {"original": str(library), "resolved": str(resolved), "unknown": None}[owned_path]
    monkeypatch.setattr(Path, "resolve", lambda self: resolved)

    def query(command, **kwargs):
        assert command[:2] == ["dpkg-query", "-S"]
        found = command[2] == owner_path
        return SimpleNamespace(returncode=0 if found else 1,
                               stdout=f"libx11-xcb1:amd64: {owner_path}\n" if found else "")

    monkeypatch.setattr(subprocess, "run", query)
    if owned_path == "unknown":
        with pytest.raises(RuntimeError, match="No installed package owns"):
            find_library_package(library)
    else:
        assert find_library_package(library) == "libx11-xcb1:amd64"


@pytest.mark.parametrize("owner_listed", [True, False])
def test_linux_runtime_license_lookup_skips_diversions(monkeypatch, owner_listed):
    library = Path("/lib/x86_64-linux-gnu/libreadline.so.8")
    resolved = Path("/usr/lib/x86_64-linux-gnu/libreadline.so.8.2")
    monkeypatch.setattr(Path, "resolve", lambda self: resolved)
    diversion = (f"diversion by libreadline8t64 from: {library}\n"
                 f"diversion by libreadline8t64 to: {library}.usr-is-merged\n")

    def query(command, **kwargs):
        if command[2] == str(resolved):
            return SimpleNamespace(returncode=0, stdout=f"libreadline8t64:amd64: {resolved}\n")
        return SimpleNamespace(returncode=0,
                               stdout=diversion + (f"libreadline8t64:amd64: {library}\n" if owner_listed else ""))

    monkeypatch.setattr(subprocess, "run", query)
    assert find_library_package(library) == "libreadline8t64:amd64"


def test_packages_keep_only_the_qt_files_the_app_loads():
    assert is_needed("PySide6/Qt/plugins/platforms/libqxcb.so", "linux")
    assert is_needed("PySide6/Qt/lib/libQt6Gui.so.6", "linux")
    assert is_needed("PySide6\\plugins\\tls\\qschannelbackend.dll", "win32")
    assert not is_needed("PySide6\\plugins\\tls\\qopensslbackend.dll", "win32")
    assert not is_needed("PySide6\\opengl32sw.dll", "win32")
    assert not is_needed("PySide6/Qt/plugins/tls/libqopensslbackend.dylib", "darwin")
    assert is_needed("libcrypto.so.3", "linux")
    assert not is_needed("libcrypto-3.dll", "win32")
    assert not is_needed("libssl.3.dylib", "darwin")
    assert is_needed("libcryptopp.dylib", "darwin")
    assert not is_needed("PySide6/Qt/plugins/imageformats/libqjpeg.so", "linux")
    assert not is_needed("PySide6/Qt/translations/qtbase_de.qm", "linux")


@pytest.mark.parametrize("platform, asked", [("darwin", [Qt.ColorScheme.Dark]), ("linux", [])])
def test_only_macos_is_asked_for_a_dark_title_bar(monkeypatch, platform, asked):
    requests = []
    application = SimpleNamespace(styleHints=lambda: SimpleNamespace(setColorScheme=requests.append),
                                  platformName=lambda: "offscreen")
    monkeypatch.setattr(native_theme, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(native_theme, "QApplication", SimpleNamespace(instance=lambda: application))
    native_theme.install_native_theme()
    assert requests == asked


def test_source_archive_holds_exactly_the_tracked_files(tmp_path):
    if not (ROOT / ".git").exists() or not shutil.which("git"):
        pytest.skip("Needs a Git checkout.")
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    with zipfile.ZipFile(create_source_archive(tmp_path)) as archive:
        archived = {name.split("/", 1)[1] for name in archive.namelist()}
    assert archived == set(tracked.split("\0")) - {""}


@pytest.mark.parametrize("failures", [0, 2, 3])
def test_hdiutil_is_repeated_while_the_runner_is_busy(monkeypatch, failures):
    calls = []

    def run(command):
        calls.append(command)
        return subprocess.CompletedProcess(command, int(len(calls) <= failures))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("scripts.package_release.time.sleep", lambda seconds: None)
    if failures == 3:
        with pytest.raises(subprocess.CalledProcessError):
            hdiutil("attach", "app.dmg")
    else:
        hdiutil("attach", "app.dmg")
    assert calls == [["hdiutil", "attach", "app.dmg"]] * min(failures + 1, 3)
