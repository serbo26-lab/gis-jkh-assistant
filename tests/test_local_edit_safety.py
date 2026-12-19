"""Guards for edits and interrupted local operations on temporary databases."""
import sqlite3

import pytest
from PySide6.QtWidgets import QMessageBox

import test_ui_workflow as workflows
from gis_jkh_assistant.app import houses_page

desktop, qt_app = workflows.desktop, workflows.qt_app


@pytest.fixture
def messages(monkeypatch):
    notices = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *args: notices.append(args[2]))
    return notices


def test_management_source_follows_real_edits_only(desktop, messages):
    repo = desktop.repository
    repo.update_house(desktop.house.id, management_start_date="2020-06-01",
                      management_agreement_number="12", management_data_source="gis")
    page = workflows._select_page(desktop, 0)
    page.refresh_houses()
    assert page.management_source_label.text() == "ГИС ЖКХ"
    assert page.management_start_edit.text() == "01.06.2020"
    page.management_start_edit.editingFinished.emit()
    number = page.management_agreement_number_edit
    for value in ("123", "12"):
        number.setText(value)
        number.textEdited.emit(value)
    assert page.flush_pending_changes()
    assert repo.get_house(desktop.house.id).management_data_source == "gis"
    assert repo.get_house(desktop.house.id).management_start_date == "2020-06-01"
    field = page.management_start_edit
    field.setText("02.06.2020")
    field.editingFinished.emit()
    field.setText("31.02.2020")
    field.editingFinished.emit()
    assert messages and field.text() == "02.06.2020"
    assert page.flush_pending_changes()
    house = repo.get_house(desktop.house.id)
    assert house.management_data_source == "manual"
    assert house.management_start_date == "02.06.2020"


def test_failed_autosave_prevents_opening_another_house_dialog(desktop, messages, monkeypatch):
    page = workflows._select_page(desktop, 0)
    page.comment_edit.setPlainText("Правки карточки")
    opened = []

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("locked")

    with monkeypatch.context() as patch:
        patch.setattr(desktop.repository, "update_house", fail)
        patch.setattr(houses_page.HouseDialog, "exec", lambda self: opened.append(True))
        page._add_house()
        assert messages and not opened
        assert page._current_house_id == desktop.house.id
        assert page.comment_edit.toPlainText() == "Правки карточки"
    assert page.flush_pending_changes()
    assert desktop.repository.get_house(desktop.house.id).comment == "Правки карточки"


def test_quality_rejects_bad_cost_before_overwriting_recalculation(desktop, messages):
    page = workflows._select_page(desktop, 4)
    period, item = workflows._include_quality(page, 1)
    page.store.update_item(item.id, included=True, cost="31", days_count=1, cost_reduction="1")
    page._load_table()
    before = page.store.get_item(item.id)
    for text in ("ошибка", "-1", "NaN", "1e999", "1_2"):
        page.table.item(0, 2).setText(text)
        assert page.store.get_item(item.id) == before
        assert page.table.item(0, 2).text() == "31"
        assert messages and "плат" in messages.pop().lower()
    page.table.item(0, 2).setText("1 240,00")
    assert page.store.get_item(item.id).cost_reduction == "40.00"
    page.store.update_item(item.id, included=True, cost="ошибка", days_count=1, cost_reduction=None)
    assert page._validation_error(period.id, require_acts=False)
    page._load_table()
    page.table.item(0, 2).setText("")
    assert page._validation_error(period.id, require_acts=False) is None


def test_plan_clear_failure_and_excessive_count_keep_saved_values(desktop, messages, monkeypatch):
    page = workflows._select_page(desktop, 2)
    repo = desktop.repository
    before = repo.list_work_plan_months(page._current_plan_id)

    def fail(*args):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(repo, "apply_work_plan_distribution", fail)
    page._clear_year()
    assert messages
    page.table.item(0, 3).setText("99999999999999999999")
    assert len(messages) == 2
    assert page.table.item(0, 3).text() == "1"
    assert repo.list_work_plan_months(page._current_plan_id) == before


@pytest.mark.parametrize("section", ["fixation", "quality"])
@pytest.mark.parametrize("action", ["clear", "fill"])
def test_failed_second_month_rolls_back_whole_range(desktop, messages, monkeypatch, section, action):
    repo = desktop.repository
    february = repo.get_or_create_work_fixation_period(work_list_id=desktop.work_list.id, year=2026, month=2)
    repo.fill_work_fixation_from_plan(february.id)
    if section == "quality":
        page = workflows._select_page(desktop, 4)
        for month in (1, 2):
            period, item = workflows._include_quality(page, month)
            page.store.update_item(item.id, included=True, cost="31", days_count=1, cost_reduction="1")
        target, name, run = ((page.store, "clear_quality_values", page._clear_year_values) if action == "clear"
                             else (page, "_form_period_from_fixation", page._form_year_from_fixation))
    else:
        page = workflows._select_page(desktop, 3)
        target, name, run = ((repo, "clear_work_fixation_period", page._clear_period) if action == "clear"
                             else (page, "_copy_plan_to_fact", page._fill_year_from_plan))
    page.period_from.setCurrentIndex(page.period_from.findData(1))
    page.period_to.setCurrentIndex(page.period_to.findData(2))
    original = getattr(target, name)
    processed = []

    def fail_second(period_id):
        processed.append(period_id)
        if len(processed) == 2:
            raise sqlite3.OperationalError("locked")
        return original(period_id)

    monkeypatch.setattr(target, name, fail_second)
    before = list(repo.connection.iterdump())
    run()
    assert len(processed) == 2
    assert len(messages) == 1 and "изменен" in messages[0].lower()
    assert list(repo.connection.iterdump()) == before
    monkeypatch.setattr(target, name, original)
    messages.clear()
    run()
    if section == "quality":
        for period_id in processed:
            item = page.store.list_items(period_id)[0]
            assert item.included and item.cost is None and item.days_count is None
    else:
        for period_id in processed:
            item = repo.list_work_fixation_items(period_id)[0]
            assert item.fact_count == (None if action == "clear" else 1)
    assert not any("ошибка" in text.lower() for text in messages)



def test_fixation_count_outside_storage_range_restores_previous_value(desktop, messages):
    page = workflows._select_page(desktop, 3)
    page._select_month(1)
    before = desktop.repository.list_work_fixation_items(page._current_period_id)
    page.table.item(0, 3).setText("99999999999999999999")
    assert messages
    assert page.table.item(0, 3).text() == "1"
    assert desktop.repository.list_work_fixation_items(page._current_period_id) == before
