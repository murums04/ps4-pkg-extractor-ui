from pathlib import Path
import struct
import sys

import pytest

from pkg_extractor_ui.backend import ExtractionError, extract_package
from tests.fixtures import (make_sfo, write_encrypted_np_pkg, write_hidden_sfo_pkg, write_license_pkg,
                            write_payload_pkg, write_pkg)

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "backend" / ("pkg_extractor.exe" if sys.platform == "win32" else "pkg_extractor")
pytestmark = pytest.mark.skipif(not ENGINE.is_file(), reason="Run scripts/fetch_backend.py first")


@pytest.mark.parametrize(("name", "category", "flags", "relative"), [
    ("ordinary.pkg", "gd", 0, "CUSA00001"),
    ("Grüsse.pkg", "gp", 0x100000, "CUSA00001-patch"),
    ("日本語.pkg", "ac", 0, "CUSA00001/EXAMPLECONTENT01"),
    ("emoji-😀.pkg", "gd", 0, "CUSA00001"),
    ("cannot open.pkg", "gd", 0, "CUSA00001"),
])
def test_actual_engine_metadata_only_package(tmp_path, name, category, flags, relative):
    source = write_pkg(tmp_path, name, category, flags)
    before = source.read_bytes()
    messages = []
    result = extract_package(source, tmp_path / "結果", log=messages.append)
    assert result.name == relative.split("/")[0]
    inside = Path(*Path(relative).parts[1:])
    assert (result / inside / "sce_sys" / "param.sfo").is_file()
    assert sorted(path.name for path in result.iterdir()) == (["EXAMPLECONTENT01"] if category == "ac" else ["sce_sys"])
    assert source.read_bytes() == before
    assert all("\ufffd" not in line for line in messages)


def test_similar_unicode_names_use_selected_input(tmp_path):
    write_pkg(tmp_path, "width-A.pkg", extra_data=b"ASCII_FILE")
    source = write_pkg(tmp_path, "width-Ａ.pkg", extra_data=b"WIDE__FILE")
    result = extract_package(source, tmp_path / "out")
    assert (result / "sce_sys" / str(0x777777)).read_bytes() == b"WIDE__FILE"


def test_each_package_gets_its_own_export_folder(tmp_path):
    first = write_pkg(tmp_path, "Game.pkg", extra_data=b"FIRST_PACKAGE")
    second = write_pkg(tmp_path, "Another game.pkg", extra_data=b"SECOND_PACKAGE")
    export = tmp_path / "export"
    results = [extract_package(source, export) for source in (first, second, first)]
    assert [path.name for path in results] == ["CUSA00001", "CUSA00001 (2)", "CUSA00001 (3)"]
    assert all(path.parent == export for path in results)
    for folder, expected in zip(results, (b"FIRST_PACKAGE", b"SECOND_PACKAGE", b"FIRST_PACKAGE")):
        assert (folder / "sce_sys" / str(0x777777)).read_bytes() == expected
    assert sorted(export.iterdir()) == sorted(results)


def test_actual_engine_license_only_dlc_with_zero_declared_size(tmp_path):
    source = write_license_pkg(tmp_path)
    before = source.read_bytes()
    result = extract_package(source, tmp_path / "export")
    assert result.name == "CUSA00001"
    assert (result / "EXAMPLECONTENT01/sce_sys/param.sfo").is_file()
    assert source.read_bytes() == before


@pytest.mark.parametrize("length", [1, 15, 16, 17, 31, 32, 532])
@pytest.mark.parametrize(("entry_id", "name"), [
    (0x400, "license.dat"),
    (0x401, "license.info"),
    (0x402, "nptitle.dat"),
    (0x403, "npbind.dat"),
])
def test_encrypted_metadata_matches_known_plaintext(tmp_path, length, entry_id, name):
    plaintext = bytes((index * 37 + 11) % 256 for index in range(length))
    source = write_encrypted_np_pkg(tmp_path, plaintext, entry_id)
    before = source.read_bytes()
    outputs = [extract_package(source, tmp_path / "export") for _ in range(2)]
    for output in outputs:
        assert (output / "sce_sys" / name).read_bytes() == plaintext
    assert source.read_bytes() == before


def test_truncated_encrypted_metadata_is_rejected(tmp_path):
    source = write_encrypted_np_pkg(tmp_path, b"known final bytes!", truncate_padding=True)
    before = source.read_bytes()
    with pytest.raises(ExtractionError):
        extract_package(source, tmp_path / "export")
    assert list((tmp_path / "export").iterdir()) == []
    assert source.read_bytes() == before


@pytest.mark.parametrize(("compressed", "size"), [(False, 70001), (True, 70001), (True, 0)])
def test_actual_engine_payload_matches_plaintext(tmp_path, compressed, size):
    source, plaintext = write_payload_pkg(tmp_path, compressed=compressed, size=size)
    before = source.read_bytes()
    result = extract_package(source, tmp_path / "export")
    assert (result / "payload.bin").read_bytes() == plaintext
    assert source.read_bytes() == before


@pytest.mark.parametrize("corruption", ["checksum", "truncated", "short", "metadata"])
def test_corrupt_payload_is_rejected_and_removed(tmp_path, corruption):
    source, _ = write_payload_pkg(tmp_path, corruption=corruption)
    before = source.read_bytes()
    messages = []
    with pytest.raises(ExtractionError, match="Failed to decompress PFS"):
        extract_package(source, tmp_path / "export", log=messages.append)
    assert not any(line.startswith("THE END ") for line in messages)
    assert list((tmp_path / "export").iterdir()) == []
    assert source.read_bytes() == before


def test_payload_output_open_failure_is_rejected(tmp_path, monkeypatch):
    from pkg_extractor_ui import backend

    source, _ = write_payload_pkg(tmp_path)
    original_run = backend.run_extractor

    def obstruct_output(command, source, staging, *args, **kwargs):
        (staging / "CUSA00001/payload.bin").mkdir(parents=True)
        return original_run(command, source, staging, *args, **kwargs)

    monkeypatch.setattr(backend, "run_extractor", obstruct_output)
    with pytest.raises(ExtractionError, match="Failed to open PFS output file"):
        extract_package(source, tmp_path / "export")
    assert list((tmp_path / "export").iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Uses POSIX file-size limits")
@pytest.mark.parametrize(("size", "limit", "message"), [
    (70001, 40000, "Failed to write complete PFS output file"),
    (3001, 3000, "Failed to flush PFS output file"),
])
def test_payload_write_failure_is_rejected(tmp_path, size, limit, message):
    source, _ = write_payload_pkg(tmp_path, size=size)
    command = [sys.executable, "-c", (
        "import os, resource, signal, sys; "
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN); "
        f"resource.setrlimit(resource.RLIMIT_FSIZE, ({limit}, {limit})); "
        "os.execv(sys.argv[1], sys.argv[1:])"
    ), str(ENGINE)]
    with pytest.raises(ExtractionError, match=message):
        extract_package(source, tmp_path / "export", command=command)
    assert list((tmp_path / "export").iterdir()) == []


@pytest.mark.parametrize("failure", ["corrupt", "output"])
def test_native_payload_failure_exits_without_completion(tmp_path, failure):
    import subprocess

    source, _ = write_payload_pkg(tmp_path, corruption="checksum" if failure == "corrupt" else None)
    output = tmp_path / "export"
    if failure == "output":
        (output / "CUSA00001/payload.bin").mkdir(parents=True)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(output)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "Cannot extract PKG file :" in result.stdout
    assert "THE END " not in result.stdout


@pytest.mark.parametrize(("category", "flags", "relative"), [
    ("gd", 0, ""), ("gp", 0x100000, ""), ("ac", 0, "EXAMPLECONTENT01"),
])
def test_nested_unicode_payload_and_directory_controls(tmp_path, category, flags, relative):
    source, plaintext = write_payload_pkg(tmp_path, nested=True, filename="Grüsse_日本😀.bin",
                                          category=category, flags=flags)
    result = extract_package(source, tmp_path / "export")
    assert (result / relative / "Unterordner_日本/Grüsse_日本😀.bin").read_bytes() == plaintext
    assert result.name == ("CUSA00001-patch" if flags else "CUSA00001")


@pytest.mark.parametrize("name", [
    "", ".", "..", "../blocked.bin", "folder/blocked.bin", "folder\\blocked.bin",
    "payload:stream", "bad\0name", "name.", "name ", "CON", "NUL.txt", "COM¹.dat", "COM0", "LPT0.txt",
])
def test_unsafe_payload_name_is_rejected_before_path_use(tmp_path, name):
    source, _ = write_payload_pkg(tmp_path, filename=name)
    with pytest.raises(ExtractionError, match="Invalid PFS"):
        extract_package(source, tmp_path / "export")
    assert list((tmp_path / "export").iterdir()) == []
    assert not (tmp_path / "blocked.bin").exists()


def test_absolute_payload_name_is_rejected_inside_owned_scratch(tmp_path):
    owned_target = tmp_path / "owned-absolute.bin"
    source, _ = write_payload_pkg(tmp_path, filename=str(owned_target))
    with pytest.raises(ExtractionError, match="Invalid PFS"):
        extract_package(source, tmp_path / "export")
    assert not owned_target.exists()
    assert list((tmp_path / "export").iterdir()) == []


@pytest.mark.parametrize("malformed", [
    "negative_length", "oversized_length", "zero_record", "oversized_record",
    "inode", "type", "current_inode", "parent_name",
])
def test_malformed_directory_record_is_rejected(tmp_path, malformed):
    source, _ = write_payload_pkg(tmp_path, malformed=malformed)
    with pytest.raises(ExtractionError, match="Invalid PFS|Incomplete PFS"):
        extract_package(source, tmp_path / "export")
    assert list((tmp_path / "export").iterdir()) == []


@pytest.mark.parametrize(("malformed", "message"), [
    ("pfsc_magic", "PFSC header not found"),
    ("block_size", "Invalid PFSC header"),
    ("data_length", "Invalid PFSC header"),
    ("block_table", "Invalid PFS block table"),
    ("block_span", "Invalid PFS metadata block size"),
    ("block_position", "PFS metadata block exceeds the cached image"),
])
def test_malformed_block_table_is_rejected(tmp_path, malformed, message):
    source, _ = write_payload_pkg(tmp_path, malformed=malformed)
    with pytest.raises(ExtractionError, match=message):
        extract_package(source, tmp_path / "export")
    assert list((tmp_path / "export").iterdir()) == []


@pytest.mark.parametrize("cache_size", [0x30001, 0x7FFFFFFF])
def test_unusual_cache_size_still_extracts(tmp_path, cache_size):
    source, plaintext = write_payload_pkg(tmp_path, cache_size=cache_size)
    result = extract_package(source, tmp_path / "export")
    assert (result / "payload.bin").read_bytes() == plaintext


@pytest.mark.skipif(sys.platform != "linux", reason="Uses the Linux address-space limit")
def test_native_allocation_failure_exits_without_crash(tmp_path):
    import subprocess

    source, _ = write_payload_pkg(tmp_path)
    with source.open("r+b") as stream:
        # The empty tail keeps the large entry inside the file.
        stream.truncate(3 << 30)
        stream.seek(0x1000 + 20)
        stream.write(struct.pack(">I", 1 << 31))
    (tmp_path / "user").mkdir()
    command = [sys.executable, "-c", (
        "import os, resource, sys; "
        "resource.setrlimit(resource.RLIMIT_AS, (1 << 30, 1 << 30)); "
        "os.execv(sys.argv[1], sys.argv[1:])"
    ), str(ENGINE), str(source), str(tmp_path / "export")]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "Cannot extract PKG file : std::bad_alloc" in result.stdout
    assert "THE END " not in result.stdout


def test_native_invalid_directory_exits_without_completion(tmp_path):
    import subprocess

    source, _ = write_payload_pkg(tmp_path, malformed="negative_length")
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(tmp_path / "export")], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "Invalid PFS directory record" in result.stdout
    assert "THE END " not in result.stdout


@pytest.mark.parametrize("invalid", ["title", "dlc"])
def test_native_rejects_unsafe_root_components(tmp_path, invalid):
    import subprocess

    source = write_pkg(tmp_path, category="ac" if invalid == "dlc" else "gd")
    contents = bytearray(source.read_bytes())
    if invalid == "title":
        contents[0x47:0x50] = b"BAD/TITLE"
    else:
        original = b"UP0001-CUSA00001_00-EXAMPLECONTENT01"
        replacement = b"UP0001-CUSA00001_00-" + b"bad/entitlement".ljust(16, b"x")
        contents = contents.replace(original, replacement)
    source.write_bytes(contents)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(tmp_path / "export")], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "Cannot extract PKG file : Invalid" in result.stdout
    assert "THE END " not in result.stdout
    assert not (tmp_path / "export").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Requires unprivileged POSIX symlinks")
def test_native_rejects_output_symlink_inside_owned_scratch(tmp_path):
    import subprocess

    source, _ = write_payload_pkg(tmp_path)
    owned_target = tmp_path / "owned-target"
    owned_target.mkdir()
    output = tmp_path / "export"
    (output / "CUSA00001").mkdir(parents=True)
    (output / "CUSA00001/sce_sys").symlink_to(owned_target, target_is_directory=True)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(output)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "PKG output path escapes extraction root" in result.stdout
    assert "THE END " not in result.stdout
    assert list(owned_target.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Requires unprivileged POSIX symlinks")
@pytest.mark.parametrize(("category", "alias"), [
    ("gd", "CUSA00001"), ("ac", "CUSA00001"),
    ("ac", "CUSA00001/EXAMPLECONTENT01"),
])
def test_native_rejects_package_derived_root_alias(tmp_path, category, alias):
    import subprocess

    source = write_pkg(tmp_path, category=category)
    owned_target = tmp_path / "owned-target"
    owned_target.mkdir()
    output = tmp_path / "export"
    link = output / alias
    link.parent.mkdir(parents=True)
    link.symlink_to(owned_target, target_is_directory=True)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(output)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "Unsafe package output folder" in result.stdout
    assert "THE END " not in result.stdout
    assert list(owned_target.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="Requires unprivileged POSIX symlinks")
def test_native_allows_user_selected_output_base_alias(tmp_path):
    import subprocess

    source, plaintext = write_payload_pkg(tmp_path)
    owned_target = tmp_path / "owned-target"
    owned_target.mkdir()
    output = tmp_path / "selected-output"
    output.symlink_to(owned_target, target_is_directory=True)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(output)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0
    assert "THE END " in result.stdout
    assert (owned_target / "CUSA00001/payload.bin").read_bytes() == plaintext


def test_native_rejects_entries_that_repeat_one_range(tmp_path):
    import subprocess

    source = write_pkg(tmp_path, extra_data=bytes(0x8000), extra_entries=3)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(tmp_path / "export")], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert "PKG entry exceeds package bounds" in result.stdout
    assert "THE END " not in result.stdout


@pytest.mark.parametrize(("offset", "value"), [(0x10, 0x7FFFFFFF), (0x18, 0xFFFFFF00), (0x1014, 0xFFFFFF00)])
def test_native_rejects_entry_table_beyond_the_package(tmp_path, offset, value):
    import subprocess

    source = write_pkg(tmp_path)
    contents = bytearray(source.read_bytes())
    struct.pack_into(">I", contents, offset, value)
    source.write_bytes(contents)
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(tmp_path / "export")], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert "Cannot open PKG file :" in result.stdout
    assert not (tmp_path / "export").exists()


@pytest.mark.parametrize(("length", "message"), [
    (0, "doesn't appear to be a valid PKG file"),
    (3, "doesn't appear to be a valid PKG file"),
    (0x100, "Cannot open PKG file : Incomplete PKG header"),
])
def test_native_rejects_package_shorter_than_the_header(tmp_path, length, message):
    import subprocess

    source = tmp_path / "short.pkg"
    source.write_bytes(write_pkg(tmp_path).read_bytes()[:length])
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(tmp_path / "export")], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert message in result.stdout
    assert not (tmp_path / "export").exists()


@pytest.mark.parametrize("key_offset", [0x1460, 0x1860])
def test_invalid_key_data_is_rejected(tmp_path, key_offset):
    source, _ = write_payload_pkg(tmp_path)
    contents = bytearray(source.read_bytes())
    contents[key_offset:key_offset + 256] = bytes(256)
    source.write_bytes(contents)
    with pytest.raises(ExtractionError, match="Invalid PKG key data"):
        extract_package(source, tmp_path / "export")
    assert list((tmp_path / "export").iterdir()) == []


def test_actual_engine_uses_the_sfo_listed_in_the_entry_table(tmp_path):
    source, listed = write_hidden_sfo_pkg(tmp_path)
    result = extract_package(source, tmp_path / "export")
    assert (result / "sce_sys" / "param.sfo").read_bytes() == listed
    assert sorted(path.name for path in result.iterdir()) == ["sce_sys"]


@pytest.mark.parametrize("damage", [
    "key_table", "value_offset", "value_length", "unknown_kind", "short_number", "duplicate",
    "unterminated", "category_line_break", "category_missing",
])
def test_native_rejects_malformed_sfo(tmp_path, damage):
    import subprocess

    extra = {
        "unknown_kind": [("UNKNOWN_KIND", 0x0104, bytes(4))],
        "short_number": [("SHORT_NUMBER", 0x0404, bytes(2))],
        "duplicate": [("ATTRIBUTE", 0x0404, bytes(4)), ("ATTRIBUTE", 0x0404, bytes(4))],
        "unterminated": [("PUBTOOLINFO", 0x0204, b"unterminated")],
    }.get(damage, [])
    category = {"category_line_break": "g\nd", "category_missing": ""}.get(damage, "gd")
    sfo = bytearray(make_sfo(category, extra=extra))
    if damage == "key_table":
        struct.pack_into("<I", sfo, 8, 0xFFFFFF00)
    elif damage == "value_offset":
        struct.pack_into("<I", sfo, 20 + 12, 0xFFFFFF00)
    elif damage == "value_length":
        struct.pack_into("<II", sfo, 20 + 4, 0xFFFFFF00, 0xFFFFFF00)
    source = write_pkg(tmp_path, sfo=bytes(sfo))
    (tmp_path / "user").mkdir()
    result = subprocess.run([str(ENGINE), str(source), str(tmp_path / "export")], cwd=tmp_path,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0
    assert "Could not read SFO." in result.stdout
    assert not (tmp_path / "export").exists()


def test_actual_engine_accepts_numbers_and_binary_sfo_values(tmp_path):
    extra = [("ATTRIBUTE", 0x0404, bytes(4)), ("PARAMS", 0x0004, b""), ("DETAIL", 0x0004, b"\x01\x02\x03")]
    sfo = make_sfo(extra=extra)
    result = extract_package(write_pkg(tmp_path, sfo=sfo), tmp_path / "export")
    assert (result / "sce_sys" / "param.sfo").read_bytes() == sfo


def test_payload_larger_than_the_free_space_is_rejected_before_writing(tmp_path):
    import shutil

    copies = 300
    blocks = shutil.disk_usage(tmp_path).free // (copies * 0x10000) + 2
    if blocks > 1 << 20:
        pytest.skip("The drive has more free space than a small package can claim")
    source, _ = write_payload_pkg(tmp_path, copies=copies, claimed_blocks=blocks)
    progress = []
    with pytest.raises(ExtractionError, match="Not enough free space"):
        extract_package(source, tmp_path / "export", progress=lambda *step: progress.append(step))
    assert progress == []
    assert list((tmp_path / "export").iterdir()) == []


def test_files_on_shared_blocks_extract_when_they_fit(tmp_path):
    source, plaintext = write_payload_pkg(tmp_path, copies=3)
    result = extract_package(source, tmp_path / "export")
    for name in ("payload.bin", "1-payload.bin", "2-payload.bin"):
        assert (result / name).read_bytes() == plaintext


def test_native_build_applies_patches_inside_another_work_tree(tmp_path):
    import shutil
    import subprocess

    if not shutil.which("cmake"):
        pytest.skip("Needs CMake")
    project = tmp_path / "project"
    for part in ("packaging/native", "vendor/shadps4plus"):
        shutil.copytree(ROOT / part, project / part)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    command = ["cmake", "-S", str(project / "packaging/native"), "-B", str(project / "build")]
    if sys.platform == "win32":
        command += ["-G", "Ninja"]
    subprocess.run(command, cwd=project, check=True, capture_output=True, timeout=300)
    original = ROOT / "vendor/shadps4plus/src/core/file_format/pkg.cpp"
    assert (project / "build/pkg.cpp").read_bytes() != original.read_bytes()
