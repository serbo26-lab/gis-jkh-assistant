"""Qt tooltip coverage on fictional records. No gateway or real browser is used."""
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit, QTableWidget, QToolTip

import test_ui_workflow as workflows

qt_app, desktop = workflows.qt_app, workflows.desktop


def _check_sections(window, app):
    missing = []
    for index in range(window.pages.count()):
        window.navigation.setCurrentRow(index)
        workflows._settle(app)
        page = window.pages.currentWidget()
        for cls in (QAbstractButton, QComboBox, QLineEdit):
            for control in page.findChildren(cls):
                if not control.isVisible() or control.objectName().startswith("qt_"):
                    continue
                if isinstance(control.parentWidget(), QComboBox):
                    continue
                if not control.toolTip():
                    missing.append((type(page).__name__, control.accessibleName() or control.metaObject().className()))
        for table in page.findChildren(QTableWidget):
            if not table.isVisible():
                continue
            for row in range(table.rowCount()):
                for col in range(table.columnCount()):
                    if table.isColumnHidden(col) or table.cellWidget(row, col):
                        continue
                    item = table.item(row, col)
                    if item and not item.toolTip():
                        missing.append((type(page).__name__, row, col))
    assert not missing


def test_visible_controls_and_rows_in_all_sections(desktop):
    _check_sections(desktop.window, desktop.app)


def test_empty_profile_without_browser(qt_app, tmp_path, monkeypatch):
    repo = workflows.Repository(tmp_path / "empty.db")
    gateway = workflows.FakeGateway()
    gateway.ready = False
    monkeypatch.setattr(workflows.main_window, "LocalIntegrationGateway", lambda: gateway)
    window = workflows.main_window.MainWindow(repo)
    window.integration_status_timer.stop()
    window.show()
    try:
        _check_sections(window, qt_app)
        assert "перечень" in window.planning_page.publish_button.toolTip()
        assert "периодов" in window.management_fees_page.select_all_button.toolTip()
    finally:
        window.close()
        window.deleteLater()
        qt_app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        repo.close()


def test_name_hint_tracks_edits_in_a_local_copy(desktop, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (2021, False))
    page = workflows._select_page(desktop, 1)
    page.creation_toggle.click()
    page.year_spin.setValue(2028)
    page.create_from_current_button.click()
    name = page.items_table.item(0, 0)
    name.setText("Новое название работы")
    assert name.toolTip().splitlines()[0] == name.text()


def test_extra_work_comment_hint_tracks_current_text(desktop):
    page = workflows._select_page(desktop, 3)
    desktop.repository.add_work_fixation_unplanned_item(
        page._current_period_id, work_code="QA", work_guid="QA-EXTRA", work_name="Внеплановая работа",
        fact_count=1, fact_total_cost="42",
    )
    page._load_unplanned_table()
    comment = page.unplanned_table.item(0, 7)
    comment.setText("Выполнено по заявке")
    assert comment.toolTip() == comment.text()
    comment.setText("")
    assert "Комментарий" in comment.toolTip()


def test_hover_updates_with_current_cell_and_month(desktop):
    lists = workflows._select_page(desktop, 1)
    assert "просмотр" in lists.add_works_button.toolTip()
    assert "просмотр" in lists.remove_works_button.toolTip()
    assert lists.items_table.item(0, 0).text() in lists.items_table.item(0, 0).toolTip()
    plan = workflows._select_page(desktop, 2)
    plan.table.setCurrentCell(0, 0)
    assert "Выберите" in plan.dates_button.toolTip()
    plan.table.setCurrentCell(0, 3)
    assert plan.dates_button.isEnabled() and "Alt+D" in plan.dates_button.toolTip()
    cell = plan.table.item(0, 3)
    viewport = plan.table.viewport()
    point = plan.table.visualItemRect(cell).center()
    try:
        event = QHelpEvent(QEvent.Type.ToolTip, point, viewport.mapToGlobal(point))
        desktop.app.sendEvent(viewport, event)
        assert QToolTip.text() == cell.toolTip()
    finally:
        QToolTip.hideText()
    plan.table.setCurrentCell(0, 1)
    assert "Выберите" in plan.dates_button.toolTip()
    fixation = workflows._select_page(desktop, 3)
    fixation._select_month(1)
    assert "Фото" in fixation.clear_month_button.toolTip()
    fixation._select_month(2)
    assert "нет" in fixation.clear_month_button.toolTip()
    quality = workflows._select_page(desktop, 4)
    quality._select_month(1)
    assert "отметьте" in quality.table.item(0, 2).toolTip()
    quality.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert "акт нарушения" in quality.table.item(0, 2).toolTip()
    assert "Снять" in quality.table.item(0, 0).toolTip()
