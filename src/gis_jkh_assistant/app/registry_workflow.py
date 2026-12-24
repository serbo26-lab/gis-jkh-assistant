"""Registry workflow presentation, without changing GIS commands or domain models."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone

from PySide6.QtWidgets import QDialog, QInputDialog

from gis_jkh_assistant.gis_files.work_lists import WorkListExportError
from gis_jkh_assistant.gis_files.work_lists.exporter import _prepare_items
from gis_jkh_assistant.gis_integration.organization_context import (
    MIN_ORGANIZATION_ROUTING_HELPER_VERSION, helper_supports_organization_routing,
)

from .workflow_widgets import prerequisite_step


def work_list_fingerprint(page, work_list_id: str) -> str:
    """Track the actual composition and period, ignoring server metadata changes."""
    work_list = page.repository.get_work_list(work_list_id)
    if work_list is None:
        return ""
    items = page.repository.list_work_list_items(work_list_id)
    data = {
        "period": (
            work_list.start_year,
            work_list.start_month,
            work_list.end_year,
            work_list.end_month,
        ),
        "items": [
            (
                item.position,
                item.work_guid,
                item.work_code,
                item.work_name,
                item.price,
                item.volume,
                item.quantity,
                item.cost,
            )
            for item in items
        ],
    }
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode("utf-8")).hexdigest()


def mark_work_list_saved(page, work_list_id: str, fingerprint: str | None = None) -> None:
    page.repository.set_setting(
        f"ui_work_list_saved:{work_list_id}",
        fingerprint if fingerprint is not None else work_list_fingerprint(page, work_list_id),
    )


def can_initialize_draft_baseline(page, work_list) -> bool:
    """Only a metadata-only remote draft can acquire a baseline without a save.

    Existing row edits have no timestamps in the domain model, so registry/status
    synchronization cannot prove that an older local composition matches GIS.
    """
    if page.repository.list_work_list_items(work_list.id):
        return False
    try:
        updated = datetime.fromisoformat(work_list.updated_at or "")
        synced = datetime.fromisoformat(work_list.gis_last_sync_at or "")
    except ValueError:
        return False
    updated = updated.replace(tzinfo=updated.tzinfo or timezone.utc)
    synced = synced.replace(tzinfo=synced.tzinfo or timezone.utc)
    return updated <= synced


def check_work_list(page) -> None:
    """Use the exporter's established row checks for the explicit local review step."""
    if page.flush_pending_changes() is False:
        period = page._current_period()
        if period[:2] > period[2:]:
            page._composition_review_error = "Начало периода не может быть позже окончания."
        elif page.has_pending_save_error():
            page._composition_review_error = "Сначала сохраните исправленный период и состав перечня."
        else:
            page._composition_review_error = "Восстановлены прежние даты. Проверьте их и повторите проверку."
        page.operation_status.set_text("Проверьте период • " + page._composition_review_error)
        page.operation_status.show()
        refresh_work_lists(page)
        return
    work_list_id = page._current_work_list_id
    if not work_list_id:
        return
    work_list = page.repository.get_work_list(work_list_id)
    if work_list is None:
        return
    error = page.repository.work_list_management_period_error(
        work_list.house_id,
        start_year=work_list.start_year,
        start_month=work_list.start_month,
        end_year=work_list.end_year,
        end_month=work_list.end_month,
    )
    items = page.repository.list_work_list_items(work_list_id)
    if not error:
        try:
            prepared = _prepare_items(items)
            if not prepared:
                error = "Заполните значения хотя бы одной работы или услуги."
        except WorkListExportError as exc:
            error = str(exc)
    if error:
        page._composition_review_error = str(error)
        page.repository.set_setting(f"ui_work_list_checked:{work_list_id}", None)
        page.operation_status.set_text("Проверьте состав • " + str(error))
        page.operation_status.setProperty("tone", "warning")
        page.operation_status.show()
    else:
        page._composition_review_error = ""
        page.repository.set_setting(
            f"ui_work_list_checked:{work_list_id}",
            work_list_fingerprint(page, work_list_id),
        )
        page.operation_status.set_text(
            f"Состав проверен • заполнено {len(prepared)} из {len(items)} строк. "
            "Справочник ГИС будет проверен при сохранении проекта."
        )
        page.operation_status.setProperty("tone", "success")
        page.operation_status.show()
    refresh_work_lists(page)


def replace_from_template(page) -> None:
    """Select a composition template at the table, separately from list creation."""
    labels = [page.template_combo.itemText(i) for i in range(1, page.template_combo.count())]
    if not labels:
        page._manage_templates()
        return
    dialog = QInputDialog(page)
    dialog.setWindowTitle("Заменить состав по шаблону")
    dialog.setLabelText("Шаблон состава:")
    dialog.setComboBoxItems(labels)
    dialog.setComboBoxEditable(False)
    dialog.setOption(QInputDialog.InputDialogOption.UseListViewForComboBoxItems, True)
    dialog.setOkButtonText("Выбрать шаблон")
    dialog.setCancelButtonText("Отмена")
    dialog.resize(min(600, page.window().width() - 40),
                  min(480, page.window().height() - 80))
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    label = dialog.textValue()
    dialog.deleteLater()
    if accepted:
        page.template_combo.setCurrentIndex(labels.index(label) + 1)
        page._replace_current_from_template()


def _connection_reason(page) -> str:
    gateway = page.integration_gateway
    if gateway is None:
        return "Подключите браузерный помощник и откройте личный кабинет ГИС ЖКХ."
    status = gateway.status()
    if not status.running:
        return "Служба связи с браузером не запущена. Перезапустите программу и проверьте подключение в «Настройках»."
    if not status.helper_connected:
        return "Подключите браузерный помощник в личном кабинете ГИС ЖКХ."
    if not status.gis_page_ready:
        return "Откройте личный кабинет ГИС ЖКХ в подключённом браузере."
    if not helper_supports_organization_routing(getattr(status, "helper_version", None)):
        minimum = ".".join(map(str, MIN_ORGANIZATION_ROUTING_HELPER_VERSION))
        return f"Для безопасного выбора вкладки УО требуется браузерный помощник {minimum}+."
    return ""


def refresh_row_selection(page):
    selected = bool(page.items_table.selectionModel().hasSelection())
    page.remove_works_button.setEnabled(selected and page.clear_works_button.isEnabled())
    page.remove_works_button.setToolTip(
        page.clear_works_button.toolTip() if not page.clear_works_button.isEnabled() else
        "Удалить выбранные работы из перечня." if selected else "Выделите одну или несколько строк в таблице."
    )


def refresh_work_lists(page) -> None:
    if not hasattr(page, "workflow"):
        return
    selected = page._current_work_list_id
    work_list = page.repository.get_work_list(selected) if selected else None
    house_id = page.house_combo.currentData()
    house = page.repository.get_house(house_id) if house_id else None
    pending = bool(getattr(page, "has_pending_save_error", lambda: False)())
    busy = bool(page._integration_busy or getattr(page, "_workflow_busy", False) or pending)
    for widget in (page.organization_combo, page.house_combo, page.registry_combo, page.work_lists):
        widget.setEnabled(not busy and widget.count() > 0)
    page.year_spin.setEnabled(not busy and bool(house))
    page.template_combo.setEnabled(not busy and bool(house) and page.template_combo.count() > 1)
    for group in (page.details_card, page.export_group, page.danger_group):
        group.setVisible(bool(work_list))
    connection = _connection_reason(page)
    remote_reason = "Сначала повторите локальное сохранение." if pending else "Дождитесь завершения текущей операции." if busy else connection
    if not remote_reason and (not house or not house.house_object_guid):
        remote_reason = "Загрузите сведения о доме в разделе «Дома»: нужен идентификатор ГИС."
    page.network_hint.setText(remote_reason)
    page.network_hint.setVisible(bool(remote_reason))
    page.load_gis_lists_button.setToolTip(remote_reason or "Загрузить все перечни выбранного дома из ГИС ЖКХ.")
    page.sync_gis_button.setToolTip(remote_reason or "Проверить текущее состояние выбранного перечня в ГИС ЖКХ.")
    status = str(work_list.gis_status or "").upper() if work_list else ""
    editable = bool(work_list and status in {"", "NOT_FOUND", "CANCELLED", "DRAFT"})
    page.creation_toggle.setEnabled(bool(house) and not busy)
    page.templates_button.setEnabled(bool(page.organization_combo.currentData()) and not busy)
    from_template = bool(page.template_combo.currentData())
    cached = bool(connection and (editable or from_template) and page._cached_directory())
    template_blocked = from_template and bool(connection) and not cached
    template_reason = "Для шаблона нужен справочник работ. Подключите помощник или выберите «Без шаблона»." if template_blocked else ""
    page.create_button.setEnabled(bool(house) and not busy and not template_blocked)
    wait = "Сначала повторите локальное сохранение." if pending else "Дождитесь завершения операции." if busy else ""
    prerequisite = wait or ("" if house else "Сначала выберите дом.")
    page.house_combo.setToolTip(wait or page.house_combo.currentText() or "Добавьте дом в разделе «Дома».")
    page.creation_toggle.setToolTip(prerequisite or (
        "Скрыть параметры создания перечня." if page.creation_toggle.isChecked() else
        "Выбрать год и шаблон для нового перечня."
    ))
    page.year_spin.setToolTip(prerequisite or "Год нового перечня или копии выбранного перечня.")
    page.template_combo.setToolTip(prerequisite or (
        "Выберите состав для нового перечня." if page.template_combo.count() > 1 else
        "Шаблонов пока нет. Можно создать пустой перечень."
    ))
    page.create_button.setToolTip(prerequisite or template_reason or (
        "Создать перечень по выбранному шаблону." if from_template else "Создать пустой перечень на указанный год."
    ))
    page.templates_button.setToolTip(wait or ("Просмотреть и изменить шаблоны выбранной УО."
                                            if page.organization_combo.currentData() else "Сначала выберите УО."))
    page.delete_button.setToolTip(wait or "Удалить перечень и связанные данные из программы. Размещение в ГИС сохранится.")
    page.load_export_template_button.setToolTip(remote_reason or "Получить из ГИС шаблон Excel для выгрузки перечня дома.")
    page.load_export_template_file_button.setToolTip(wait or "Выбрать ранее скачанный официальный шаблон Excel.")
    page.export_button.setToolTip(wait or ("Заполнить файл Excel данными выбранного перечня."
                                          if work_list else "Сначала выберите перечень."))
    page.upload_to_gis_button.setToolTip(wait or connection or (
        "Отправить файл перечня в ГИС." if page.upload_to_gis_button.isEnabled() else
        "Для отправки файла выберите перечень, который ещё не загружен в ГИС."
    ))
    page.approve_gis_button.setToolTip(wait or connection or (
        "Разместить сохранённый в ГИС проект перечня." if status == "DRAFT" else
        "Перечень уже размещён." if status == "APPROVED" else "Сначала сохраните перечень как проект в ГИС."
    ))
    page.create_from_current_button.setEnabled(bool(work_list) and not busy and not from_template)
    page.create_from_current_button.setToolTip(prerequisite or (
        "Выберите «Без шаблона», чтобы копировать выделенный перечень без шаблона." if from_template else
        "Скопировать состав выбранного перечня на указанный выше год." if work_list else
        "Сначала выберите исходный перечень."
    ))
    page.delete_button.setEnabled(bool(work_list) and not busy)
    page.export_button.setEnabled(bool(work_list) and not busy)
    has_rows = bool(work_list and page.items_table.rowCount())
    page.save_as_template_button.setEnabled(has_rows and not busy)
    page.save_as_template_button.setToolTip(wait or ("Сохранить состав как шаблон." if has_rows else "Сначала добавьте работы в перечень."))
    for widget in (
        page.start_month,
        page.start_year,
        page.end_month,
        page.end_year,
        page.items_table,
        page.add_works_button,
        page.replace_from_template_button,
    ):
        widget.setEnabled(editable and not busy)
    for button in (page.clear_works_button, page.lazy_fill_button):
        button.setEnabled(editable and not busy and has_rows)
    edit_reason = wait or ("Сначала выберите перечень." if not work_list else
                           "Размещённый перечень доступен только для просмотра." if status == "APPROVED" else
                           "Проверьте статус перечня в ГИС." if not editable else "")
    empty_reason = edit_reason or ("" if has_rows else "Сначала добавьте работы в перечень.")
    page.clear_works_button.setToolTip(empty_reason or "Удалить все строки состава, сохранив сам перечень.")
    page.lazy_fill_button.setToolTip(empty_reason or "Распределить сумму между работами перечня по процентам.")
    for field in (page.start_month, page.start_year, page.end_month, page.end_year):
        field.setToolTip(edit_reason or ("Начало периода перечня." if field in (page.start_month, page.start_year)
                                         else "Последний месяц периода перечня включительно."))
    refresh_row_selection(page)
    if pending and editable:
        # Retained input can still be corrected; replacing its owner is blocked.
        for widget in (page.items_table, page.start_month, page.start_year, page.end_month, page.end_year):
            widget.setEnabled(True)
    for widget in (page.add_works_button, page.replace_from_template_button):
        widget.setEnabled(editable and not busy and (cached or not connection))
        widget.setToolTip(
            edit_reason or ("" if cached else connection) or (
                "Выбрать работы из справочника и добавить к составу." if widget is page.add_works_button else
                "Заменить текущий состав работами из выбранного шаблона."
            ) + (" Используется сохранённый справочник УО." if cached else "")
        )
    page.cancel_gis_button.setVisible(status == "APPROVED")
    page.cancel_gis_button.setEnabled(page.cancel_gis_button.isEnabled() and not busy)
    page.cancel_gis_button.setToolTip(
        remote_reason or "После подтверждения отмены ГИС и программа удалят связанные план, фиксацию "
        "и оценку качества. Состав перечня сохранится."
    )
    page.project_save_button.setEnabled(has_rows and editable and not remote_reason)
    page.project_save_button.setToolTip(remote_reason or (
        "Сначала добавьте работы в перечень." if not has_rows else
        "Этот перечень доступен только для просмотра." if not editable else
        "Сохранить текущий состав как проект в ГИС без размещения."
    ))
    page.directory_button.setEnabled(bool(page.organization_combo.currentData()) and not busy and not connection)
    stamp = page.repository.get_setting(f"ui.directory.updated.{page.organization_combo.currentData()}")
    page.directory_button.setToolTip(wait or connection or (
        "Получить справочник работ выбранной УО." + (f" Последнее обновление — {stamp}." if stamp else "")
        if page.organization_combo.currentData() else "Выберите УО."
    ))
    if hasattr(page, "list_selector"):
        page.list_selector.queue_sync()
    page.project_actions.setEnabled(bool(work_list) and not busy)
    page.project_actions.sync()
    page.xlsx_network_actions.sync()
    page.xlsx_network_actions.setEnabled(not busy and not connection)
    page.context_status.setVisible(bool(work_list))
    page.items_hint.setText(
        "Локальные изменения сохраняются автоматически. Заполните цену, объём и количество "
        "либо количество и стоимость."
        if editable
        else "Перечень размещён. Отмена размещения удалит связанные данные."
        if status == "APPROVED"
        else "Перечень доступен для просмотра. Нажмите «Проверить статус», чтобы уточнить состояние в ГИС."
        if work_list
        else "Выберите существующий перечень или создайте новый."
    )
    if not house:
        title, detail, action = prerequisite_step(page, "", "")
        page.workflow.show_step(0, title, detail, "context", action,
                                reason="Дождитесь завершения операции." if busy else "")
        return
    if page.creation_toggle.isChecked():
        page.workflow.show_step(
            0,
            "Создание нового перечня",
            "Укажите год. Создайте перечень с нуля, по шаблону или скопируйте выбранный.",
            "create",
            "Создать перечень",
            reason="Дождитесь завершения операции." if busy else template_reason,
        )
        return
    if work_list is None:
        existing = page.work_lists.count() > 0
        page.workflow.show_step(
            0, "Выберите период перечня" if existing else "Создайте перечень дома" if remote_reason else "Загрузите или создайте перечень дома",
            "Выберите период в таблице." if existing else
            "Нажмите «Новый перечень», чтобы указать год и начальный состав." if remote_reason else
            "Нажмите «Загрузить перечни дома» или «Новый перечень».",
            None if existing else "new", "" if existing else "Новый перечень",
            reason="Дождитесь завершения операции." if busy else "",
        )
        return
    historical = (work_list.end_year, work_list.end_month) < (date.today().year, date.today().month)
    state = page._work_list_status_text(work_list)
    qualifiers = ["Исторический период"] if historical else []
    qualifiers.append("Редактируется локально" if editable else "Только просмотр")
    page.context_status.setText(" • ".join([work_list.period_label, state, *qualifiers]))
    items = page.repository.list_work_list_items(work_list.id)
    fingerprint = work_list_fingerprint(page, work_list.id)
    checked = (
        page.repository.get_setting(f"ui_work_list_checked:{work_list.id}") == fingerprint
        and not page._period_dirty
    )
    saved = page.repository.get_setting(f"ui_work_list_saved:{work_list.id}")
    dirty = bool(
        (saved != fingerprint if status == "DRAFT" else saved and saved != fingerprint)
        or page._period_dirty
    )
    if status == "APPROVED":
        page.workflow.show_step(
            3,
            "Перечень размещён",
            "Состав доступен для просмотра. Следующий этап — планирование "
            "по этому же дому и перечню.",
            "next",
            "Перейти к планированию",
            reason="Дождитесь завершения операции." if busy else "",
            completed=True,
        )
    elif status == "IMPORT_SENT":
        page.workflow.show_step(
            2,
            "ГИС обрабатывает перечень",
            "ГИС приняла файл. Нажмите «Проверить статус», чтобы узнать, готов ли проект к размещению.",
            "sync",
            "Проверить готовность проекта",
            reason=remote_reason,
        )
    elif status == "DRAFT" and not dirty:
        page.workflow.show_step(
            3,
            "Проект в ГИС готов к размещению",
            "Проверьте параметры проекта. После размещения станет доступно планирование.",
            "publish",
            "Разместить",
            reason=remote_reason,
        )
    elif status in {"", "NOT_FOUND", "CANCELLED", "DRAFT"}:
        if not items:
            page.workflow.show_step(
                0,
                "Заполните состав перечня",
                "Нажмите «Добавить работу», выберите работы из справочника УО и заполните таблицу.",
                "add",
                "Добавить работу",
                reason="Дождитесь завершения операции." if busy else "" if cached else connection,
            )
        elif not checked:
            page.workflow.show_step(
                1,
                "Проверьте локальный состав" + (" • есть изменения" if dirty else ""),
                getattr(page, "_composition_review_error", "") or
                "Нажмите «Проверить состав». Программа проверит период и значения в таблице без отправки в ГИС.",
                "check",
                "Проверить состав",
                reason="Дождитесь завершения операции." if busy else "",
            )
        else:
            page.workflow.show_step(
                2,
                "Состав проверен • сохраните проект",
                "Нажмите «Сохранить проект в ГИС». После проверки проекта его можно будет разместить.",
                "save" if status in {"CANCELLED", "DRAFT"} else "prepare",
                "Сохранить проект",
                reason=remote_reason,
            )
    else:
        page.workflow.show_step(
            2,
            "Проверьте состояние в ГИС",
            "Статус перечня требует проверки перед следующим шагом.",
            "sync",
            "Проверить статус",
            reason=remote_reason,
        )


def refresh_houses(page) -> None:
    if not hasattr(page, "workflow"):
        return
    organization_id = page.organization_combo.currentData()
    house = page.repository.get_house(page._current_house_id) if page._current_house_id else None
    busy = bool(
        page._bulk_operation_name
        or page._bulk_worker_running()
        or getattr(page, "_workflow_busy", False)
    )
    page.organization_combo.setEnabled(not busy and page.organization_combo.count() > 0)
    page.house_list.setEnabled(not busy and page.house_list.count() > 0)
    page.card_widget.setEnabled(not busy and bool(house))
    connection = _connection_reason(page)
    ready = bool(organization_id and not busy and not connection)
    page.organization_context_label.setText(page.organization_combo.currentText() or "Не выбрана — откройте раздел «УО»")
    page.add_house_button.setEnabled(bool(organization_id) and not busy)
    page.gis_actions_button.setEnabled(ready)
    houses = page.repository.list_houses(organization_id) if organization_id else []
    page.search_edit.setEnabled(not busy and bool(houses or page.search_edit.text()))
    has_linked = any(item.house_object_guid for item in houses)
    unavailable = ("Дождитесь завершения операции." if busy else
                   "Сначала выберите организацию в разделе «УО»." if not organization_id else connection)
    local_reason = "Дождитесь завершения операции." if busy else ("" if organization_id else "Выберите УО.")
    page.add_house_button.setToolTip(local_reason or "Создать карточку дома выбранной УО без загрузки из ГИС.")
    page.import_button.setToolTip(local_reason or "Добавить дома из файла XLSX, выгруженного из ГИС ЖКХ.")
    page.import_house_data_button.setToolTip(local_reason or "Проверить и применить изменения из шаблона «Данные домов».")
    page.delete_house_button.setToolTip(local_reason or (
        "Удалить из программы дом, его перечни, планы, фиксацию и оценки. Данные в ГИС сохранятся."
        if house else "Выберите дом в списке."
    ))
    for button, action, prerequisite in (
        (page.sync_houses_button, page.sync_houses_action, ""),
        (page.sync_all_management_button, page.sync_management_action, "" if houses else "Сначала добавьте дома."),
        (page.sync_all_work_lists_button, page.sync_work_lists_action,
         "" if has_linked else "Нажмите «Загрузить дома», чтобы получить идентификаторы ГИС."),
    ):
        reason = unavailable or prerequisite
        button.setEnabled(not reason)
        button.setToolTip(reason or (
            "Загрузить дома выбранной УО и их идентификаторы из ГИС." if button is page.sync_houses_button else
            "Получить сроки управления и договоры всех домов УО." if button is page.sync_all_management_button else
            "Загрузить перечни работ и услуг по всем связанным с ГИС домам УО."
        ))
        action.setToolTip(button.toolTip())
        action.setEnabled(not reason)
    page.sync_management_button.setEnabled(bool(house and house.house_object_guid) and ready)
    page.sync_management_button.setToolTip(unavailable or (
        "Обновить сроки и реквизиты договора выбранного дома." if house and house.house_object_guid
        else "Нажмите «Загрузить дома», чтобы связать дом с ГИС."
    ))
    page.import_button.setEnabled(bool(organization_id) and not busy)
    from .portfolio_import import eligible_lists
    has_lists = bool(organization_id and eligible_lists(page.repository, organization_id))
    for kind, button in page.portfolio_import_buttons.items():
        if kind == "fees":
            from gis_jkh_assistant.management_fees import helper_supports_fees
            status = page.integration_gateway.status() if page.integration_gateway else None
            supported = bool(status and helper_supports_fees(status.helper_version))
            has_houses = any(item.fias_house_guid for item in houses)
            button.setEnabled(ready and supported and has_houses)
            button.setToolTip("Дождитесь завершения операции." if busy else connection
                              or ("Обновите помощник до 0.1.34 или новее." if not supported else "")
                              or ("Сначала загрузите дома выбранной УО." if not has_houses else "")
                              or "Размещённые тарифы и основания всех домов УО. Локальные тарифы не перезаписываются; перечни не требуются.")
            continue
        reason = ("Дождитесь завершения операции." if busy else connection
                  or ("Сначала загрузите размещённые перечни из ГИС ЖКХ." if not has_lists else ""))
        button.setEnabled(ready and has_lists)
        button.setToolTip(reason or (
            "Все периоды размещённых перечней выбранной УО. Существующие локальные данные пропускаются без перезаписи. "
            + ("Рекомендуемый порядок: планирование → фиксация → оценка; каждый импорт доступен отдельно." if kind != "plan" else "")
        ))
    page.export_house_data_button.setEnabled(bool(houses) and not busy)
    page.export_house_data_button.setToolTip(local_reason or ("Сохранить данные домов и тарифы выбранной УО в Excel." if houses else "Сначала добавьте дома."))
    page.import_house_data_button.setEnabled(bool(organization_id) and not busy)
    page.delete_house_button.setEnabled(bool(house) and not busy)
    if not organization_id:
        page.workflow.show_step(
            0, "Добавьте управляющую организацию",
            "В разделе «УО» можно выбрать организацию, добавить её вручную или получить из ГИС ЖКХ.",
            "organization", "Открыть раздел «УО»",
            reason="Дождитесь завершения операции." if busy else "",
        )
    elif not page.house_list.count():
        searching = bool(page.search_edit.text().strip())
        page.workflow.show_step(
            1,
            "Поиск не дал результатов" if searching else "Добавьте дом вручную или из XLSX" if connection else "Загрузите реестр домов УО",
            "Измените адрес в поиске."
            if searching
            else "Нажмите «Добавить дом вручную» или «Импортировать дома из XLSX…» под списком домов."
            if connection
            else "Нажмите «Загрузить дома», чтобы получить список из ГИС. Отдельный дом можно добавить вручную.",
            "reset_search" if searching else "load",
            "Сбросить поиск" if searching else "Загрузить дома из ГИС",
            reason=("Дождитесь завершения операции." if busy else "")
            if searching
            else ("Дождитесь завершения операции." if busy else connection),
        )
    elif not house:
        page.workflow.show_step(
            1,
            "Выберите дом",
            "Выберите адрес в списке слева, чтобы открыть карточку.",
            None,
            "Выберите дом слева",
            reason="Дом пока не выбран.",
        )
    elif not house.house_object_guid:
        page.workflow.show_step(
            2,
            "Свяжите дом с ГИС ЖКХ",
            "Нажмите «Загрузить дома». Для обмена перечнями программе нужны идентификаторы дома из ГИС.",
            "load",
            "Загрузить сведения о доме",
            reason="Дождитесь завершения операции." if busy else connection,
        )
    else:
        detail = "Проверьте период управления, площадь и тарифы в карточке. "
        detail += "Выбранный дом будет сохранён при переходе к перечням."
        page.workflow.show_step(
            3,
            "Дом выбран",
            detail,
            "next",
            "Перейти к перечням",
            reason="Дождитесь завершения операции." if busy else "",
        )
