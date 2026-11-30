"""Offscreen Qt library window integration tests (no pytest-qt dependency)."""

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox

from lapicero.app import FADE_HOLD_MS, LapiceroWindow
from lapicero.library import Library
from lapicero.model import Note, Stroke


@pytest.fixture(scope="module")
def qt():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(qt, tmp_path):
    widget = LapiceroWindow(library_path=tmp_path / "folder" / "library.json", autosave_delay_ms=0)
    widget.show()
    qt.processEvents()
    yield widget
    # Immediate autosave keeps assertions synchronous; debounced saving has its own tests.
    # Tests explicitly resolve dirty work; cleanup must never trigger a modal dialog.
    widget.library.mark_saved()
    widget.close()


def names(monkeypatch, *values):
    choices = iter(values)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: (next(choices), True))


def populate(window, monkeypatch):
    names(monkeypatch, "Physics", "Vectors", "Page 1")
    window.new_subject()
    window.new_section()
    window.new_page()
    subject = window.library.subjects[0]
    return subject, subject.sections[0], subject.sections[0].pages[0]


def view_rect(window):
    """The canvas view's rectangle in the central widget, where the floating toolbar lives."""
    from PySide6.QtCore import QPoint, QRect
    return QRect(window.view.mapTo(window.centralWidget(), QPoint(0, 0)), window.view.size())


def test_search_filters_the_tree_and_keeps_ancestors(window, monkeypatch):
    populate(window, monkeypatch)
    names(monkeypatch, "Optics")
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0))
    window.new_page()
    subject = window.tree.topLevelItem(0)
    section = subject.child(0)
    window.search.setText("opt")
    assert not subject.isHidden() and not section.isHidden()
    assert section.child(0).isHidden() and not section.child(1).isHidden()
    window.search.clear()
    assert not any(section.child(i).isHidden() for i in range(section.childCount()))


def test_settings_dialog_mirrors_ask_panel_choices(window):
    dialog = window.settings_dialog
    window.show_settings()
    assert dialog.isVisible()
    dialog.model_choice.setCurrentIndex(dialog.model_choice.findData("opus"))
    assert window.ask_model_combo.currentData() == "opus"
    window.ask_effort_combo.setCurrentIndex(window.ask_effort_combo.findData("high"))
    assert dialog.effort_choice.currentData() == "high"
    dialog.accept()


def test_language_choice_is_saved_for_the_next_start(window, qt, tmp_path):
    from lapicero import i18n
    dialog = window.settings_dialog
    assert window.language == "en" and dialog.language_choice.currentData() == "en"
    dialog.language_choice.setCurrentIndex(dialog.language_choice.findData("es"))
    settings = json.loads((tmp_path / "folder" / "ui.json").read_text(encoding="utf-8"))
    assert settings["language"] == "es"
    assert window.settings_button.text() == "Settings"  # This window keeps its language.

    spanish = LapiceroWindow(library_path=tmp_path / "folder" / "library.json", autosave_delay_ms=0)
    try:
        assert spanish.language == "es" and i18n.language() == "es"
        assert spanish.settings_button.text() == "Configuración"
        assert spanish.search.placeholderText() == "Buscar páginas"
        assert spanish.settings_dialog.windowTitle() == "Configuración"
        assert spanish.settings_dialog.language_choice.currentData() == "es"
        assert spanish.ask_prompt.send_button.text() == "Enviar"
        assert spanish.ask_model_combo.itemText(0) == "Predeterminado de Claude Code"
        assert spanish.ask_model_combo.itemData(0) is None  # Values stay untranslated.
    finally:
        spanish.library.mark_saved()
        spanish.close()
        i18n.set_language("en")


def test_tr_translates_fills_and_falls_back():
    from lapicero import i18n
    try:
        assert i18n.set_language("xx") == "en"
        assert i18n.tr("Saved") == "Saved"
        i18n.set_language("es")
        assert i18n.tr("Saved") == "Guardado"
        assert i18n.tr("All changes saved to {path}", path="a.json") == "Todos los cambios se guardaron en a.json"
        assert i18n.tr("Untranslated text") == "Untranslated text"
    finally:
        i18n.set_language("en")


def test_zoom_pill_zooms_and_resets(window, monkeypatch):
    populate(window, monkeypatch)
    plus = [b for b in window.zoom_pill.findChildren(type(window.zoom_label)) if b.text() == "+"][0]
    plus.click()
    assert window.canvas.zoom == pytest.approx(1.25) and window.zoom_label.text() == "125%"
    window.zoom_label.click()
    assert window.canvas.zoom == 1.0 and window.zoom_label.text() == "100%"


def tap(window, x=40, y=50):
    from PySide6.QtCore import QPointF, QEvent
    from PySide6.QtGui import QMouseEvent
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        point = QPointF(x, y)
        event = QMouseEvent(kind, point, point, point, Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier)
        (window.canvas.mousePressEvent if kind == QEvent.Type.MouseButtonPress else window.canvas.mouseReleaseEvent)(event)


def test_create_rename_select_visible_controls_and_infinite_view(window, monkeypatch):
    assert not window.canvas.isEnabled() and not window.canvas.isVisible()
    assert window.home.isVisible()  # The app opens on the subject list.
    assert window.canvas.minimumSize() != window.canvas.maximumSize()
    assert not window.new_page_action.isEnabled() and not window.import_button.isEnabled()
    assert not window.import_action.isEnabled() and not window.undo_button.isEnabled()
    subject, section, page = populate(window, monkeypatch)
    assert window.canvas.isEnabled() and window.canvas.isVisible()
    assert window._page_id == page.id
    assert window.library.path.exists()
    assert window.tree.topLevelItem(0).child(0).child(0).text(0) == "Page 1"
    assert all(button.isVisible() for button in (window.new_button, window.search, window.import_button,
               window.settings_button, window.pen_button, window.eraser_button, window.undo_button,
               window.redo_button, window.select_button, window.shape_button, window.ask_button,
               window.fullscreen_button, window.paper_combo, *window.pen_buttons))
    assert all(action.isEnabled() for action in (window.new_subject_action, window.new_section_action,
               window.new_page_action, window.rename_action, window.import_action))
    assert window.new_section_action.text() == "New subsection"  # A page inside a section is selected.
    assert window.settings_dialog.isAncestorOf(window.size_combo) and not window.settings_dialog.isVisible()
    for setting in (window.paper_combo, window.size_combo):
        assert not window.toolbar.isAncestorOf(setting) and not window.sidebar.isAncestorOf(setting)
    assert all(name in window.breadcrumb.text() for name in ("Physics", "Vectors", "Page 1"))
    assert all(not button.icon().isNull() for button in window.pen_buttons)
    assert not window.placeholder.isVisible()
    names(monkeypatch, "Renamed page", "Renamed section", "Renamed subject")
    window.rename_selected()
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0))
    window.rename_selected()
    window.tree.setCurrentItem(window.tree.topLevelItem(0))
    window.rename_selected()
    assert (subject.name, section.name, page.name) == ("Renamed subject", "Renamed section", "Renamed page")
    assert not window.canvas.isEnabled()
    assert not window.new_page_action.isEnabled()
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    assert window.canvas.note is page.note
    reopened = Library.load(window.library.path)
    assert (reopened.subjects[0].name, reopened.subjects[0].sections[0].pages[0].name) == (subject.name, page.name)


def test_page_isolation_autosave_and_reopen(window, monkeypatch):
    subject, section, first = populate(window, monkeypatch)
    tap(window)
    assert len(first.note.strokes) == 1 and not window.library.dirty
    names(monkeypatch, "Page 2")
    window.new_page()
    second = section.pages[1]
    assert not window.canvas.note.strokes
    tap(window, 80, 90)
    assert len(second.note.strokes) == 1
    assert first.note.strokes != second.note.strokes
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    assert window.canvas.note is first.note
    window.canvas.set_mode("eraser")
    tap(window)
    assert not first.note.strokes and len(second.note.strokes) == 1
    assert not window.library.dirty
    window.canvas.undo()
    assert first.note.strokes and not window.library.dirty
    reopened = Library.load(window.library.path)
    assert reopened.subjects[0].sections[0].pages[0].note.strokes == first.note.strokes
    assert reopened.subjects[0].sections[0].pages[1].note.strokes == second.note.strokes
    assert window.library.path.parent.is_dir()


def test_page_switch_mid_pen_autosaves_original_page_once(window, monkeypatch):
    from PySide6.QtCore import QPointF

    _, section, first = populate(window, monkeypatch)
    names(monkeypatch, "Page 2")
    window.new_page()
    second = section.pages[1]
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    writes = []
    original = window.library.save

    def counted():
        writes.append(True)
        original()

    monkeypatch.setattr(window.library, "save", counted)
    window.canvas._press(QPointF(10, 20), "mouse")
    window.canvas._move(QPointF(30, 40), "mouse")
    assert not writes and not first.note.strokes
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(1))
    assert first.note.strokes == [Stroke(((10, 20), (30, 40)))]
    assert window.canvas.note is second.note and not second.note.strokes
    window.canvas._release(QPointF(50, 60), "mouse")
    assert writes == [True] and not window.library.dirty and not second.note.strokes
    stored = Library.load(window.library.path)
    assert stored.subjects[0].sections[0].pages[0].note.strokes == first.note.strokes
    assert not stored.subjects[0].sections[0].pages[1].note.strokes


def test_import_standalone_v1_copies_into_selected_section(window, monkeypatch, tmp_path):
    _, section, _ = populate(window, monkeypatch)
    source = tmp_path / "old.json"
    original = Note()
    original.add_stroke(Stroke(((20.5, 40.25),), "#205bb5", 4))
    original.save(source)
    before = source.read_bytes()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), ""))
    window.import_note()
    assert len(section.pages) == 2
    assert section.pages[1].note.strokes == original.strokes
    assert window.canvas.note is section.pages[1].note
    assert source.read_bytes() == before
    assert Library.load(window.library.path).subjects[0].sections[0].pages[1].note.strokes == original.strokes
    bad = tmp_path / "bad.json"
    bad.write_text("not JSON", encoding="utf-8")
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: errors.append(a))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(bad), ""))
    window.import_note()
    assert len(section.pages) == 2 and errors and bad.read_text(encoding="utf-8") == "not JSON"


def test_shortcuts_focus_and_controls(window, monkeypatch, qt, tmp_path):
    _, section, page = populate(window, monkeypatch)
    window.canvas.setFocus()
    qt.processEvents()
    assert window.canvas.hasFocus()
    QTest.keyClick(window.canvas, Qt.Key.Key_E)
    assert window.canvas.mode == "eraser"
    QTest.keyClick(window.canvas, Qt.Key.Key_P)
    assert window.canvas.mode == "pen"
    QTest.keyClick(window.canvas, Qt.Key.Key_L)
    assert window.canvas.mode == "select" and window.select_button.isChecked()
    QTest.keyClick(window.canvas, Qt.Key.Key_H)
    assert window.canvas.mode == "hand" and window.hand_button.isChecked()
    assert not window.select_button.isChecked()
    QTest.keyClick(window.canvas, Qt.Key.Key_S)
    assert window.canvas.mode == "shape" and window.shape_button.isChecked()
    QTest.keyClick(window.canvas, Qt.Key.Key_P)
    assert window.canvas.mode == "pen" and window.pen_button.isChecked()
    window.width_slider.setValue(40)
    QTest.keyClick(window.canvas, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
    assert window.canvas.pen_width == 40
    window.width_slider.setValue(20)
    QTest.keyClick(window.canvas, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
    assert window.canvas.pen_width == 19
    window.color_buttons["#b73535"].click()
    tap(window)
    assert page.note.strokes[0].color == "#b73535" and page.note.strokes[0].width == 19
    QTest.keyClick(window.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert not page.note.strokes
    QTest.keyClick(window.canvas, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert len(page.note.strokes) == 1
    window.tree.setFocus()
    qt.processEvents()
    QTest.keyClick(window.tree, Qt.Key.Key_E)
    QTest.keyClick(window.tree, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
    assert window.canvas.mode == "pen" and window.canvas.pen_width == 19
    names(monkeypatch, "Shortcut page")
    QTest.keyClick(window.tree, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
    assert len(section.pages) == 2
    source = tmp_path / "source.json"
    Note(strokes=[Stroke(((4, 5),))]).save(source)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(source), ""))
    QTest.keyClick(window.tree, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
    assert len(section.pages) == 3
    QTest.keyClick(window.tree, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert not window.library.dirty


def test_autosave_failure_is_bounded_and_close_requires_choice(window, monkeypatch):
    _, _, page = populate(window, monkeypatch)
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: errors.append(a))
    original_save = window.library.save
    monkeypatch.setattr(window.library, "save", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    tap(window)
    tap(window, 70, 80)
    assert len(errors) == 1 and window.library.dirty and len(page.note.strokes) == 2
    assert "disk full" in window.status.toolTip() and window.status.text() == "Not saved"
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    assert not window.close() and window.isVisible()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Save)
    assert not window.close() and window.isVisible()
    monkeypatch.setattr(window.library, "save", original_save)
    assert window.save() and not window.library.dirty
    assert Library.load(window.library.path).subjects[0].sections[0].pages[0].note.strokes == page.note.strokes


def test_close_mid_pen_commits_and_autosaves_before_dirty_check(window, monkeypatch):
    from PySide6.QtCore import QPointF

    _, _, page = populate(window, monkeypatch)
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: questions.append(args))
    window.canvas._press(QPointF(15, 25), "mouse")
    window.canvas._move(QPointF(35, 45), "mouse")
    assert not page.note.strokes and not window.library.dirty
    assert window.close() and not questions
    assert page.note.strokes == [Stroke(((15, 25), (35, 45)))]
    assert not window.library.dirty
    assert Library.load(window.library.path).subjects[0].sections[0].pages[0].note.strokes == page.note.strokes
    window.canvas._release(QPointF(55, 65), "mouse")
    assert len(page.note.strokes) == 1


def test_close_mid_eraser_flushes_one_autosave(window, monkeypatch):
    from PySide6.QtCore import QPointF

    _, _, page = populate(window, monkeypatch)
    tap(window, 40, 50)
    tap(window, 80, 90)
    writes = []
    original_save = window.library.save

    def counted():
        writes.append(True)
        original_save()

    monkeypatch.setattr(window.library, "save", counted)
    window.canvas.set_mode("eraser")
    window.canvas._press(QPointF(40, 50), "mouse")
    window.canvas._move(QPointF(80, 90), "mouse")
    assert not page.note.strokes and not writes
    assert window.close() and writes == [True]
    window.canvas._release(QPointF(80, 90), "mouse")
    window.canvas.finalize_current_gesture()
    assert writes == [True]
    assert not Library.load(window.library.path).subjects[0].sections[0].pages[0].note.strokes
    assert page.note.undo() and len(page.note.strokes) == 2


def test_close_mid_pen_save_failure_keeps_window_and_ink(window, monkeypatch):
    from PySide6.QtCore import QPointF

    _, _, page = populate(window, monkeypatch)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args))
    original_save = window.library.save
    monkeypatch.setattr(window.library, "save", lambda: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Save)
    window.canvas._press(QPointF(15, 25), "mouse")
    assert not window.close() and window.isVisible()
    assert page.note.strokes == [Stroke(((15, 25),))]
    assert window.library.dirty and len(warnings) == 1
    window.canvas._release(QPointF(35, 45), "mouse")
    assert len(page.note.strokes) == 1
    monkeypatch.setattr(window.library, "save", original_save)
    assert window.save() and not window.library.dirty
    assert Library.load(window.library.path).subjects[0].sections[0].pages[0].note.strokes == page.note.strokes


def test_corrupt_or_unowned_file_never_replaced(qt, tmp_path, monkeypatch):
    path = tmp_path / "library.json"
    path.write_text("corrupt", encoding="utf-8")
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: errors.append(a))
    window = LapiceroWindow(library_path=path, autosave_delay_ms=0)
    names(monkeypatch, "Keep in memory")
    window.new_subject()
    assert path.read_text(encoding="utf-8") == "corrupt"
    assert window.library.dirty and errors
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    assert not window.close()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    assert window.close()
    assert path.read_text(encoding="utf-8") == "corrupt"


def test_autosave_waits_for_completed_gesture(window, monkeypatch):
    from PySide6.QtCore import QPointF

    _, _, page = populate(window, monkeypatch)
    writes = []
    original = window.library.save

    def counted():
        writes.append(True)
        original()

    monkeypatch.setattr(window.library, "save", counted)
    window.canvas._press(QPointF(10, 10), "mouse")
    window.canvas._move(QPointF(30, 30), "mouse")
    window.canvas._move(QPointF(50, 50), "mouse")
    assert not writes and not page.note.strokes
    window.canvas._release(QPointF(70, 70), "mouse")
    assert len(writes) == 1 and len(page.note.strokes) == 1
    window.canvas.set_mode("eraser")
    window.canvas._press(QPointF(10, 10), "mouse")
    window.canvas._move(QPointF(40, 40), "mouse")
    assert len(writes) == 1
    window.canvas._release(QPointF(70, 70), "mouse")
    assert len(writes) == 2 and not page.note.strokes


def test_existing_standalone_note_not_overwritten(qt, tmp_path, monkeypatch):
    path = tmp_path / "note.json"
    path.write_text(json.dumps({"version": 1, "strokes": []}), encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    window = LapiceroWindow(library_path=path, autosave_delay_ms=0)
    names(monkeypatch, "A subject")
    window.new_subject()
    assert window.library.dirty and path.read_bytes() == before
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    window.close()


def test_pen_presets_keep_their_own_color_width_and_highlighter_alpha(window, monkeypatch):
    _, _, page = populate(window, monkeypatch)
    blue, highlighter = window.pen_buttons[1], window.pen_buttons[4]
    blue.click()
    assert window.canvas.pen_color == "#205bb5" and window.canvas.pen_width == 3
    highlighter.click()
    assert window.canvas.pen_color == "#ffe60080" and window.canvas.pen_width == 16
    window.color_buttons["#1aa3c9"].click()
    window.width_slider.setValue(24)
    tap(window)
    assert page.note.strokes[-1].color == "#1aa3c980" and page.note.strokes[-1].width == 24
    blue.click()
    assert window.canvas.pen_color == "#205bb5" and window.canvas.pen_width == 3
    highlighter.click()
    assert window.canvas.pen_color == "#1aa3c980" and window.canvas.pen_width == 24


def test_shape_menu_selects_kind_and_mode(window, monkeypatch):
    populate(window, monkeypatch)
    window.shape_actions["ellipse"].trigger()
    assert window.canvas.mode == "shape" and window.canvas.shape == "ellipse"
    assert window.shape_button.isChecked()


def test_engineering_menu_draws_axes_and_shapes_button_keeps_its_kind(window, monkeypatch):
    populate(window, monkeypatch)
    window.diagram_actions["axes_xyz"].trigger()
    assert window.canvas.mode == "shape" and window.canvas.shape == "axes_xyz"
    assert window.diagram_button.isChecked() and not window.shape_button.isChecked()
    window.shape_button.click()
    assert window.canvas.shape == "rectangle" and window.shape_button.isChecked()
    window.diagram_button.click()
    assert window.canvas.shape == "axes_xyz"


def test_paper_choice_is_per_page_and_persisted(window, monkeypatch):
    _, section, first = populate(window, monkeypatch)
    assert first.paper == "grid" and window.paper_combo.currentData() == "grid" and window.canvas.paper == "grid"
    window.paper_combo.setCurrentIndex(window.paper_combo.findData("plain"))
    assert first.paper == "plain" and window.canvas.paper == "plain"
    assert not window.library.dirty
    names(monkeypatch, "Page 2")
    window.new_page()
    assert section.pages[1].paper == "grid" and window.canvas.paper == "grid"
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    assert window.canvas.paper == "plain" and window.paper_combo.currentData() == "plain"
    assert Library.load(window.library.path).page(first.id).paper == "plain"


def test_fullscreen_toggle_hides_sidebar_and_escape_leaves(window, monkeypatch, qt):
    populate(window, monkeypatch)
    window.fullscreen_button.click()
    qt.processEvents()
    assert window.isFullScreen() and not window.sidebar.isVisible()
    # The page fills the screen: no header, no margins, no card border.
    assert not window.header.isVisible() and window.exit_fullscreen_button.isVisible()
    assert view_rect(window).top() == 0 and view_rect(window).left() == 0
    assert window.view.mask().isEmpty()
    window._escape()
    qt.processEvents()
    assert not window.isFullScreen() and window.sidebar.isVisible()
    assert window.header.isVisible() and not window.exit_fullscreen_button.isVisible()
    assert not window.view.mask().isEmpty()
    window.fullscreen_button.click()
    qt.processEvents()
    window.exit_fullscreen_button.click()
    qt.processEvents()
    assert not window.isFullScreen() and window.header.isVisible()
    window.sidebar_button.click()
    assert not window.sidebar.isVisible()


def test_ctrl_c_ctrl_v_copy_and_paste_lasso_selection(window, monkeypatch, qt):
    _, _, page = populate(window, monkeypatch)
    tap(window, 60, 70)
    window.canvas.set_mode("select")
    window.canvas.selection = list(page.note.strokes)
    window.canvas.setFocus()
    qt.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(window.canvas, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert len(page.note.strokes) == 2 and page.note.strokes[1].points == ((80, 90),)
    assert window.select_button.isChecked()
    assert not window.library.dirty


def test_ctrl_v_pastes_screenshot_saved_with_library_and_reopened(window, monkeypatch, qt):
    from PySide6.QtGui import QColor, QImage
    _, _, page = populate(window, monkeypatch)
    image = QImage(64, 48, QImage.Format.Format_ARGB32)
    image.fill(QColor("#00aa00"))
    QApplication.clipboard().setImage(image)
    window.canvas.setFocus()
    qt.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    (placed,) = page.note.images
    assert window.select_button.isChecked() and not window.library.dirty
    assert window.library.image_path(placed.key).exists()
    assert Library.load(window.library.path).page(page.id).note.images == [placed]


def test_floating_compact_toolbar_and_no_status_bar(window, monkeypatch, qt):
    from PySide6.QtWidgets import QStatusBar, QToolBar
    populate(window, monkeypatch)
    window.resize(1400, 900)
    qt.processEvents()
    assert window.findChild(QStatusBar) is None and window.findChild(QToolBar) is None
    bar, view = window.toolbar, view_rect(window)
    assert bar.isVisible() and bar.width() < view.width() * 0.8
    assert abs(bar.geometry().center().x() - view.center().x()) <= 1
    assert view.top() <= bar.y() <= view.top() + 12
    assert window.status.text() == "Saved" and not bar.isAncestorOf(window.status)
    assert window.zoom_pill.isVisible() and view.contains(window.zoom_pill.geometry())
    window.sidebar_button.click()
    qt.processEvents()
    assert abs(window.toolbar.geometry().center().x() - view_rect(window).center().x()) <= 1


def test_toolbar_size_cycles_stays_centered_and_is_remembered(window, monkeypatch, qt, tmp_path):
    populate(window, monkeypatch)
    window.resize(1400, 900)
    qt.processEvents()
    assert window.toolbar_size == "medium" and window.pen_button.iconSize().width() == 34
    widths = {}
    for expected in ("large", "small", "medium", "large"):
        window.size_combo.setCurrentIndex(window.size_combo.findData(expected))
        qt.processEvents()
        assert window.toolbar_size == expected
        widths[expected] = window.toolbar.width()
        assert abs(window.toolbar.geometry().center().x() - view_rect(window).center().x()) <= 1
    assert widths["small"] < widths["medium"] < widths["large"]
    assert window.pen_button.iconSize().width() == 44
    again = LapiceroWindow(library_path=window.library.path)
    assert again.toolbar_size == "large" and again.pen_button.iconSize().width() == 44
    again.close()


def test_toolbar_fades_while_drawing(window, monkeypatch):
    from PySide6.QtCore import QPointF, QEvent
    from PySide6.QtGui import QMouseEvent
    populate(window, monkeypatch)
    assert window.toolbar_opacity() == 1
    point = QPointF(60, 300)
    window.canvas.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, point, point, point,
                                              Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
    assert window.toolbar_opacity() < .5
    window.canvas.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, point, point, point,
                                                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                                Qt.KeyboardModifier.NoModifier))
    assert window.toolbar_opacity() < .5  # Still faded: the pen lifts briefly between strokes.
    QTest.qWait(FADE_HOLD_MS + 200)
    assert window.toolbar_opacity() == 1


def test_paper_setting_disabled_without_page(window):
    assert not window.paper_combo.isEnabled() and window.size_combo.isEnabled()


def test_pressure_only_for_pens_not_highlighters(window, monkeypatch):
    populate(window, monkeypatch)
    assert window.canvas.pressure_enabled
    window.pen_buttons[4].click()
    assert not window.canvas.pressure_enabled
    window.pen_buttons[1].click()
    assert window.canvas.pressure_enabled


@pytest.fixture
def debounced(qt, tmp_path):
    widget = LapiceroWindow(library_path=tmp_path / "library.json", autosave_delay_ms=150)
    widget.show()
    qt.processEvents()
    yield widget
    widget.library.mark_saved()
    widget._autosave.stop()
    widget.close()


def press(window, kind, x, y):
    from PySide6.QtCore import QPointF, QEvent
    from PySide6.QtGui import QMouseEvent
    event_type = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove,
                  "release": QEvent.Type.MouseButtonRelease}[kind]
    point = QPointF(x, y)
    event = QMouseEvent(event_type, point, point, point,
                        Qt.MouseButton.NoButton if kind == "move" else Qt.MouseButton.LeftButton,
                        Qt.MouseButton.NoButton if kind == "release" else Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    getattr(window.canvas, "mouse" + kind.title() + "Event")(event)


def run_event_loop(ms):
    """Wait in a real event loop, like the app's: QTest.qWait keeps the GIL, so the
    background autosave thread could not write meanwhile."""
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def saved_strokes(window, page):
    return len(Library.load(window.library.path).page(page.id).note.strokes)


def test_ink_autosaves_after_a_pause_not_on_every_stroke(debounced, monkeypatch):
    _, _, page = populate(debounced, monkeypatch)
    tap(debounced, 40, 300)
    tap(debounced, 60, 300)
    assert len(page.note.strokes) == 2 and saved_strokes(debounced, page) == 0
    assert debounced.status.text() == "Saving…" and debounced.windowTitle().startswith("*")
    run_event_loop(400)
    assert saved_strokes(debounced, page) == 2 and not debounced.library.dirty
    assert debounced.status.text() == "Saved" and not debounced.windowTitle().startswith("*")


def test_autosave_waits_while_pen_is_down(debounced, monkeypatch):
    _, _, page = populate(debounced, monkeypatch)
    tap(debounced, 40, 300)
    press(debounced, "press", 80, 300)
    run_event_loop(400)
    assert saved_strokes(debounced, page) == 0
    press(debounced, "move", 120, 320)
    press(debounced, "release", 120, 320)
    run_event_loop(400)
    assert saved_strokes(debounced, page) == 2


def test_close_and_ctrl_s_flush_pending_autosave_without_prompt(debounced, monkeypatch, qt):
    _, _, page = populate(debounced, monkeypatch)
    tap(debounced, 40, 300)
    debounced.canvas.setFocus()
    QTest.keyClick(debounced.canvas, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert saved_strokes(debounced, page) == 1 and not debounced._autosave.isActive()
    tap(debounced, 60, 300)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("close must not prompt"))
    assert debounced.close()
    assert saved_strokes(debounced, page) == 2


def test_save_rejects_invalid_direct_mutations_without_writing(window, monkeypatch):
    _, _, page = populate(window, monkeypatch)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    before = window.library.path.read_bytes()
    page.paper = "dots"
    assert not window.save() and window.library.path.read_bytes() == before
    page.paper = "grid"
    page.note.strokes.append("not a stroke")
    assert not window.save() and window.library.path.read_bytes() == before
    page.note.strokes.pop()
    page.name = "  padded  "
    assert not window.save() and window.library.path.read_bytes() == before


def test_new_section_on_a_section_creates_a_nested_subsection(window, monkeypatch):
    subject, section, page = populate(window, monkeypatch)
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0))
    names(monkeypatch, "Kinematics")
    window.new_section()
    assert [s.name for s in subject.sections] == ["Vectors"]
    assert [s.name for s in section.sections] == ["Kinematics"]
    assert window._selected() == ("section", section.sections[0].id)
    assert window.tree.currentItem().parent().text(0) == "Vectors"
    names(monkeypatch, "Deep page")
    window.new_page()
    assert section.sections[0].pages[0].name == "Deep page"
    window.tree.setCurrentItem(window.tree.topLevelItem(0))
    names(monkeypatch, "Top level")
    window.new_section()
    assert [s.name for s in subject.sections] == ["Vectors", "Top level"]
    reopened = Library.load(window.library.path)
    assert reopened.subjects[0].sections[0].sections[0].pages[0].name == "Deep page"
    listed = window.ai.list_pages()["subjects"][0]["sections"][0]["sections"][0]
    assert (listed["name"], listed["pages"][0]["name"], listed["sections"]) == ("Kinematics", "Deep page", [])


def test_delete_section_asks_first_and_closes_its_open_page(window, monkeypatch):
    subject, section, page = populate(window, monkeypatch)
    assert window.delete_section_action.text() == "Delete page…"  # A page is selected.
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0))
    assert window.delete_section_action.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    window.delete_section()
    assert subject.sections == [section]
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    assert window._page_id == page.id
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window.delete_section()
    assert subject.sections == []
    assert window._page_id is None and not window.canvas.isEnabled()
    assert window._selected() == ("subject", subject.id)
    assert Library.load(window.library.path).subjects[0].sections == []


def test_app_logo_ships_as_a_multi_size_ico(qt, tmp_path):
    from PySide6.QtGui import QIcon

    from lapicero import icons

    assert not icons.app_icon().isNull()
    written = icons.write_app_ico(tmp_path / "logo.ico")
    data = written.read_bytes()
    assert data[:4] == b"\x00\x00\x01\x00"
    assert int.from_bytes(data[4:6], "little") == len(icons.APP_ICON_SIZES)
    assert not QIcon(str(icons.APP_ICON_PATH)).isNull()


def test_delete_subject_asks_first_and_closes_its_open_page(window, monkeypatch):
    subject, section, page = populate(window, monkeypatch)
    window.tree.setCurrentItem(window.tree.topLevelItem(0))
    assert window.delete_section_action.isEnabled()
    assert window.delete_section_action.text() == "Delete subject…"
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    window.delete_section_action.trigger()
    assert window.library.subjects == [subject]
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    assert window._page_id == page.id
    window.tree.setCurrentItem(window.tree.topLevelItem(0))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window.delete_section_action.trigger()
    assert window.library.subjects == []
    assert window._page_id is None and not window.canvas.isEnabled()
    assert window.tree.topLevelItemCount() == 0
    assert Library.load(window.library.path).subjects == []


def toolbar_row(window):
    """Ids of the customizable items shown on the toolbar, left to right."""
    shown = [button for button in window.toolbar.widgets() if button.isVisibleTo(window.toolbar)]
    ids = {button: item for item, button in window.toolbar_buttons.items()}
    return [ids[button] for button in shown if button in ids]


def test_toolbar_shows_the_default_items_in_order(window, monkeypatch):
    from lapicero.app import DEFAULT_TOOLBAR, TOOLBAR_ITEMS
    populate(window, monkeypatch)
    assert toolbar_row(window) == list(DEFAULT_TOOLBAR)
    extras = [item for item, _, _ in TOOLBAR_ITEMS if item not in DEFAULT_TOOLBAR]
    assert extras and all(not window.toolbar_buttons[item].isVisible() for item in extras)
    assert window.settings_dialog.toolbar_items() == list(DEFAULT_TOOLBAR)


def test_toolbar_items_can_be_removed_added_and_reordered_from_settings(window, monkeypatch, qt):
    populate(window, monkeypatch)
    window.resize(1400, 900)
    qt.processEvents()
    dialog = window.settings_dialog
    dialog.set_item_checked("eraser", False)
    assert "eraser" not in toolbar_row(window) and not window.eraser_button.isVisible()
    dialog.set_item_checked("new_page", True)
    assert toolbar_row(window)[-1] == "new_page" and window.toolbar_buttons["new_page"].isVisible()
    dialog.move_item("new_page", 0)
    assert toolbar_row(window)[0] == "new_page"
    assert abs(window.toolbar.geometry().center().x() - view_rect(window).center().x()) <= 1
    saved = json.loads((window.library.path.parent / "ui.json").read_text(encoding="utf-8"))
    assert saved["toolbar_items"] == toolbar_row(window)
    again = LapiceroWindow(library_path=window.library.path)
    try:
        again.show()
        qt.processEvents()
        assert toolbar_row(again) == saved["toolbar_items"]
        assert again.settings_dialog.toolbar_items() == saved["toolbar_items"]
    finally:
        again.library.mark_saved()
        again.close()


def test_toolbar_reset_restores_the_defaults(window, monkeypatch):
    from lapicero.app import DEFAULT_TOOLBAR
    populate(window, monkeypatch)
    window.set_toolbar_items(["ask", "undo"])
    assert toolbar_row(window) == ["ask", "undo"]
    assert window.settings_dialog.toolbar_items() == ["ask", "undo"]
    window.settings_dialog.reset_button.click()
    assert toolbar_row(window) == list(DEFAULT_TOOLBAR)


def test_a_toolbar_saved_before_the_hand_tool_shows_it_beside_the_lasso_once(qt, tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    old = ["undo", "lasso", "eraser", "ask"]
    (folder / "ui.json").write_text(json.dumps({"toolbar_items": old}), encoding="utf-8")
    window = LapiceroWindow(library_path=folder / "library.json")
    try:
        assert window.toolbar_items == ["undo", "lasso", "hand", "eraser", "ask"]
        window.set_toolbar_items(["undo", "lasso", "ask"])  # Removing it afterwards sticks.
    finally:
        window.close()
    window = LapiceroWindow(library_path=folder / "library.json")
    try:
        assert window.toolbar_items == ["undo", "lasso", "ask"]
    finally:
        window.close()


def test_saved_toolbar_ignores_unknown_and_duplicate_items(qt, tmp_path):
    from lapicero.app import DEFAULT_TOOLBAR
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "ui.json").write_text(json.dumps({"toolbar_items": ["undo", "bogus", "undo", "ask"]}),
                                    encoding="utf-8")
    window = LapiceroWindow(library_path=folder / "library.json")
    try:
        assert window.toolbar_items == ["undo", "ask"]
    finally:
        window.close()
    (folder / "ui.json").write_text(json.dumps({"toolbar_items": "nope"}), encoding="utf-8")
    window = LapiceroWindow(library_path=folder / "library.json")
    try:
        assert window.toolbar_items == list(DEFAULT_TOOLBAR)
    finally:
        window.close()


def test_hidden_tools_keep_their_keyboard_shortcuts(window, monkeypatch):
    from PySide6.QtTest import QTest
    populate(window, monkeypatch)
    window.set_toolbar_items(["undo", "redo"])
    window.canvas.setFocus()
    QTest.keyClick(window.canvas, Qt.Key.Key_E)
    assert window.canvas.mode == "eraser"
    QTest.keyClick(window.canvas, Qt.Key.Key_P)
    assert window.canvas.mode == "pen"


def test_extra_toolbar_items_run_their_commands(window, monkeypatch):
    populate(window, monkeypatch)
    window.set_toolbar_items(["new_page", "settings", "paste"])
    names(monkeypatch, "Page 2")
    window.toolbar_buttons["new_page"].click()
    assert [p.name for p in window.library.subjects[0].sections[0].pages] == ["Page 1", "Page 2"]
    window.toolbar_buttons["settings"].click()
    assert window.settings_dialog.isVisible()
    window.settings_dialog.accept()
    called = []
    monkeypatch.setattr(window, "paste", lambda: called.append(True))
    window.toolbar_buttons["paste"].click()
    assert called


def test_toolbar_context_menu_offers_customize(window, monkeypatch):
    populate(window, monkeypatch)
    menu = window.toolbar_menu()
    assert [action.text() for action in menu.actions()] == ["Customize toolbar…"]
    menu.actions()[0].trigger()
    assert window.settings_dialog.isVisible()
    window.settings_dialog.accept()


def test_dragging_a_row_in_settings_reorders_the_toolbar(window, monkeypatch, qt):
    populate(window, monkeypatch)
    model = window.settings_dialog.toolbar_list.model()
    assert model.moveRow(model.index(0, 0).parent(), 3, model.index(0, 0).parent(), 0)  # Lasso to the top.
    qt.processEvents()
    assert window.toolbar_items[:2] == ["lasso", "sidebar"]


def test_fullscreen_is_not_a_toolbar_item_and_its_exit_is_always_there(window, monkeypatch):
    from lapicero.app import TOOLBAR_GROUPS
    populate(window, monkeypatch)
    monkeypatch.setattr(window, "showFullScreen", lambda: None)
    monkeypatch.setattr(window, "showNormal", lambda: None)
    assert "fullscreen" not in TOOLBAR_GROUPS
    window.set_toolbar_items(["undo", "fullscreen"])  # Saved by an older version: ignored.
    assert window.toolbar_items == ["undo"]
    window.toggle_fullscreen()
    assert window.exit_fullscreen_button.isVisible()
    assert sum(button.isVisible() for button in window.toolbar.widgets()) == 2


def ui_settings(window):
    return json.loads((window.library.path.parent / "ui.json").read_text(encoding="utf-8"))


def test_settings_lists_every_shortcut_with_its_current_key(window):
    from lapicero import shortcuts
    from PySide6.QtGui import QKeySequence
    dialog = window.settings_dialog
    window.show_settings()
    dialog.focus_shortcuts()
    assert dialog.pages.currentIndex() == 1
    assert set(dialog.shortcut_edits) == set(shortcuts.DEFAULTS)
    for action, key in shortcuts.DEFAULTS.items():
        shown = dialog.shortcut_edits[action].keySequence()
        assert shown.toString(QKeySequence.SequenceFormat.PortableText) == key
    window.show_settings(toolbar=True)
    assert dialog.pages.currentIndex() == 0  # Customize toolbar still lands on the toolbar list.
    dialog.accept()


def test_recording_a_new_shortcut_rebinds_saves_and_survives_a_restart(window, monkeypatch, qt, tmp_path):
    populate(window, monkeypatch)
    edit = window.settings_dialog.shortcut_edits["eraser"]
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_X)
    assert window.shortcut_keys["eraser"] == "X"
    assert window.eraser_button.toolTip() == "Eraser (X)"
    assert "X Eraser" in window.toolbar.toolTip() and "E Eraser" not in window.toolbar.toolTip()
    window.canvas.setFocus()
    qt.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_E)
    assert window.canvas.mode == "pen"
    QTest.keyClick(window.canvas, Qt.Key.Key_X)
    assert window.canvas.mode == "eraser"
    assert ui_settings(window)["shortcuts"] == {"eraser": "X"}

    again = LapiceroWindow(library_path=tmp_path / "folder" / "library.json", autosave_delay_ms=0)
    try:
        assert again.shortcut_keys["eraser"] == "X" and again.shortcut_keys["lasso"] == "L"
        assert again.eraser_button.toolTip() == "Eraser (X)"
    finally:
        again.library.mark_saved()
        again.close()


def test_window_shortcut_can_be_rebound(window, monkeypatch, qt):
    _, _, page = populate(window, monkeypatch)
    window.set_shortcut("undo", "Ctrl+U")
    assert window.undo_button.toolTip() == "Undo (Ctrl+U)"
    window.canvas.setFocus()
    qt.processEvents()
    tap(window)
    QTest.keyClick(window.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(page.note.strokes) == 1
    QTest.keyClick(window.canvas, Qt.Key.Key_U, Qt.KeyboardModifier.ControlModifier)
    assert not page.note.strokes


def test_removing_a_shortcut_leaves_the_action_without_one(window, monkeypatch, qt):
    populate(window, monkeypatch)
    dialog = window.settings_dialog
    dialog.shortcut_remove_buttons["lasso"].click()
    assert window.shortcut_keys["lasso"] == ""
    assert dialog.shortcut_edits["lasso"].keySequence().isEmpty()
    assert not dialog.shortcut_remove_buttons["lasso"].isEnabled()
    assert window.select_button.toolTip() == "Lasso select: drag to move, Delete to remove"
    window.canvas.setFocus()
    qt.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_L)
    assert window.canvas.mode == "pen"
    assert ui_settings(window)["shortcuts"] == {"lasso": ""}


def test_a_key_in_use_moves_to_the_new_action_and_reset_restores_defaults(window, monkeypatch, qt):
    from lapicero import shortcuts
    populate(window, monkeypatch)
    saves = []
    monkeypatch.setattr(window, "save", lambda *args: saves.append(True))
    dialog = window.settings_dialog
    edit = dialog.shortcut_edits["eraser"]
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert window.shortcut_keys["eraser"] == "Ctrl+S" and window.shortcut_keys["save"] == ""
    assert dialog.shortcut_notice.text() == "Ctrl+S was moved from Save to Eraser."
    assert dialog.shortcut_edits["save"].keySequence().isEmpty()
    assert window.shortcut_actions["save"].shortcut().isEmpty()
    window.canvas.setFocus()
    qt.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert window.canvas.mode == "eraser"
    assert ui_settings(window)["shortcuts"] == {"eraser": "Ctrl+S", "save": ""}

    dialog.reset_shortcuts_button.click()
    assert window.shortcut_keys == shortcuts.DEFAULTS
    assert dialog.shortcut_notice.text() == ""
    assert ui_settings(window)["shortcuts"] == {}
    QTest.keyClick(window.canvas, Qt.Key.Key_P)
    QTest.keyClick(window.canvas, Qt.Key.Key_E)
    assert window.canvas.mode == "eraser"


def tree_names(window):
    """Every name in the sidebar tree, depth first."""
    found = []

    def visit(item):
        found.append(item.text(0))
        for index in range(item.childCount()):
            visit(item.child(index))
    for index in range(window.tree.topLevelItemCount()):
        visit(window.tree.topLevelItem(index))
    return found


def test_home_lists_subjects_and_the_sidebar_shows_only_the_open_one(window, monkeypatch):
    assert window.stack.currentWidget() is window.home and window.home.isVisible()
    assert not window.sidebar.isVisible()
    names(monkeypatch, "Physics", "Vectors", "Calculus", "Limits")
    window.new_subject()
    assert window.stack.currentWidget() is window.workspace and window.sidebar.isVisible()
    window.new_section()
    physics = window.library.subjects[0]
    window.show_home()
    assert window.home.isVisible() and window._page_id is None
    window.new_subject()
    window.new_section()
    calculus = window.library.subjects[1]
    assert window.subject_id == calculus.id
    assert tree_names(window) == ["Calculus", "Limits"]
    window.show_home()
    cards = window.home.cards
    assert [card.subject_id for card in cards] == [physics.id, calculus.id]
    assert "Physics" in cards[0].accessibleName()
    cards[0].click()
    assert window.subject_id == physics.id and window.sidebar.isVisible()
    assert tree_names(window) == ["Physics", "Vectors"]
    window.back_button.click()
    assert window.stack.currentWidget() is window.home


def test_home_new_subject_card_and_card_menu_rename_and_delete(window, monkeypatch):
    names(monkeypatch, "Physics")
    window.home.new_card.click()
    subject = window.library.subjects[0]
    assert window.subject_id == subject.id
    window.show_home()
    names(monkeypatch, "Mechanics")
    window.rename_subject(subject.id)
    assert subject.name == "Mechanics" and "Mechanics" in window.home.cards[0].accessibleName()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window.delete_subject(subject.id)
    assert window.library.subjects == [] and window.home.cards == []
    assert window.stack.currentWidget() is window.home
    assert Library.load(window.library.path).subjects == []


def test_selecting_a_page_of_another_subject_switches_the_sidebar(window, monkeypatch):
    names(monkeypatch, "Physics", "Vectors", "Calculus", "Limits", "Epsilon")
    window.new_subject()
    window.new_section()
    window.new_subject()
    window.new_section()
    window.new_page()
    page = window.library.subjects[1].sections[0].pages[0]
    window.open_subject(window.library.subjects[0].id)
    assert tree_names(window) == ["Physics", "Vectors"]
    window._refresh(("page", page.id))
    assert tree_names(window) == ["Calculus", "Limits", "Epsilon"] and window._page_id == page.id


def test_row_plus_buttons_create_sections_pages_and_subsections(window, monkeypatch):
    names(monkeypatch, "Physics", "Vectors")
    window.new_subject()
    subject = window.library.subjects[0]
    root = window.tree.topLevelItem(0)
    window.tree.itemWidget(root, 1).click()  # A subject's + adds a section at once.
    section = subject.sections[0]
    assert section.name == "Vectors" and window._selected() == ("section", section.id)
    row = window.tree.itemWidget(window.tree.topLevelItem(0).child(0), 1)
    menu = row.menu()
    assert [action.text() for action in menu.actions()] == ["New page", "New subsection"]
    window.tree.setCurrentItem(window.tree.topLevelItem(0))  # The + acts on its own row.
    names(monkeypatch, "Page 1")
    menu.actions()[0].trigger()
    assert [page.name for page in section.pages] == ["Page 1"]
    assert window._page_id == section.pages[0].id
    row = window.tree.itemWidget(window.tree.topLevelItem(0).child(0), 1)
    names(monkeypatch, "Kinematics")
    row.menu().actions()[1].trigger()
    assert [nested.name for nested in section.sections] == ["Kinematics"]
    assert subject.sections == [section]
    page_item = window.tree.topLevelItem(0).child(0).child(0)
    assert page_item.text(0) == "Page 1" and window.tree.itemWidget(page_item, 1) is None


def test_new_section_shortcut_adds_a_section_to_the_open_subject(window, monkeypatch):
    names(monkeypatch, "Physics", "Vectors")
    window.new_subject()
    assert window.shortcut_keys["new_section"] == "Ctrl+Shift+N"
    window.shortcut_actions["new_section"].trigger()
    assert [section.name for section in window.library.subjects[0].sections] == ["Vectors"]


def test_delete_page_asks_first_closes_it_and_selects_its_section(window, monkeypatch, qt):
    subject, section, page = populate(window, monkeypatch)
    names(monkeypatch, "Keep")
    window.new_page()
    keep = section.pages[1]
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    assert window._page_id == page.id
    assert window.delete_section_action.isEnabled() and window.delete_section_action.text() == "Delete page…"
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    window.delete_section_action.trigger()
    assert section.pages == [page, keep]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window.delete_section_action.trigger()
    assert section.pages == [keep]
    assert window._page_id is None and window._selected() == ("section", section.id)
    assert [p.name for p in Library.load(window.library.path).subjects[0].sections[0].pages] == ["Keep"]
    # The Delete key in the tree removes the selected page too.
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(0).child(0))
    window.tree.setFocus()
    qt.processEvents()
    QTest.keyClick(window.tree, Qt.Key.Key_Delete)
    assert section.pages == []


def test_subject_icons_show_on_cards_and_sidebar_and_are_saved(window, monkeypatch):
    from lapicero.home import IconPicker
    names(monkeypatch, "Physics")
    window.new_subject()
    subject = window.library.subjects[0]
    assert window.tree.topLevelItem(0).icon(0).isNull()
    window.set_subject_icon(subject.id, "∫", "#D44C47")
    assert (subject.icon, subject.icon_color) == ("∫", "#D44C47")
    assert not window.tree.topLevelItem(0).icon(0).isNull()
    window.show_home()
    card = window.home.cards[0]
    assert card.icon_button.toolTip() == "Change icon" and not card.icon_button.icon().isNull()
    reopened = Library.load(window.library.path).subjects[0]
    assert (reopened.icon, reopened.icon_color) == ("∫", "#D44C47")

    picker = IconPicker("∫", "#D44C47")
    picker.pick_color("#337EA9")
    picker.pick_symbol("π")
    assert picker.result_icon() == ("π", "#337EA9") and picker.result() == IconPicker.DialogCode.Accepted
    picker = IconPicker()
    picker.emoji_input.setText("  🧪 ")
    picker.use_typed_emoji()
    assert picker.result_icon() == ("🧪", "")  # Emoji keep their own colors.
    picker = IconPicker("∫", "#D44C47")
    picker.remove_icon()
    assert picker.result_icon() == ("", "")


def test_faded_toolbar_stays_between_strokes_and_returns_when_the_pointer_reaches_it(window, monkeypatch):
    populate(window, monkeypatch)
    window._drawing(True)
    assert not window.toolbar.isVisible() and window._ghost.isVisible()
    assert window._ghost.geometry() == window.toolbar.geometry()
    window._drawing(False)
    window._drawing(True)  # The next stroke starts before the hold ends: no flicker.
    window._drawing(False)
    assert window._ghost.isVisible()
    window._ghost.entered.emit()  # What the pointer entering the faded toolbar sends.
    assert window.toolbar.isVisible() and not window._ghost.isVisible()


def test_autosave_writes_in_the_background_and_keeps_edits_made_meanwhile(debounced, monkeypatch):
    _, _, page = populate(debounced, monkeypatch)
    tap(debounced, 40, 300)
    debounced._autosave.stop()
    debounced._autosave_now()
    assert debounced._writing is not None  # Handed to the writer thread; the UI goes on.
    tap(debounced, 60, 300)  # Ink added while the first write runs.
    run_event_loop(500)
    assert debounced._writing is None
    assert saved_strokes(debounced, page) == 2 and not debounced.library.dirty
    assert debounced.status.text() == "Saved" and not debounced.windowTitle().startswith("*")


def test_save_and_close_wait_for_a_background_write(debounced, monkeypatch):
    _, _, page = populate(debounced, monkeypatch)
    tap(debounced, 40, 300)
    debounced._autosave_now()
    assert debounced.save()  # Waits for the write in flight, then saves again in order.
    assert debounced._writing is None and saved_strokes(debounced, page) == 1


def test_failed_background_write_is_reported_and_keeps_work_unsaved(debounced, monkeypatch):
    _, _, page = populate(debounced, monkeypatch)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[1:]))

    def fail(pending):
        raise OSError("disk full")

    monkeypatch.setattr(debounced.library, "write_save", fail)
    tap(debounced, 40, 300)
    debounced._autosave.stop()
    debounced._autosave_now()
    run_event_loop(200)
    assert debounced._writing is None and debounced.library.dirty
    assert warnings and "disk full" in warnings[0][1]
    assert debounced.status.text() == "Not saved" and debounced.windowTitle().startswith("*")
