"""Availability of desktop controls on fictional data only."""
import test_ui_workflow as workflows
from gis_jkh_assistant.app.dialogs import HouseTariffDialog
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
