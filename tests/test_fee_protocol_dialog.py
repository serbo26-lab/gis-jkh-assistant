"""Agenda preview reads only the selected protocol, using fictional meetings."""
from types import SimpleNamespace

import pytest
from shiboken6 import isValid
from PySide6.QtCore import QEvent, QTimer
from PySide6.QtTest import QTest

import test_fee_dialog_selection as selection
import test_management_fees as fees
import test_ui_workflow as workflows
from gis_jkh_assistant.app import fee_protocol_dialog as agenda
from gis_jkh_assistant.app.fee_bulk_dialogs import FeeAmendmentDialog, FeeGenerationDialog

page, qt_app, store, desktop = selection.page, fees.qt_app, fees.store, fees.desktop
FIRST = dict(fees.PROTOCOL, votingGuid="00000000-0000-4000-8000-000000000001",
             votingVersionGuid="00000000-0000-4000-8000-000000000002", votingForm="Очное")
SECOND = dict(FIRST, votingGuid="00000000-0000-4000-8000-000000000003",
              votingVersionGuid="00000000-0000-4000-8000-000000000004")


@pytest.fixture
def dialog(page, monkeypatch, qt_app):
    status = SimpleNamespace(gis_page_ready=True, helper_version="0.1.41")
    page.integration_gateway = SimpleNamespace(status=lambda: status)
    monkeypatch.setattr(agenda, "GisIntegrationWorker", workflows.ControlledWorker)
    window = agenda.FeeProtocolDialog(page, page, [FIRST, SECOND])
    window.show()
    qt_app.processEvents()
    yield window
    if isValid(window):
        window.reject()
        window.deleteLater()
    qt_app.processEvents()


def select(dialog, index):
    dialog.table.selectRow(index)
    dialog._timer.stop()
    dialog._load()
    return dialog._worker


def test_voting_form_labels_keep_original_protocol_data(page):
    forms = ["MEETING", "IN_PERSON", "ABSENTEE", "FULL_PART_TIME", "Заочное голосование",
             "NEW_FORM", None, "  "]
    protocols = [dict(FIRST, votingForm=value) for value in forms]
    window = agenda.FeeProtocolDialog(page, page, protocols)
    try:
        cells = [window.table.item(row, 2) for row in range(len(forms))]
        assert [cell.text() for cell in cells] == [
            "Собрание", "Очное", "Заочное", "Очно-заочное", "Заочное голосование",
            "Не определена", "—", "—",
        ]
        assert "NEW_FORM" in cells[5].toolTip()
        window.table.selectRow(0)
        assert window.selected()["votingForm"] == "MEETING"
    finally:
        window.reject()
        window.deleteLater()


def test_switch_while_loading_ignores_stale_questions_and_keeps_source_text(dialog, qt_app):
    assert not dialog.choose.isEnabled() and dialog._worker is None
    assert dialog.table.item(0, 2).text() == "Очное"
    worker = select(dialog, 0)
    assert worker.command_type == "load_fee_protocol_agenda"
    assert worker.payload["fiasHouseGuid"] == fees.CONTRACT["fiasHouseGuid"]
    assert select(dialog, 1) is worker
    worker.succeeded.emit(dict(FIRST, questions=[{"text": "Первая повестка"}]))
    worker.finish()
    qt_app.processEvents()
    assert "Первая" not in dialog.preview.toPlainText()
    latest = dialog._worker
    assert latest.payload["votingGuid"] == SECOND["votingGuid"]
    latest.succeeded.emit(dict(SECOND, questions=[
        {"text": "Текст <b> & сумма", "number": "5", "result": "DECISION_IS_MADE", "no": "0"},
        {"text": "Второй вопрос", "result": "DECISION_IS_NOT_MADE"},
        {"text": "Без результата"}]))
    latest.finish()
    qt_app.processEvents()
    text = dialog.preview.toPlainText()
    assert "№ 5. Текст <b> & сумма" in text and "Против — 0" in text
    assert "Решение принято" in text and "Решение не принято" in text
    assert "Итог не определён" in text
    assert dialog.selected() == SECOND
    dialog.table.clearSelection()
    assert not dialog.choose.isEnabled() and "Второй вопрос" not in dialog.preview.toPlainText()


def test_offline_outdated_helper_error_retry_empty_and_version_mismatch(dialog):
    status = dialog.page.integration_gateway.status()
    status.gis_page_ready = False
    assert select(dialog, 0) is None
    assert "подключите" in dialog.preview.toPlainText() and dialog.choose.isEnabled()
    status.gis_page_ready, status.helper_version = True, "0.1.40"
    dialog.retry.click()
    assert "0.1.41" in dialog.preview.toPlainText() and dialog._worker is None
    status.helper_version = "0.1.41"
    dialog.retry.click()
    worker = dialog._worker
    worker.failed.emit("Нет ответа")
    worker.finish()
    assert dialog.retry.isVisible() and "Не удалось" in dialog.preview.toPlainText()
    dialog.retry.click()
    worker = dialog._worker
    worker.succeeded.emit(dict(FIRST, votingVersionGuid="other", questions=[{"text": "Чужая повестка"}]))
    worker.finish()
    assert "Версия" in dialog.preview.toPlainText() and "Чужая" not in dialog.preview.toPlainText()
    dialog.retry.click()
    worker = dialog._worker
    worker.succeeded.emit(dict(FIRST, questions=[]))
    worker.finish()
    assert "не передала" in dialog.preview.toPlainText() and not dialog.retry.isVisible()
    assert dialog.choose.isEnabled()


def test_close_while_request_is_running(dialog, qt_app):
    worker = select(dialog, 0)
    dialog.reject()
    dialog.deleteLater()
    qt_app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert worker.isRunning()
    worker.failed.emit("Поздний ответ")
    worker.finish()


def test_chooser_changes_basis_only_on_confirmation_in_single_and_both_bulk_dialogs(desktop, monkeypatch):
    page = fees.fee_page(desktop, monkeypatch)
    page.store.save_context(page._house_id, dict(fees.context(), protocols=[FIRST, SECOND]))
    page.repository.create_house_tariff(house_id=page._house_id, amount="15.12", start_year=2026, start_month=1)
    saved = {k: v for k, v in FIRST.items() if k != "votingForm"}
    record_id = page.store.save_local(page._house_id, dict(fees.DOCUMENT, protocol=saved))
    page._refresh_table(record_id)
    def cancel():
        window = desktop.app.activeModalWidget()
        window.table.selectRow(1)
        window.reject()

    def confirm():
        window = desktop.app.activeModalWidget()
        window.table.selectRow(1)
        window.choose.click()

    QTimer.singleShot(0, cancel)
    page._choose_protocol()
    assert page._protocol == saved
    QTimer.singleShot(0, lambda: desktop.app.activeModalWidget().choose.click())
    page._choose_protocol()
    assert page._protocol == saved and not page._dirty
    QTimer.singleShot(0, confirm)
    page._choose_protocol()
    assert page._protocol == SECOND
    for window in (FeeGenerationDialog(page), FeeAmendmentDialog(page, [record_id])):
        try:
            window.show()
            QTest.qWait(5)
            old = window.protocol_combo.currentIndex()
            QTimer.singleShot(0, cancel)
            window.agenda_button.click()
            assert window.protocol_combo.currentIndex() == old
            QTimer.singleShot(0, confirm)
            window.agenda_button.click()
            assert window.protocol_combo.currentData() == SECOND
        finally:
            window.reject()
            window.deleteLater()

def test_real_worker_with_local_gateway_double_checks_scope_and_does_not_save(page, qt_app, monkeypatch):
    calls = []

    def execute(command, payload, **kwargs):
        calls.append((command, payload))
        return dict(FIRST, questions=[{"text": "Ровно так указано в ГИС"}])

    page.integration_gateway = SimpleNamespace(
        status=lambda: SimpleNamespace(gis_page_ready=True, helper_version="0.1.41"), execute=execute)
    urls = []
    monkeypatch.setattr(agenda.QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or True)
    window = agenda.FeeProtocolDialog(page, page, [FIRST, SECOND])
    before = page.repository.connection.total_changes
    try:
        window.show()
        window.table.selectRow(0)
        window.table.selectRow(1)
        window.table.selectRow(0)
        for _ in range(100):
            QTest.qWait(15)
            if calls and window._worker is None:
                break
        assert len(calls) == 1
        assert calls[0][1]["organizationContext"]["ogrn"] == "1022600000540"
        assert calls[0][1]["votingGuid"] == FIRST["votingGuid"]
        assert "Ровно так указано в ГИС" in window.preview.toPlainText()
        window.open_card.click()
        assert urls == ["https://my.dom.gosuslugi.ru/organization-cabinet/#!/voting/card/view/"
                        + FIRST["votingGuid"] + "?fromTab=3"]
        assert before == page.repository.connection.total_changes
    finally:
        window.reject()
        window.deleteLater()
