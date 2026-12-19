"""Regressions for explicit month/period actions and GIS-compatible fact input."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from gis_jkh_assistant.app.fixation_page import FixationPage
from gis_jkh_assistant.app.quality_page import QualityAssessmentPage
from gis_jkh_assistant.database import Repository
from gis_jkh_assistant.gis_integration import IntegrationStatus


class OfflineGateway:
    def status(self):
        return IntegrationStatus(running=True, helper_connected=True,
                                 gis_page_ready=True, helper_version="0.1.30")

    def execute(self, *_args, **_kwargs):
        raise AssertionError("These regressions must never send GIS requests")


@pytest.fixture(scope="module")
def qt_app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


@pytest.fixture
def pages(qt_app, tmp_path):
    repository = Repository(tmp_path / "monthly-ui.db")
    organization = repository.create_organization(name="Тестовая УО", ogrn="1022600000300")
    house = repository.create_house(organization_id=organization.id, address="Тестовый дом",
                                    fias_house_guid="house-fias", house_object_guid="house-object")
    work_list = repository.create_work_list(house_id=house.id, base_year=2026, items=[
        SimpleNamespace(position=1, work_code="12", work_name="Работа по стоимости",
                        work_guid="total-work", price=None, volume=None, quantity="12", cost="1200"),
        SimpleNamespace(position=2, work_code="13", work_name="Работа по цене и объёму",
                        work_guid="components-work", price="10", volume="2", quantity="12", cost=None),
    ])
    repository.update_work_list_gis_state(work_list.id, gis_work_list_guid="work-list", gis_status="APPROVED")
    plan = repository.get_or_create_work_plan(work_list_id=work_list.id, year=2026)
    for item in repository.list_work_plan_items(plan.id):
        repository.update_work_plan_month(item.id, month=1, count=1)
    fixation = FixationPage(repository, OfflineGateway())
    quality = QualityAssessmentPage(repository, OfflineGateway())
    yield SimpleNamespace(repository=repository, work_list=work_list, fixation=fixation, quality=quality)
    for page in (fixation, quality):
        page.deleteLater()
    qt_app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    repository.close()


@pytest.mark.parametrize("page_name,month_button,period_button,month_method,period_method", [
    ("fixation", "fill_month_button", "fill_period_button", "_fill_month_from_plan", "_fill_year_from_plan"),
    ("fixation", "load_month_button", "load_period_button", "_load_selected_month_from_gis", "_load_year_from_gis"),
    ("fixation", "publish_month_button", "publish_period_button", "_publish_selected_month", "_publish_year"),
    ("quality", "form_month_button", "form_period_button", "_form_month_from_fixation", "_form_year_from_fixation"),
    ("quality", "auto_act_month_button", "auto_act_period_button", "_auto_generate_month_act", "_auto_generate_year_acts"),
    ("quality", "load_gis_button", "load_period_button", "_load_from_gis", "_load_year_from_gis"),
    ("quality", "save_button", "save_period_button", "_save_project", "_save_year_projects"),
    ("quality", "publish_button", "publish_period_button", "_publish", "_publish_year"),
    ("quality", "clear_values_button", "clear_period_values_button", "_clear_month_values", "_clear_year_values"),
])
def test_direct_actions_keep_exact_scope(pages, monkeypatch, page_name, month_button,
                                        period_button, month_method, period_method):
    page = getattr(pages, page_name)
    calls = []
    monkeypatch.setattr(page, month_method, lambda: calls.append("month"))
    monkeypatch.setattr(page, period_method, lambda: calls.append("period"))
    for scope in ("month", "period"):
        page.scope_switcher.set_scope(scope)
        for name in (month_button, period_button):
            button = getattr(page, name)
            assert button.menu() is None
            button.setEnabled(True)
            menus = (page.month_actions, page.period_actions) + (
                (page.acts_actions,) if page_name == "quality" else (page.data_actions,)
            )
            for menu in menus:
                menu.sync()
            action = next(action for menu in menus for action, source, _when in menu.entries if source is button)
            assert action.isVisible() and action.isEnabled()
            action.trigger()
    assert calls == ["month", "period", "month", "period"]


def test_fact_columns_grouped_and_plan_reference_optional(pages):
    page = pages.fixation
    assert [page.table.horizontalHeaderItem(i).text() for i in range(1, 5)] == [
        "Цена факт", "Объём факт", "Кол-во факт", "Стоимость факт",
    ]
    assert all(page.table.isColumnHidden(i) for i in range(5, 9))
    page.plan_reference_checkbox.setChecked(True)
    assert not any(page.table.isColumnHidden(i) for i in range(5, 9))
    assert all(not page.table.item(0, i).flags() & Qt.ItemFlag.ItemIsEditable for i in range(5, 9))


def test_planned_input_modes_exist_even_before_filling(pages):
    page = pages.fixation
    assert not page.table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable
    assert not page.table.item(0, 2).flags() & Qt.ItemFlag.ItemIsEditable
    assert page.table.item(0, 3).flags() & Qt.ItemFlag.ItemIsEditable
    assert page.table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable
    assert page.table.item(1, 1).flags() & Qt.ItemFlag.ItemIsEditable
    assert page.table.item(1, 2).flags() & Qt.ItemFlag.ItemIsEditable
    assert not page.table.item(1, 4).flags() & Qt.ItemFlag.ItemIsEditable
    page._select_month(2)
    assert not page.table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable
    assert page.table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable


def test_explicit_fill_and_edit_calculate_detailed_cost(pages):
    page = pages.fixation
    page._fill_month_from_plan()
    total, detailed = pages.repository.list_work_fixation_items(page._current_period_id)
    assert (total.fact_price, total.fact_amount, total.fact_count, total.fact_total_cost) == (None, None, 1, "100")
    assert (detailed.fact_price, detailed.fact_amount, detailed.fact_count, detailed.fact_total_cost) == ("10", "2", 1, "20.00")
    page.table.item(1, 3).setText("2")
    assert page.table.item(1, 4).text() == "40.00"
    detailed = pages.repository.list_work_fixation_items(page._current_period_id)[1]
    assert detailed.fact_total_cost == "40.00"
    page.table.item(0, 3).setText("3")
    total = pages.repository.list_work_fixation_items(page._current_period_id)[0]
    assert total.fact_count == 3
    assert total.fact_total_cost == "100"


def test_load_preserves_existing_fact_values(pages):
    page = pages.fixation
    item = pages.repository.list_work_fixation_items(page._current_period_id)[0]
    pages.repository.update_work_fixation_item(item.id, fact_price="1", fact_amount="1",
                                               fact_count=3, fact_total_cost="100")
    page._load_table()
    saved = pages.repository.list_work_fixation_items(page._current_period_id)[0]
    assert (saved.fact_price, saved.fact_amount, saved.fact_count, saved.fact_total_cost) == ("1", "1", 3, "100")
    assert page.table.item(0, 1).text() == "1"
    assert not page.table.item(0, 1).flags() & Qt.ItemFlag.ItemIsEditable


@pytest.mark.parametrize("column,value", [(3, "4"), (4, "125")])
def test_correcting_total_row_removes_incompatible_legacy_components(pages, column, value):
    page = pages.fixation
    item = pages.repository.list_work_fixation_items(page._current_period_id)[0]
    pages.repository.update_work_fixation_item(item.id, fact_price="1", fact_amount="1",
                                               fact_count=3, fact_total_cost="100")
    page._load_table()
    page.table.item(0, column).setText(value)
    corrected = pages.repository.list_work_fixation_items(page._current_period_id)[0]
    assert corrected.fact_price is None
    assert corrected.fact_amount is None
    assert corrected.fact_count == (4 if column == 3 else 3)
    assert corrected.fact_total_cost == ("125" if column == 4 else "100")
    assert page.table.item(0, 1).text() == page.table.item(0, 2).text() == ""


def test_period_save_available_while_displayed_month_is_empty(pages):
    page = pages.quality
    item = page.store.list_items(page._current_period_id)[0]
    page.store.update_item(item.id, included=True, cost=None, days_count=None, cost_reduction=None)
    page._select_month(2)
    for scope in ("month", "period"):
        page.scope_switcher.set_scope(scope)
        page._refresh_gis_buttons()
        assert not page.save_button.isEnabled()
        assert page.save_period_button.isEnabled()
        assert not page.publish_button.isEnabled()
        assert not page.publish_period_button.isEnabled()  # January requires an act.
        assert "акт" in page.publish_period_button.toolTip()


def test_quality_act_choices_explain_violation_and_upload(pages, monkeypatch):
    page = pages.quality
    explanation = page.acts_explanation.text()
    assert page.upload_acts_button.text().rstrip("…") in explanation
    assert "Акт нарушения качества" in explanation
    assert "укажите плату за месяц и число дней нарушения" in explanation
    assert "Поля перерасчёта оставьте пустыми" in explanation
    assert "Проект можно сохранить без актов" in explanation
    assert "Для размещения приложите акты к работам" in explanation
    page.acts_help_button.click()
    assert not page.acts_explanation.isHidden()
    assert page.acts_help_button.text() == "Скрыть пояснение"
    page.acts_help_button.click()
    assert page.acts_explanation.isHidden()
    assert page.acts_help_button.text() == "Об актах"
    calls = []
    monkeypatch.setattr(page, "_open_month_acts", lambda **kwargs: calls.append(kwargs))
    page.upload_acts_button.click()
    page.create_act_button.click()
    assert calls == [{"start_upload": True}, {"start_generate": True}]


def test_danger_actions_are_direct_and_keep_confirmation(pages, monkeypatch):
    page = pages.fixation
    calls = []
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: calls.append("confirm") or QMessageBox.StandardButton.No)
    for button in (page.clear_month_button, page.clear_period_button):
        assert button.objectName() == "DangerButton"
        assert button.menu() is None
    page._fill_month_from_plan()
    page.clear_month_button.click()
    page.clear_period_button.click()
    assert calls == ["confirm", "confirm"]
    for name in ("clear_values_button", "clear_period_values_button", "cancel_button"):
        button = getattr(pages.quality, name)
        assert button.objectName() == "DangerButton"
        assert button.menu() is None


def test_recalculation_requires_inclusion_and_a_violation_or_existing_values(pages):
    page = pages.quality
    editable = Qt.ItemFlag.ItemIsEditable
    assert not page.table.item(0, 0).flags() & editable
    assert not page.clear_values_button.isEnabled()
    assert not page.auto_act_month_button.isEnabled()
    page.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert page.auto_act_month_button.isEnabled()
    assert page.save_button.isEnabled()
    assert not page.publish_button.isEnabled()
    assert not any(page.table.item(0, c).flags() & editable for c in (2, 3))
    item = page.store.list_items(page._current_period_id)[0]
    act = page.store.add_act(
        item_id=item.id, act_type="QUALITY_VIOLATION_ACT", number="1", reg_date="31.01.2026",
        period_from="01.01.2026", period_to="31.01.2026", file_name="test.pdf",
        description=None, content_type="application/pdf", content=b"test",
    )
    page._month_changed()
    assert not page.auto_act_month_button.isEnabled()
    assert not page.publish_button.isEnabled()
    assert all(page.table.item(0, c).flags() & editable for c in (2, 3))
    page.table.item(0, 2).setText("3100")
    page.table.item(0, 3).setText("1")
    assert float(page.store.get_item(item.id).cost_reduction) == 100
    assert page.publish_button.isEnabled()
    assert page.clear_values_button.isEnabled()
    page.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not page.table.item(0, 2).flags() & editable
    assert page.store.get_item(item.id).cost == "3100"
    assert page.store.act_link_item_ids(act.id) == [item.id]
    second = page.store.list_items(page._current_period_id)[1]
    page.store.update_item(second.id, included=True, cost="250", days_count=None, cost_reduction=None)
    page._month_changed()
    assert page.table.item(1, 3).flags() & editable


def test_bulk_preparation_skips_months_without_sources(pages, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: QMessageBox.Ok)
    fact, quality = pages.fixation, pages.quality
    assert not fact.clear_month_button.isEnabled()
    assert not quality.form_month_button.isEnabled()
    fact._select_month(2)
    assert not fact.fill_month_button.isEnabled() and fact.fill_period_button.isEnabled()
    assert fact.table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable
    fact.table.item(0, 4).setText("777")
    assert fact.clear_month_button.isEnabled()
    fact.fill_period_button.click()
    assert pages.repository.list_work_fixation_items(fact._current_period_id)[0].fact_total_cost == "777"
    assert fact._current_month == 2
    quality._select_month(3)
    assert not quality.form_month_button.isEnabled() and quality.form_period_button.isEnabled()
    quality.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    quality.form_period_button.click()
    assert quality._current_month == 3 and quality.table.item(0, 0).checkState() == Qt.Checked
    assert {p.month for p in quality.store.list_periods(pages.work_list.id, year=2026)} == {1, 2, 3}
    quality.period_from.setCurrentIndex(2)
    assert not quality.form_period_button.isEnabled()
    assert quality.save_period_button.isEnabled()
    quality.period_to.setCurrentIndex(0)
    assert quality.period_from.currentData() == quality.period_to.currentData() == 1
    assert quality.form_period_button.isEnabled()


@pytest.mark.parametrize("kind", ["quality", "fixation"])
def test_period_bounds_follow_list_and_year_but_not_month_or_connection(pages, kind):
    page = getattr(pages, kind)
    pages.repository.update_work_list_period(
        pages.work_list.id, start_year=2026, start_month=8, end_year=2027, end_month=1,
    )
    page._work_list_changed()
    assert (page.period_from.currentData(), page.period_to.currentData()) == (8, 12)
    assert page.period_from.count() == 5
    assert not page.month_buttons[7].isEnabled()
    page.period_to.setCurrentIndex(1)
    page._select_month(11)
    page._refresh_integration_status()
    assert (page.period_from.currentData(), page.period_to.currentData()) == (8, 9)
    page.year_combo.setCurrentIndex(page.year_combo.findData(2027))
    assert page._current_month == 1
    assert page.period_to.currentData() == 1 and not page.period_to.isEnabled()
    assert not page.period_from.isEnabled()
    page.work_list_combo.setCurrentIndex(-1)
    assert not page.year_combo.isEnabled()
    assert not page.table.isEnabled()
    assert not page.period_from.isEnabled() and not page.period_to.isEnabled()
    assert not any(button.isEnabled() for button in page.month_buttons.values())
    assert not page.publish_period_button.isEnabled() and not page.load_period_button.isEnabled()


def test_mixed_selection_header_keyboard_navigation(pages, qt_app):
    from PySide6.QtTest import QTest
    page = pages.quality
    page.table.item(0, 0).setCheckState(Qt.Checked)
    page.show()
    qt_app.processEvents()
    page.include_all_button.setFocus()
    assert qt_app.focusWidget() is page.include_all_button
    QTest.keyClick(page.include_all_button, Qt.Key_Tab)
    assert qt_app.focusWidget() is page.exclude_all_button
    QTest.keyClick(page.exclude_all_button, Qt.Key_Backtab)
    assert qt_app.focusWidget() is page.include_all_button
    page.close()
