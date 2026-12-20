"""Availability of desktop controls on fictional data only."""
import test_ui_workflow as workflows
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QDialog, QMessageBox

from gis_jkh_assistant.app.act_requisites_dialog import ActPersonDialog
from gis_jkh_assistant.app.dialogs import HouseDialog, HouseTariffDialog
from gis_jkh_assistant.app.fixation_dialogs import AddUnplannedWorkDialog
from gis_jkh_assistant.app.quality_dialogs import AddQualityActDialog
from gis_jkh_assistant.app.work_directory_dialog import WorkDirectorySelectionDialog

desktop, qt_app = workflows.desktop, workflows.qt_app


def test_directory_counter_includes_checked_rows_outside_search(qt_app):
    dialog = WorkDirectorySelectionDialog([{"name": "Крыша"}, {"name": "Лифт"}])
    assert not dialog.add_button.isEnabled()
    dialog.select_visible_button.click()
    assert dialog.add_button.isEnabled()
    assert not dialog.select_visible_button.isEnabled()
    dialog.search_edit.setText("Лифт")
    assert "вне фильтра: 1" in dialog.counter_label.text()
    assert len(dialog.selected_options()) == 2
    dialog.clear_button.click()
    assert not dialog.clear_button.isEnabled()
    assert not dialog.add_button.isEnabled()
    dialog.deleteLater()


def test_tariff_and_act_require_complete_fields(qt_app, tmp_path):
    tariff = HouseTariffDialog(default_start_year=2026, default_start_month=4)
    assert not tariff.save_button.isEnabled()
    tariff.amount_edit.setText("25,40")
    assert tariff.save_button.isEnabled()
    tariff.end_date_edit.clear()
    assert not tariff.save_button.isEnabled()
    tariff.deleteLater()

    act = AddQualityActDialog(year=2026, month=7)
    assert not act.save_button.isEnabled()
    act.number_edit.setText("123")
    assert not act.save_button.isEnabled()
    act._file_path = tmp_path / "test.pdf"
    act.file_edit.setText("test.pdf")
    assert act.save_button.isEnabled()
    act.period_from.setDate(act.period_to.date().addDays(1))
    assert not act.save_button.isEnabled()
    act.deleteLater()


def test_month_recommendation_follows_selected_month(desktop):
    page = workflows._select_page(desktop, 3)
    page._select_month(1)
    assert page.publish_month_button.property("recommended")
    desktop.repository.set_setting(f"ui.remote_probe.fixation.{page._current_period_id}", "missing")
    page._month_changed()
    assert "локально" in page.current_commands_label.text()
    assert "в ГИС сведений не было" in page.current_commands_label.toolTip()
    page._select_month(2)
    assert not page.publish_month_button.property("recommended")
    assert not page.clear_month_button.isEnabled()
    assert page.clear_month_button.toolTip()
    assert page.month_buttons[2].property("monthState") in page.current_commands_label.text()


def test_empty_profile_routes_to_first_missing_step(qt_app, tmp_path, monkeypatch):
    repo = workflows.Repository(tmp_path / "empty.db")
    gateway = workflows.FakeGateway()
    gateway.ready = False
    monkeypatch.setattr(workflows.main_window, "LocalIntegrationGateway", lambda: gateway)
    window = workflows.main_window.MainWindow(repo)
    window.integration_status_timer.stop()
    window.show()

    def visit(page):
        window.navigation.setCurrentRow(window.pages.indexOf(page))
        workflows._settle(qt_app)

    try:
        for page in (window.work_lists_page, window.planning_page, window.fixation_page, window.quality_page):
            visit(page)
            assert not page.house_combo.isEnabled()
            assert not page.list_selector.isEnabled()
            page.workflow.primary.click()
            assert window.pages.currentWidget() is window.organizations_page
        visit(window.houses_page)
        assert not window.houses_page.search_edit.isEnabled()
        fees = window.management_fees_page
        visit(fees)
        assert not fees.house_combo.isEnabled() and not fees.new_button.isEnabled()
        assert "УО" in fees.empty.text() and not fees.reason.isVisible()
        assert not fees.editor.isVisible()
    finally:
        window.close()
        window.deleteLater()
        qt_app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        repo.close()


def test_create_house_while_filtered_and_continue_to_list(desktop, monkeypatch):
    org = desktop.window.organizations_page
    desktop.window.navigation.setCurrentRow(desktop.window.pages.indexOf(org))
    org.form.name_edit.clear()
    assert org.cancel_button.isEnabled() and not org.save_button.isEnabled()
    org.cancel_button.click()
    assert org.form.name_edit.text() == desktop.organization.name
    page = workflows._select_page(desktop, 0)
    page.search_edit.setText("Нет такого дома")
    assert page.search_edit.isEnabled() and not page.house_list.isEnabled()
    address = "Учебная улица, д. 17"

    def add(dialog):
        assert not dialog.save_button.isEnabled()
        dialog.address_edit.setText(address)
        dialog.save_button.click()
        return dialog.result()

    monkeypatch.setattr(HouseDialog, "exec", add)
    page.add_house_button.click()
    workflows._settle(desktop.app)
    assert page.search_edit.text() == "" and page.house_list.isEnabled()
    assert page.address_edit.text() == address
    house_id = page._current_house_id
    lists = workflows._select_page(desktop, 1)
    assert lists.house_combo.currentData() == house_id
    assert lists.creation_toggle.isEnabled() and not lists.details_card.isVisible()
    assert not lists.list_selector.isEnabled()
    lists.creation_toggle.click()
    assert lists.year_spin.isEnabled() and lists.create_button.isEnabled()
    assert not lists.template_combo.isEnabled() and not lists.create_from_current_button.isEnabled()
    lists.year_spin.setValue(2027)
    lists.create_button.click()
    assert not lists.creation_toggle.isChecked()
    assert lists.details_card.isVisible() and lists.start_year.value() == 2027
    page = workflows._select_page(desktop, 0)
    page.search_edit.setText("Учебная")
    page.refresh_organizations()
    assert page.search_edit.text() == "Учебная"
    other = desktop.repository.create_organization(name="Вторая УО", ogrn="1022600000541")
    desktop.repository.create_house(organization_id=other.id, address="Новый дом")
    page.refresh_organizations(select_id=other.id)
    assert not page.search_edit.text() and page.house_list.count() == 1


def test_signatory_and_optional_representative(qt_app):
    director = ActPersonDialog(organization=True)
    assert not director.suggest_button.isEnabled() and not director.save_button.isEnabled()
    director.edits["full_name"].setText("Иванов Иван Иванович")
    assert director.suggest_button.isEnabled()
    director.edits["full_name"].editingFinished.emit()
    director.edits["full_name"].setText("Петров Иван Иванович")
    director.edits["full_name"].editingFinished.emit()
    assert director.edits["name_genitive"].text() == "Петрова Ивана Ивановича"
    director.edits["name_genitive"].setText("Ручная форма")
    director.edits["full_name"].setText("Сидоров Иван Иванович")
    director.edits["full_name"].editingFinished.emit()
    assert director.edits["name_genitive"].text() == "Ручная форма"
    director.edits["valid_from"].setText("01.01.2026")
    assert not director.save_button.isEnabled()
    director.basis.setCurrentText("Устав")
    assert director.save_button.isEnabled()
    director.edits["valid_to"].setText("31.12.2025")
    assert not director.save_button.isEnabled() and director.validation.text()
    director.edits["valid_to"].clear()
    director.basis.setCurrentText("Иное")
    assert not director.edits["basis_number"].isEnabled() and not director.save_button.isEnabled()
    director.edits["basis_text"].setText("решения учредителя")
    assert director.save_button.isEnabled()
    customer = ActPersonDialog()
    customer.edits["full_name"].setText("Иванова Мария Ивановна")
    assert customer.save_button.isEnabled()
    assert not customer.edits["basis_date"].isEnabled()
    customer.basis.setCurrentText("Решение ОСС")
    assert customer.edits["basis_date"].isEnabled()
    customer.edits["basis_date"].setText("31.02.2026")
    assert not customer.save_button.isEnabled()
    customer.edits["basis_date"].setText("28.02.2026")
    assert customer.save_button.isEnabled()


def test_unplanned_work_validates_only_active_mode(qt_app):
    dialog = AddUnplannedWorkDialog([{"name": "Уборка"}])
    assert not dialog.save_button.isEnabled()
    dialog.price_edit.setText("10")
    dialog.amount_edit.setText("2")
    dialog.count_edit.setText("3")
    assert dialog.save_button.isEnabled()
    dialog.amount_edit.clear()
    assert not dialog.save_button.isEnabled()
    dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("total"))
    dialog.count_edit.clear()
    for value in ("", "NaN", "Infinity", "-1"):
        dialog.cost_edit.setText(value)
        assert not dialog.save_button.isEnabled()
    dialog.cost_edit.setText("120,50")
    assert dialog.save_button.isEnabled()
    dialog.count_edit.setText("0,5")
    assert not dialog.save_button.isEnabled()
    dialog.count_edit.clear()
    dialog.save_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_offline_plan_to_fact_to_quality(desktop, monkeypatch):
    desktop.gateway.ready = False
    desktop.window._refresh_integration_status()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok)
    plan = workflows._select_page(desktop, 2)
    item = desktop.repository.list_work_plan_items(plan._current_plan_id)[0]
    desktop.repository.apply_work_plan_distribution(
        plan._current_plan_id, [(item.id, month, 0) for month in range(1, 13)]
    )
    plan._load_table()
    assert plan.workflow._key == "fill" and not plan.load_gis_button.isEnabled()
    plan.distribute_button.click()
    workflows._settle(desktop.app)
    assert plan.clear_button.isEnabled() and not plan.publish_button.isEnabled()
    fact = workflows._select_page(desktop, 3)
    fact._select_month(2)
    assert fact.workflow._key == "fill" and not fact.load_month_button.isEnabled()
    fact.fill_month_button.click()
    workflows._settle(desktop.app)
    quality = workflows._select_page(desktop, 4)
    quality._select_month(2)
    assert quality.workflow._key == "form" and not quality.load_gis_button.isEnabled()
    quality.form_month_button.click()
    workflows._settle(desktop.app)
    assert not quality.save_button.isEnabled()
    assert quality.table.item(0, 0).checkState().value


def test_copy_uses_the_year_from_the_creation_form(desktop, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    monkeypatch.setattr(QInputDialog, "getInt", lambda *args: (2021, False))
    page = workflows._select_page(desktop, 1)
    page.creation_toggle.click()
    page.year_spin.setValue(2028)
    page.create_from_current_button.click()
    clone = desktop.repository.get_work_list(page._current_work_list_id)
    assert clone.base_year == 2028 and clone.id != desktop.work_list.id
    assert desktop.repository.list_work_list_items(clone.id)
    assert not page.creation_toggle.isChecked()
    page.creation_toggle.click()
    desktop.gateway.ready = False
    page.template_combo.addItem("Учебный", "local-template")
    page.template_combo.setCurrentIndex(1)
    assert not page.create_button.isEnabled() and not page.create_from_current_button.isEnabled()
    desktop.repository.set_setting(f"ui.directory.{desktop.organization.id}", '[{"name":"Работа"}]')
    page._refresh_workflow()
    assert page.create_button.isEnabled() and not page.create_from_current_button.isEnabled()
    page.template_combo.setCurrentIndex(0)
    assert page.create_from_current_button.isEnabled()
