"""Explicit month and range commands using the existing operation handlers."""
import sqlite3

from PySide6.QtWidgets import QLabel, QMessageBox

from gis_jkh_assistant.work_fixation import item_has_fact

from .error_messages import context_text, error_text
from .widgets import SafeComboBox
from .workflow_widgets import CommandGroup


def apply_local_changes(page, targets, operation):
    """Commit a local command as a unit. Only database operations belong here."""
    try:
        with page.repository.connection.atomic():
            return [operation(target) for target in targets]
    except (sqlite3.DatabaseError, ValueError) as exc:
        QMessageBox.warning(page, "Не удалось сохранить изменения", error_text(
            exc, context=context_text(page), effect="Данные за выбранный период остались без изменений.",
        ))
        return None


def period_months(page, active):
    if not hasattr(page, "period_from"):
        return tuple(active)
    first = int(page.period_from.currentData() or 1)
    last = int(page.period_to.currentData() or 12)
    return tuple(month for month in active if first <= month <= last)


def source_months(page, *, quality):
    """Months that can supply this page, independently of what is currently displayed."""
    work_list_id, year = page._current_work_list_id, page.year_combo.currentData()
    if not work_list_id or not year:
        return set()
    repo = page.repository
    if quality:
        return {
            p.month for p in repo.list_work_fixation_periods(work_list_id, year=year)
            if any(item_has_fact(item) for item in repo.list_work_fixation_items(p.id))
        }
    plan = repo.get_work_plan_for_list_year(work_list_id, year)
    if not plan:
        return set()
    linked = {item.id for item in repo.list_work_plan_items(plan.id) if item.work_list_item_id}
    return {row.month for row in repo.list_work_plan_months(plan.id)
            if row.work_plan_item_id in linked and row.count > 0}


def has_recalculation(items):
    return any(item.cost or item.days_count is not None or item.cost_reduction for item in items)


def build_commands(page, card, *, quality):
    from .page_layouts import _command_row

    page.period_commands_label = QLabel()
    page.period_commands_label.setObjectName("ToolbarGroupLabel")
    page.period_from, page.period_to = SafeComboBox(), SafeComboBox()
    for combo, name in ((page.period_from, "Первый"), (page.period_to, "Последний")):
        combo.setAccessibleName(name + " месяц массовой операции")
        combo.setMinimumContentsLength(8)
        combo.setMaximumWidth(150)
        combo.currentIndexChanged.connect(lambda _index, changed=combo: _range_changed(page, changed))

    page.range_group = CommandGroup("Период для массовых действий", inline=True)
    for widget in (page.period_from, QLabel("—"), page.period_to, page.period_commands_label):
        page.range_group.actions.addWidget(widget)
    card.body.addWidget(page.range_group)
    load = page.load_gis_button if quality else page.load_month_button
    page.import_group = _command_row("Импорт из ГИС ЖКХ", load, page.load_period_button)
    card.body.addWidget(page.import_group)
    fill = page.form_month_button if quality else page.fill_month_button
    bulk = page.form_period_button if quality else page.fill_period_button
    page.preparation_group = _command_row(
        "По фактическим показателям" if quality else "По плану", fill, bulk,
    )
    card.body.addWidget(page.preparation_group)


def build_output_commands(page, root, *, quality):
    from .page_layouts import _command_row

    if quality:
        page.save_period_button.setText("Сохранить проекты периода")
        export = (page.save_button, page.publish_button, page.save_period_button, page.publish_period_button)
        danger = (page.clear_values_button, page.clear_period_values_button, page.cancel_button)
    else:
        export = (page.publish_month_button, page.publish_period_button)
        danger = (page.clear_month_button, page.clear_period_button)
    page.publish_period_button.setText("Разместить период в ГИС")
    page.export_group = _command_row("Экспорт в ГИС ЖКХ", *export)
    page.danger_group = _command_row("Очистка и аннулирование" if quality else "Очистка", *danger)
    root.addWidget(page.export_group)
    root.addWidget(page.danger_group)


def _range_changed(page, changed):
    first, last = page.period_from, page.period_to
    if first.currentIndex() > last.currentIndex():
        other = last if changed is first else first
        other.blockSignals(True)
        other.setCurrentIndex(changed.currentIndex())
        other.blockSignals(False)
    page._refresh_year_status()


def sync_range(page, active, *, locked):
    """Reset only when the list/year changes, never on a month click or a status poll."""
    from .page_layouts import MONTHS
    key = (page._current_work_list_id, page.year_combo.currentData(), tuple(active))
    for combo in (page.period_from, page.period_to):
        if getattr(page, "_range_key", None) != key:
            combo.blockSignals(True)
            combo.clear()
            for month in active:
                combo.addItem(MONTHS[month - 1], month)
            if combo is page.period_to:
                combo.setCurrentIndex(combo.count() - 1)
            combo.blockSignals(False)
        combo.setEnabled(not locked and len(active) > 1)
        combo.setToolTip(
            "Выберите размещённый перечень и год." if not active else "Дождитесь завершения операции." if locked else
            "В этом году доступен только один месяц." if len(active) == 1 else
            "Первый месяц массовой операции. Открытая таблица не изменится." if combo is page.period_from else
            "Последний месяц массовой операции включительно. Открытая таблица не изменится."
        )
    page._range_key = key


def refresh_commands(page, active):
    from .page_layouts import MONTHS
    year = page.year_combo.currentData()
    month = page._current_month
    from .workflow_widgets import status_tone
    button = page.month_buttons.get(month) if year and month in active else None
    label = page.current_commands_label
    if button is None:
        label.setText("Месяц не выбран")
        status_tone(label, "muted")
    else:
        state = button.property("monthState")
        label.setText(f"{MONTHS[month - 1]} {year} · {state}")
        status_tone(label, button.property("tone"))
    label.setToolTip(button.toolTip() if button else "")
    selected = period_months(page, active)
    page.period_commands_label.setText(f"{len(selected)} мес." if selected else "Нет доступных месяцев")
    page.period_commands_label.setToolTip(
        "Будут обработаны: " + ", ".join(f"{m:02d}.{year}" for m in selected)
        if selected else "Нет месяцев в выбранном диапазоне"
    )


def operation_months(page, work_list, year):
    from gis_jkh_assistant.work_planning import active_months_for_work_list
    return period_months(page, active_months_for_work_list(work_list, year))
