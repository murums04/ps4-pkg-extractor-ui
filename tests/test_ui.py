import importlib
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.fixtures import write_pkg
from tests.test_backend import command


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def private_settings(tmp_path, monkeypatch):
    # The window would otherwise use the settings of whoever runs the tests.
    monkeypatch.setattr("pkg_extractor_ui.window.user_settings",
                        lambda: QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))


def window(app, mode="success"):
    try:
        module = importlib.import_module("pkg_extractor_ui.window")
    except ModuleNotFoundError:
        pytest.fail("The PKG window is not implemented")
    return module.MainWindow(command=command(mode))


def activate(app, screen):
    screen.show()
    screen.activateWindow()
    app.processEvents()
    if not screen.isActiveWindow():
        screen.close()
        pytest.skip("This session does not give windows the keyboard focus")


def settle(app, screen):
    deadline = time.monotonic() + 10
    while screen.worker is not None and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(10)
    assert screen.worker is None


def test_queue_filters_duplicates_and_preserves_valid_input(tmp_path, app):
    screen = window(app)
    source = write_pkg(tmp_path)
    screen.add_files([source, source, tmp_path])
    assert len(screen.sources) == 1
    assert screen.table.rowCount() == 1
    assert screen.table.item(0, 1).text() == "Game"
    assert screen.extract_button.isEnabled()
    screen.close()


def test_failed_input_does_not_stop_next_job(tmp_path, app):
    screen = window(app)
    invalid = tmp_path / "broken.pkg"
    invalid.write_bytes(b"broken")
    source = write_pkg(tmp_path)
    screen.add_files([invalid, source])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    assert screen.results == {0: "Failed", 1: "Extracted"}
    assert screen.extract_button.isEnabled()
    assert "1 failed" in screen.status_label.text()
    screen.close()


@pytest.mark.parametrize("output_name,use_home", [
    ("output", False), (" output", False), ("output", True),
    pytest.param("output ", False, marks=pytest.mark.skipif(
        os.name == "nt", reason="Windows trims trailing spaces in directory names")),
    pytest.param("output ", True, marks=pytest.mark.skipif(
        os.name == "nt", reason="Windows trims trailing spaces in directory names")),
])
def test_output_path_preserves_selected_folder(tmp_path, app, monkeypatch, output_name, use_home):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QFileDialog

    screen = window(app)
    destination = tmp_path / output_name
    destination.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(destination))
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    screen.add_files([write_pkg(tmp_path)])
    screen.choose_output()
    if use_home:
        screen.output_edit.setText(f"~/{output_name}")
    assert screen.open_button.isEnabled()
    screen.start_extraction()
    settle(app, screen)
    assert screen.results == {0: "Extracted"}
    assert (destination / "CUSA00001").is_dir()
    if output_name != output_name.strip():
        assert not (tmp_path / output_name.strip()).exists()
    screen.open_output()
    assert [Path(path) for path in opened] == [destination.resolve()]
    screen.close()


def test_unresolvable_home_disables_extraction(tmp_path, app, monkeypatch):
    screen = window(app)
    screen.add_files([write_pkg(tmp_path)])

    def missing_home(path):
        raise RuntimeError("Could not determine home directory")

    monkeypatch.setattr(Path, "expanduser", missing_home)
    screen.output_edit.setText("~/output")
    assert not screen.extract_button.isEnabled()
    assert not screen.open_button.isEnabled()
    screen.close()


def test_relative_output_is_rejected(tmp_path, app):
    screen = window(app)
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText("output")
    assert not screen.extract_button.isEnabled()
    assert not screen.output_hint.isHidden()
    screen.close()


def test_adding_files_extracts_only_new_ones(tmp_path, app):
    screen = window(app)
    output = tmp_path / "output"
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(output))
    screen.start_extraction()
    settle(app, screen)
    added = tmp_path / "added.pkg"
    added.write_bytes(screen.sources[0].read_bytes())
    screen.add_files([added])
    screen.start_extraction()
    settle(app, screen)
    assert sorted(path.name for path in output.iterdir()) == ["CUSA00001", "CUSA00001 (2)"]
    assert screen.results == {1: "Extracted"}
    assert screen.status_label.text() == "1 extracted"
    assert screen.extract_button.text() == "Extract again"
    screen.close()


def test_button_label_follows_unfinished_packages(tmp_path, app):
    screen = window(app)
    source = write_pkg(tmp_path)
    invalid = tmp_path / "broken.pkg"
    invalid.write_bytes(b"broken")
    screen.add_files([source, invalid])
    screen.output_edit.setText(str(tmp_path / "output"))
    assert screen.extract_button.text() == "Extract PKG"
    screen.start_extraction()
    settle(app, screen)
    assert screen.extract_button.text() == "Extract remaining"
    screen.table.selectRow(1)
    screen.remove_selected()
    assert screen.extract_button.text() == "Extract again"
    screen.table.selectRow(0)
    screen.remove_selected()
    screen.add_files([source])
    assert screen.extract_button.text() == "Extract PKG"
    screen.close()


def test_dropped_folder_adds_packages(tmp_path, app):
    screen = window(app)
    source = write_pkg(tmp_path)
    (tmp_path / "notes.txt").write_text("skip")
    screen.add_files([tmp_path])
    assert screen.sources == [source.resolve()]
    screen.close()


def test_close_cancels_work_and_waits_for_cleanup(tmp_path, app):
    screen = window(app, "wait")
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    deadline = time.monotonic() + 5
    while not list((tmp_path / "output").glob(".pkg-*")) and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert list((tmp_path / "output").glob(".pkg-*"))
    screen.close()
    settle(app, screen)
    assert not screen.isVisible()
    assert list((tmp_path / "output").iterdir()) == []


@pytest.mark.parametrize("change", ["add", "remove", "clear"])
def test_changing_finished_queue_resets_progress_and_results(tmp_path, app, change):
    screen = window(app)
    source = write_pkg(tmp_path)
    screen.add_files([source])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    assert screen.results == {0: "Extracted"}
    assert screen.progress.value() == 100
    if change == "add":
        added = tmp_path / "added.pkg"
        added.write_bytes(source.read_bytes())
        screen.add_files([added])
    elif change == "remove":
        screen.table.selectRow(0)
        screen.remove_selected()
    else:
        screen.clear_files()
    assert not screen.results
    assert screen.progress.value() == 0
    assert screen.extract_button.text() == ("Extract remaining" if change == "add" else "Extract PKG")
    screen.close()


@pytest.mark.parametrize("change", ["add", "remove"])
def test_unchanged_queue_keeps_progress_and_results(tmp_path, app, change):
    screen = window(app)
    source = write_pkg(tmp_path)
    screen.add_files([source])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    if change == "add":
        screen.add_files([source])
    else:
        screen.remove_selected()
    assert screen.results == {0: "Extracted"}
    assert screen.progress.value() == 100
    assert screen.extract_button.text() == "Extract again"
    screen.close()


def test_retry_and_clear_reset_current_results(tmp_path, app):
    screen = window(app)
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    screen.start_extraction()
    settle(app, screen)
    assert len(list((tmp_path / "output").iterdir())) == 2
    screen.clear_files()
    assert not screen.results
    assert screen.table.rowCount() == 0
    assert not screen.extract_button.isEnabled()
    screen.close()


def test_unreadable_package_is_marked_when_added(tmp_path, app):
    screen = window(app)
    invalid = tmp_path / "broken.pkg"
    invalid.write_bytes(b"broken")
    screen.add_files([write_pkg(tmp_path), invalid])
    assert [screen.table.item(row, 2).text() for row in range(2)] == ["Ready", "Invalid"]
    role = Qt.ItemDataRole.UserRole
    assert [screen.table.item(row, 2).data(role) for row in range(2)] == ["", "This is not a PS4 PKG file."]
    assert screen.table.item(1, 2).toolTip() == "This is not a PS4 PKG file."
    assert screen.extract_button.isEnabled()
    screen.close()


def test_failed_row_shows_reason_without_engine_prefix(tmp_path, app):
    screen = window(app, "failure")
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    assert screen.results == {0: "Failed"}
    assert screen.table.item(0, 2).data(Qt.ItemDataRole.UserRole) == "example failure"
    assert screen.table.item(0, 2).toolTip() == "Cannot extract PKG file : example failure"
    assert "Cannot extract PKG file : example failure" in screen.details.toPlainText()
    screen.close()


def test_failure_opens_details_with_readable_height(tmp_path, app):
    screen = window(app, "failure")
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    app.processEvents()
    assert screen.details.isVisible()
    assert screen.details_button.text() == "Hide details"
    assert screen.table.height() > screen.details.height() >= screen.table.height() // 2
    screen.close()


def test_cancelled_batch_leaves_no_partial_progress(tmp_path, app):
    screen = window(app, "wait")
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    deadline = time.monotonic() + 5
    while screen.progress.value() <= 0 and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert screen.progress.value() > 0
    screen.cancel_extraction()
    settle(app, screen)
    assert screen.results == {0: "Cancelled"}
    assert screen.progress.value() == 0
    screen.close()


def test_disabled_quiet_button_is_dimmed(tmp_path, app):
    screen = window(app)
    screen.show()
    app.processEvents()
    assert not screen.clear_button.isEnabled()
    disabled = screen.clear_button.grab().toImage()
    screen.add_files([write_pkg(tmp_path)])
    app.processEvents()
    assert screen.clear_button.isEnabled()
    assert screen.clear_button.grab().toImage() != disabled
    screen.close()


def test_empty_queue_shows_drop_hint(tmp_path, app):
    screen = window(app)
    screen.show()
    app.processEvents()

    def middle_colors():
        image = screen.table.viewport().grab().toImage()
        middle = image.height() // 2
        return {image.pixel(x, y) for x in range(image.width()) for y in range(middle - 30, middle + 30)}

    assert len(middle_colors()) > 1
    screen.add_files([write_pkg(tmp_path)])
    app.processEvents()
    assert len(middle_colors()) == 1
    screen.close()


def test_default_size_fits_small_screens():
    from PySide6.QtCore import QRect

    from pkg_extractor_ui.window import fitted_size

    assert fitted_size(1060, 780, QRect(0, 0, 1920, 1032)) == (1060, 780)
    assert fitted_size(1060, 780, QRect(0, 0, 1280, 672)) == (1060, 612)


def test_window_can_shrink_to_full_hd_at_150_percent(app):
    screen = window(app)
    screen.show()
    app.processEvents()
    assert screen.minimumWidth() == 900
    assert screen.minimumHeight() <= 612
    screen.close()


def drag_data(path):
    from PySide6.QtCore import QMimeData, QUrl

    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path))])
    return data


def test_file_dropped_on_output_field_joins_the_queue(tmp_path, app):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QDragEnterEvent, QDropEvent

    screen = window(app)
    screen.show()
    source = write_pkg(tmp_path)
    data = drag_data(source)
    screen.output_edit.setText(str(tmp_path))
    enter = QDragEnterEvent(QPoint(25, 10), Qt.DropAction.CopyAction, data,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(screen.output_edit, enter)
    assert enter.isAccepted()
    assert screen.table.property("dragging") is True
    drop = QDropEvent(QPointF(25, 10), Qt.DropAction.CopyAction, data,
                      Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(screen.output_edit, drop)
    assert screen.sources == [source.resolve()]
    assert screen.output_edit.text() == str(tmp_path)
    assert screen.table.property("dragging") is False
    screen.close()


def test_drag_leaving_the_window_removes_the_highlight(tmp_path, app):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent

    screen = window(app)
    screen.show()
    data = drag_data(write_pkg(tmp_path))
    enter = QDragEnterEvent(QPoint(25, 25), Qt.DropAction.CopyAction, data,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(screen.table.viewport(), enter)
    assert enter.isAccepted()
    assert screen.table.property("dragging") is True
    app.sendEvent(screen.table.viewport(), QDragLeaveEvent())
    assert screen.table.property("dragging") is False
    assert screen.table.rowCount() == 0
    screen.close()


@pytest.mark.parametrize("name", ["extract_button", "details_button"])
def test_pressed_button_gives_visible_feedback(app, name):
    screen = window(app)
    screen.show()
    app.processEvents()
    button = getattr(screen, name)
    button.setEnabled(True)
    released = button.grab().toImage()
    button.setDown(True)
    app.processEvents()
    assert button.grab().toImage() != released
    screen.close()


def test_status_carries_a_colored_dot(tmp_path, app):
    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    app.processEvents()
    cell = screen.table.visualItemRect(screen.table.item(0, 2))
    image = screen.table.viewport().grab().toImage()
    assert image.pixel(cell.left() + 20, cell.center().y()) != image.pixel(cell.right() - 4, cell.center().y())
    assert screen.table.item(0, 2).text() == "Ready"
    screen.close()


def test_empty_queue_shows_no_column_titles(tmp_path, app):
    screen = window(app)
    screen.show()
    assert screen.table.horizontalHeader().isHidden()
    screen.add_files([write_pkg(tmp_path)])
    assert not screen.table.horizontalHeader().isHidden()
    screen.clear_files()
    assert screen.table.horizontalHeader().isHidden()
    screen.close()


def test_click_on_empty_queue_opens_the_file_dialog(tmp_path, app, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    screen = window(app)
    screen.show()
    source = write_pkg(tmp_path)
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *args: (asked.append(args[1]) or [str(source)], ""))
    QTest.mouseClick(screen.table.viewport(), Qt.MouseButton.LeftButton)
    assert asked == ["Add PS4 packages"]
    assert screen.sources == [source.resolve()]
    QTest.mouseClick(screen.table.viewport(), Qt.MouseButton.LeftButton)
    assert len(asked) == 1
    screen.close()


def test_package_row_shows_its_title_below_the_file_name(tmp_path, app):
    screen = window(app)
    screen.show()
    invalid = tmp_path / "broken.pkg"
    invalid.write_bytes(b"broken")
    screen.add_files([write_pkg(tmp_path), invalid])
    app.processEvents()
    role = Qt.ItemDataRole.UserRole
    assert screen.table.item(0, 0).data(role) == "CUSA00001 - Example package"
    assert not screen.table.item(1, 0).data(role)
    assert screen.table.item(0, 0).text() == "example.pkg"
    with_title = screen.table.viewport().grab().toImage()
    screen.table.item(0, 0).setData(role, "")
    app.processEvents()
    assert screen.table.viewport().grab().toImage() != with_title
    screen.close()


def test_result_column_leaves_more_room_for_package_names(tmp_path, app):
    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    app.processEvents()
    assert screen.table.columnWidth(0) > screen.table.columnWidth(2) >= 220
    widths = sum(screen.table.columnWidth(column) for column in range(3))
    assert widths == screen.table.viewport().width()
    screen.close()


def test_focus_ring_follows_the_keyboard_only(app):
    screen = window(app)
    activate(app, screen)
    screen.add_button.setFocus(Qt.FocusReason.MouseFocusReason)
    app.processEvents()
    clicked = screen.add_button.grab().toImage()
    assert not screen.add_button.property("keyboardFocus")
    screen.browse_button.setFocus(Qt.FocusReason.MouseFocusReason)
    QTest.keyClick(screen.browse_button, Qt.Key.Key_Shift)
    screen.add_button.setFocus(Qt.FocusReason.TabFocusReason)
    app.processEvents()
    assert screen.add_button.property("keyboardFocus") is True
    assert screen.add_button.grab().toImage() != clicked
    screen.browse_button.setFocus(Qt.FocusReason.TabFocusReason)
    app.processEvents()
    assert screen.add_button.property("keyboardFocus") is False
    assert screen.add_button.grab().toImage() == clicked
    screen.close()


def test_keyboard_focus_shows_on_the_filled_extract_button(tmp_path, app):
    screen = window(app)
    activate(app, screen)
    screen.add_files([write_pkg(tmp_path)])
    app.processEvents()
    plain = screen.extract_button.grab().toImage()
    QTest.keyClick(screen, Qt.Key.Key_Shift)
    screen.extract_button.setFocus(Qt.FocusReason.TabFocusReason)
    app.processEvents()
    focused = screen.extract_button.grab().toImage()
    assert focused.size() == plain.size()
    assert focused.pixel(focused.width() // 2, 1) != plain.pixel(plain.width() // 2, 1)
    screen.close()


def test_unusable_output_folder_is_marked_as_a_warning(tmp_path, app):
    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    assert screen.output_hint.isHidden()
    screen.output_edit.setText("output")
    assert screen.output_edit.property("warning") is True
    assert not screen.output_hint.isHidden()
    screen.output_edit.setText(str(tmp_path / "output"))
    assert screen.output_edit.property("warning") is False
    assert screen.output_hint.isHidden()
    screen.output_edit.setText("")
    assert screen.output_hint.isHidden()
    screen.close()


def test_result_stands_below_the_status(tmp_path, app):
    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    item = screen.table.item(0, 2)
    assert item.text() == "Extracted"
    assert item.data(Qt.ItemDataRole.UserRole) == "CUSA00001"
    with_result = screen.table.viewport().grab().toImage()
    item.setData(Qt.ItemDataRole.UserRole, "")
    app.processEvents()
    assert screen.table.viewport().grab().toImage() != with_result
    screen.close()


def test_running_package_shows_its_progress(tmp_path, app):
    screen = window(app)
    screen.add_files([write_pkg(tmp_path)])
    screen.file_started(0)
    screen.update_progress(0, 43, 100)
    assert screen.table.item(0, 2).text() == "Extracting"
    assert screen.table.item(0, 2).data(Qt.ItemDataRole.UserRole) == "43%"
    assert screen.status_label.text() == "Extracting 1 of 1"
    screen.close()


def test_pointer_marks_the_whole_row(tmp_path, app):
    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    app.processEvents()
    plain = screen.table.viewport().grab().toImage()
    screen.table.entered.emit(screen.table.model().index(0, 2))
    app.processEvents()
    hovered = screen.table.viewport().grab().toImage()
    assert hovered.pixel(4, 4) != plain.pixel(4, 4)
    screen.table.viewportEntered.emit()
    app.processEvents()
    assert screen.table.viewport().grab().toImage() == plain
    screen.close()


def test_selected_row_carries_an_accent_bar(tmp_path, app):
    from PySide6.QtGui import QColor

    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    screen.table.selectRow(0)
    app.processEvents()
    cell = screen.table.visualItemRect(screen.table.item(0, 0))
    image = screen.table.viewport().grab().toImage()
    assert image.pixelColor(cell.left() + 3, cell.center().y()) == QColor("#57ddc5")
    screen.close()


def test_details_button_waits_for_details(tmp_path, app):
    screen = window(app)
    screen.show()
    assert not screen.details_button.isEnabled()
    screen.details.appendPlainText("Extracted: example.pkg")
    assert screen.details_button.isEnabled()
    screen.clear_files()
    assert not screen.details_button.isEnabled()
    screen.close()


def test_list_frame_follows_its_content(tmp_path, app):
    screen = window(app)
    screen.show()
    assert screen.table.frameWidth() == 0
    screen.add_files([write_pkg(tmp_path)])
    assert screen.table.frameWidth() == 2
    screen.clear_files()
    assert screen.table.frameWidth() == 0
    screen.close()


def test_scroll_bar_sits_on_the_list_surface(tmp_path, app):
    from PySide6.QtGui import QColor

    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path, f"example-{number}.pkg") for number in range(12)])
    screen.resize(screen.minimumSize())
    app.processEvents()
    assert screen.table.verticalScrollBar().isVisible()
    image = screen.table.grab().toImage()
    assert image.pixelColor(image.width() - 4, image.height() // 2) == QColor("#111a27")
    screen.close()


def test_output_folder_set_by_hand_is_remembered(tmp_path, app, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    typed, chosen = tmp_path / "typed", tmp_path / "chosen"
    typed.mkdir()
    chosen.mkdir()
    screen = window(app)
    screen.show()
    QTest.keyClicks(screen.output_edit, str(typed))
    screen.close()
    screen = window(app)
    assert screen.output_edit.text() == str(typed)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(chosen))
    screen.choose_output()
    screen.close()
    screen = window(app)
    assert screen.output_edit.text() == str(chosen)
    screen.close()
    chosen.rmdir()
    screen = window(app)
    assert screen.output_edit.text() == ""
    screen.close()


def test_suggested_output_folder_is_not_remembered(tmp_path, app):
    screen = window(app)
    screen.add_files([write_pkg(tmp_path)])
    assert screen.output_edit.text() == str(tmp_path)
    screen.close()
    screen = window(app)
    assert screen.output_edit.text() == ""
    screen.close()


def test_open_shortcut_asks_for_files(tmp_path, app, monkeypatch):
    from PySide6.QtGui import QKeySequence, QShortcut
    from PySide6.QtWidgets import QFileDialog

    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: (asked.append(args[1]) or [], ""))
    screen = window(app)
    shortcut = next(shortcut for shortcut in screen.findChildren(QShortcut)
                    if shortcut.key() == QKeySequence(QKeySequence.StandardKey.Open))
    assert screen.add_button.toolTip() == shortcut.key().toString(QKeySequence.SequenceFormat.NativeText)
    assert screen.remove_button.toolTip() == QKeySequence(QKeySequence.StandardKey.Delete).toString(
        QKeySequence.SequenceFormat.NativeText)
    shortcut.activated.emit()
    assert asked == ["Add PS4 packages"]
    screen.worker = object()
    shortcut.activated.emit()
    assert len(asked) == 1
    screen.worker = None
    screen.close()


def test_double_click_and_return_open_the_extracted_folder(tmp_path, app, monkeypatch):
    from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    screen = window(app)
    screen.show()
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.table.itemDoubleClicked.emit(screen.table.item(0, 0))
    assert opened == []
    screen.start_extraction()
    settle(app, screen)
    screen.table.itemDoubleClicked.emit(screen.table.item(0, 0))
    screen.table.setCurrentCell(0, 0)
    for shortcut in screen.table.findChildren(QShortcut):
        if shortcut.key() in (QKeySequence(Qt.Key.Key_Return), QKeySequence(Qt.Key.Key_Enter)):
            shortcut.activated.emit()
    assert [Path(path) for path in opened] == [tmp_path / "output" / "CUSA00001"] * 3
    screen.close()


def test_missing_result_folder_is_reported_and_not_opened(tmp_path, app, monkeypatch):
    from PySide6.QtGui import QDesktopServices

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    screen = window(app)
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    settle(app, screen)
    result = Path(screen.table.item(0, 2).toolTip())
    result.rename(result.with_name("moved"))
    result.write_text("not a folder")
    screen.open_result(0)
    assert opened == [] and screen.status_label.text() == "Could not open the folder."
    screen.close()


def test_tooltip_shows_markup_in_a_title_as_text(tmp_path, app):
    from PySide6.QtGui import QTextDocument

    screen = window(app)
    source = write_pkg(tmp_path, title="<b>Bold</b> & more")
    screen.add_files([source])
    shown = QTextDocument()
    shown.setHtml(screen.table.item(0, 0).toolTip())
    assert shown.toPlainText() == f"{source}\nCUSA00001 - <b>Bold</b> & more"
    screen.close()


def test_main_button_keeps_its_label_while_extracting(tmp_path, app):
    screen = window(app)
    first, second = write_pkg(tmp_path, "first.pkg"), write_pkg(tmp_path, "second.pkg")
    screen.add_files([first, second])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.start_extraction()
    screen.completed.add(first)
    screen.update_actions()
    assert screen.extract_button.text() == "Extract PKG"
    settle(app, screen)
    assert screen.extract_button.text() == "Extract again"
    screen.close()


def test_about_links_open_their_pages(app, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from pkg_extractor_ui.about import AboutDialog

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    dialog = AboutDialog()
    dialog.show()
    app.processEvents()
    assert opened == []
    for button in (dialog.upstream_link, dialog.license_link, dialog.source_link, dialog.kofi_link):
        assert not button.autoDefault()
        assert button.toolTip() and "https" not in button.toolTip()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    dialog.close()
    repository = "https://github.com/murums04/ps4-pkg-extractor-ui"
    assert opened == ["https://github.com/AzaharPlus/shadPS4Plus", f"{repository}/blob/main/THIRD_PARTY_NOTICES.md",
                      repository, "https://ko-fi.com/murums"]


def test_about_opens_with_close_as_the_default_button(app):
    from pkg_extractor_ui.about import AboutDialog
    from pkg_extractor_ui.updates import UpdateChecker

    updates = UpdateChecker()
    checks = []
    updates.check = lambda: checks.append(True)
    dialog = AboutDialog(updates)
    dialog.show()
    app.processEvents()
    assert dialog.focusWidget().text() == "Close"
    QTest.keyClick(dialog, Qt.Key.Key_Return)
    assert not dialog.isVisible() and checks == []


def test_about_closes_on_return_from_a_link(app):
    from pkg_extractor_ui.about import AboutDialog
    from pkg_extractor_ui.updates import UpdateChecker

    updates = UpdateChecker()
    checks = []
    updates.check = lambda: checks.append(True)
    dialog = AboutDialog(updates)
    activate(app, dialog)
    dialog.upstream_link.setFocus(Qt.FocusReason.TabFocusReason)
    QTest.keyClick(dialog.upstream_link, Qt.Key.Key_Return)
    assert not dialog.isVisible() and checks == []


def test_about_keeps_the_height_its_text_needs(app):
    from pkg_extractor_ui.about import AboutDialog

    dialog = AboutDialog()
    dialog.show()
    app.processEvents()
    needed = dialog.layout().totalHeightForWidth(dialog.width())
    dialog.resize(dialog.width(), needed - 40)
    app.processEvents()
    assert dialog.height() == needed
    dialog.close()


def test_about_grows_for_a_message_that_wraps(app, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from pkg_extractor_ui.about import AboutDialog

    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: False)
    dialog = AboutDialog()
    dialog.show()
    app.processEvents()
    height = dialog.height()
    QTest.mouseClick(dialog.source_link, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert dialog.update_status.height() > dialog.update_status.fontMetrics().height() * 1.5
    assert dialog.height() > height
    assert dialog.height() >= dialog.layout().totalHeightForWidth(dialog.width())
    dialog.close()


def test_uninstaller_removes_the_saved_settings():
    from pkg_extractor_ui.window import SETTINGS

    script = (Path(__file__).parents[1] / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert f'Subkey: "Software\\{SETTINGS[0]}\\{SETTINGS[1]}"; Flags: dontcreatekey uninsdeletekey\n' in script


def test_focus_leaves_and_returns_without_a_ring_after_a_mouse_start(tmp_path, app):
    screen = window(app)
    activate(app, screen)
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    app.processEvents()
    QTest.mouseClick(screen.extract_button, Qt.MouseButton.LeftButton)
    parked = app.focusWidget()
    assert parked is not screen.extract_button
    assert not parked.property("keyboardFocus")
    settle(app, screen)
    assert screen.extract_button.hasFocus()
    assert not screen.extract_button.property("keyboardFocus")
    screen.close()


def test_focus_returns_with_a_ring_after_a_keyboard_start(tmp_path, app):
    screen = window(app)
    activate(app, screen)
    screen.add_files([write_pkg(tmp_path)])
    screen.output_edit.setText(str(tmp_path / "output"))
    screen.extract_button.setFocus(Qt.FocusReason.MouseFocusReason)
    app.processEvents()
    QTest.keyClick(screen.extract_button, Qt.Key.Key_Space)
    settle(app, screen)
    assert screen.extract_button.hasFocus()
    assert screen.extract_button.property("keyboardFocus") is True
    screen.close()
