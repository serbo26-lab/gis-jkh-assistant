"""Present the next useful step from persisted state and existing GIS rules."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from PySide6.QtCore import Qt
from gis_jkh_assistant.gis_integration.organization_context import (
    MIN_ORGANIZATION_ROUTING_HELPER_VERSION, helper_supports_organization_routing,
)

from gis_jkh_assistant.quality_assessment import helper_supports_quality_assessment
from gis_jkh_assistant.work_fixation import helper_supports_fixations, item_has_fact
from gis_jkh_assistant.work_planning import (
    active_months_for_work_list, build_gis_work_plan_command_payload,
    helper_supports_work_plans, integral_quantity,
)

from .monthly_commands import has_recalculation, source_months
from .page_layouts import MONTHS, month_button_text, refresh_dates_button
from .workflow_state import MonthState, fixation_step, quality_step
from .workflow_widgets import prerequisite_step, recommend_command, repolish, status_tone


def connection_reason(page, supports) -> str:
    status = page.integration_gateway.status()
    if not status.running:
        return "Служба связи с браузером не запущена. Перезапустите программу и проверьте подключение в «Настройках»."
    if not status.helper_connected:
        return "Включите помощник в браузере. Если он ещё не установлен, откройте «Настройки» → «Установить / настроить помощник…»."
    if not status.gis_page_ready:
        return "Откройте ГИС ЖКХ в браузере и войдите в систему."
    if not supports(status.helper_version):
        return "Для этого действия нужен обновлённый помощник. Откройте «Настройки» → «Настроить / обновить помощник…»."
    if not helper_supports_organization_routing(status.helper_version):
        minimum = ".".join(map(str, MIN_ORGANIZATION_ROUTING_HELPER_VERSION))
        return f"Для безопасного выбора вкладки УО требуется браузерный помощник {minimum}+."
    return ""


def busy(page) -> bool:
    return bool(getattr(page, "_integration_busy", False)
                or getattr(page, "_workflow_busy", False)
                or getattr(page, "_queue_running", False))


def context_lock(page, locked: bool):
    for control in (page.organization_combo, page.house_combo, page.work_list_combo, page.year_combo):
        control.setEnabled(not locked and control.count() > 0)
    wait = "Дождитесь завершения операции." if locked else ""
    page.house_combo.setToolTip(wait or page.house_combo.currentText() or "Добавьте дом в разделе «Дома».")
    page.year_combo.setToolTip(wait or (
        f"Год работы с выбранным перечнем — {page.year_combo.currentText()}."
        if page.year_combo.count() else "Сначала выберите размещённый перечень."
    ))
    if hasattr(page, "scope_switcher"):
        page.scope_switcher.setEnabled(not locked and bool(page._current_period_id))


def _target(page):
    work_list = page.repository.get_work_list(page._current_work_list_id) if page._current_work_list_id else None
    year = page.year_combo.currentData()
    house = page.repository.get_house(work_list.house_id) if work_list else None
    return work_list, int(year) if year is not None else None, house


def _scope_label(page, active, year):
    if page._scope_is_period():
        return f"{active[0]:02d}–{active[-1]:02d}.{year} • Таблица: {MONTHS[page._current_month - 1]}" if active and page._current_month else "Нет доступных месяцев"
    month = page._current_month
    return "" if month and year else "Выберите месяц"


def _local_commands(page, quality, local, sources, clearable, auto_acts, selected):
    month = page._current_month
    fill = page.form_month_button if quality else page.fill_month_button
    bulk = page.form_period_button if quality else page.fill_period_button
    clear = page.clear_values_button if quality else page.clear_month_button
    clear_bulk = page.clear_period_values_button if quality else page.clear_period_button
    source = "фактических показателей" if quality else "плановых работ"
    fill.setEnabled(local and month in sources)
    bulk.setEnabled(local and bool(sources.intersection(selected)))
    blocked = "" if local else "Дождитесь завершения операции." if busy(page) else "Выберите размещённый перечень, год и месяц."
    fill_tip = ("Включить работы по факту. Строки с готовыми или загруженными из ГИС актами сохранятся."
                if quality else "Заменить фактические показатели плановыми. Фото и внеплановые работы сохранятся.")
    fill.setToolTip(blocked or (fill_tip if month in sources else f"В этом месяце нет {source}."))
    bulk.setToolTip(blocked or (
        f"{fill_tip} Месяцы без {source} будут пропущены." if sources.intersection(selected)
        else f"В выбранном периоде нет {source}."
    ))
    clear.setEnabled(local and month in clearable)
    clear_bulk.setEnabled(local and bool(clearable.intersection(selected)))
    value = "перерасчёта" if quality else "фактических показателей"
    effect = ("Очистить плату и дни нарушения. Акты и отметки работ сохранятся." if quality else
              "Очистить факт по плановым работам. Фото и внеплановые работы сохранятся.")
    clear.setToolTip(blocked or ("Открытый месяц. " + effect if month in clearable else f"В этом месяце нет {value} для очистки."))
    clear_bulk.setToolTip(blocked or ("Выбранный период. " + effect if clearable.intersection(selected)
                                      else f"В выбранном периоде нет {value} для очистки."))
    if quality:
        page.auto_act_month_button.setEnabled(local and month in auto_acts)
        page.auto_act_period_button.setEnabled(local and bool(auto_acts.intersection(selected)))
        for button, scope in (
            (page.auto_act_month_button, "за открытый месяц"),
            (page.auto_act_period_button, "за выбранные месяцы"),
        ):
            button.setToolTip(blocked or (
                f"Создать PDF для включённых работ {scope}. Прежние автоматические акты будут заменены, загруженные сохранятся."
                if button.isEnabled() else "Включите в оценку работы без готового или загруженного из ГИС акта."
            ))
        needs_rows = blocked or ("" if page.table.rowCount() else "В этом месяце нет работ для оценки.")
        page.upload_acts_button.setToolTip(needs_rows or "Добавить готовый файл акта и выбрать работы для него.")
        page.month_acts_button.setToolTip(needs_rows or "Открыть акты месяца, добавить файл или связать акт с работами.")
        for button in (page.month_acts_button, page.create_act_button, page.upload_acts_button):
            button.setEnabled(local and page.table.rowCount() > 0)
        checks = [page.table.item(row, 0).checkState() for row in range(page.table.rowCount())]
        page.include_all_button.setEnabled(local and Qt.CheckState.Unchecked in checks)
        page.exclude_all_button.setEnabled(local and Qt.CheckState.Checked in checks)
    else:
        page.plan_reference_checkbox.setEnabled(local and page.table.rowCount() > 0)


def refresh_monthly(page, kind: str):
    if not hasattr(page, "workflow"):
        return
    quality = kind == "quality"
    from .monthly_commands import period_months, refresh_commands, sync_range
    page.stop_queue_button.setVisible(page._queue_running)
    page.stop_queue_button.setEnabled(not getattr(page, "_stop_queue_requested", False))
    work_list, year, house = _target(page)
    active = active_months_for_work_list(work_list, year) if work_list and year else ()
    owner = getattr(page.operation_status, "_operation_owner", None)
    if owner is not None and owner != (page._current_work_list_id, year) and not busy(page):
        page.operation_status.hide()
    if hasattr(page, "data_actions"):
        month_label = f"Открытый месяц — {MONTHS[page._current_month - 1]} {year}" if page._current_month and year else "Открытый месяц — не выбран"
        period_label = f"Доступные месяцы {year} года — {active[0]:02d}–{active[-1]:02d} ({len(active)})" if active else "Доступных месяцев нет"
        page.month_actions.menu_model.setTitle(month_label)
        page.period_actions.menu_model.setTitle(period_label)
    locked = busy(page)
    context_lock(page, locked)
    has_context = bool(active and page._current_period_id)
    local = has_context and not locked
    page.table.setEnabled(local)
    if quality:
        page._update_selected_act_button()
    else:
        page.unplanned_table.setEnabled(local)
    if quality:
        table_month = MONTHS[page._current_month - 1] if page._current_month else "—"
        page.scope_hint.setText(
            f"Таблица: {table_month} {year}" if year else "Таблица: месяц не выбран"
        )
    else:
        page.scope_hint.setText(_scope_label(page, active, year))
    page.scope_hint.setVisible(bool(page.scope_hint.text()))
    page.empty_hint.setVisible(not has_context)
    supported = helper_supports_quality_assessment if quality else helper_supports_fixations
    net_reason = connection_reason(page, supported)
    net_ready = local and not net_reason
    load = page.load_gis_button if quality else page.load_month_button
    blocked = "Дождитесь завершения операции." if locked else "" if has_context else "Выберите размещённый перечень, год и месяц."
    load_reason = net_reason
    if work_list and not work_list.gis_work_list_guid:
        load_reason = "Проверьте статус перечня в ГИС ЖКХ."
    elif work_list and (not house or not (house.fias_house_guid or house.gis_house_guid)):
        load_reason = "В разделе «Дома» нажмите «Загрузить дома»: для обмена нужны идентификаторы дома из ГИС."
    for button in (load, page.load_period_button):
        button.setEnabled(local and not load_reason)
        button.setToolTip(blocked or load_reason or "Загрузить данные месяца из ГИС. Если в программе уже есть данные, перед заменой появится подтверждение.")
    page.load_period_button.setToolTip(blocked or load_reason or "Заменить локальные данные за выбранные месяцы сведениями из ГИС. Месяцы без сведений пропускаются.")
    sync_range(page, active, locked=not local)
    selected_period_months = period_months(page, active)
    unloaded = set()
    all_states = []
    periods = (page.store.list_periods(work_list.id, year=year) if quality
               else page.repository.list_work_fixation_periods(work_list.id, year=year)) if work_list and year else []
    by_month = {p.month: p for p in periods}
    snapshot_key = (page.repository.connection.total_changes, work_list.id if work_list else None, year)
    cached_key, cached_states = getattr(page, "_workflow_month_snapshot", (None, {}))
    if cached_key != snapshot_key:
        cached_states = {}
        page._source_months = source_months(page, quality=quality)
    sources = page._source_months
    clearable = set()
    auto_acts = set()
    for month, button in page.month_buttons.items():
        button.setEnabled(month in active and not locked)
        button.setChecked(month == page._current_month)
        period = by_month.get(month)
        status = str(period.gis_status or "LOCAL").upper() if period else "LOCAL"
        error = period.gis_last_error if period else None
        if month not in cached_states:
            has_data = can_clear = can_generate = False
            if period and quality:
                items = page.store.list_items(period.id)
                has_data = any(item.included for item in items)
                can_clear = has_recalculation(items)
                can_generate = any(
                    item.included and not any(not act.generated for act in page.store.list_acts(item.id))
                    for item in items
                )
            elif period:
                can_clear = any(item_has_fact(i) for i in page.repository.list_work_fixation_items(period.id))
                has_data = can_clear or page._period_has_data(period.id)
            validation = ((page._validation_error(period.id, require_acts=True) if quality
                           else page._validation_error(period.id)) if has_data else None)
            cached_states[month] = (has_data, validation, can_clear, can_generate)
        has_data, validation, can_clear, can_generate = cached_states[month]
        if can_clear:
            clearable.add(month)
        if can_generate:
            auto_acts.add(month)
        probe = page.repository.get_setting(f"ui.remote_probe.{kind}.{period.id}") if period else None
        known = bool(period and period.gis_last_sync_at) or probe in {"missing", "found"}
        if not known and not has_data:
            unloaded.add(month)
        if month not in active:
            suffix, tone = "вне периода", "muted"
        elif error or status == "ERROR":
            suffix, tone = "ошибка", "danger"
        elif probe == "missing":
            suffix, tone = ("локально" if has_data else "нет в ГИС"), "warning"
        elif status in {"SAVED", "APPROVED"}:
            suffix, tone = "размещено", "success"
        elif status == "DRAFT":
            suffix, tone = "проект в ГИС", "accent"
        elif status in {"MODIFIED", "CANCELLED"}:
            suffix, tone = ("изменено" if status == "MODIFIED" else "аннулировано"), "warning"
        else:
            suffix, tone = ("локально" if has_data else "пусто" if known else "не загружено"), ("accent" if has_data else "muted")
        button.setProperty("monthState", suffix)
        button.setText(month_button_text(month, suffix, getattr(page, "_dense_monthly", False)))
        button.setAccessibleName(f"{MONTHS[month - 1]} {year}: {suffix}")
        description = f"{MONTHS[month - 1]} {year}: {suffix}" if year else suffix
        if month in active and probe == "missing" and has_data:
            description += ". При последней проверке в ГИС сведений не было."
        if month not in active:
            description = f"{description}. Месяц не входит в период перечня." if year else "Выберите размещённый перечень и год."
        elif error:
            description += f"\n{error}"
        button.setToolTip("Дождитесь завершения операции." if locked else description)
        if button.property("tone") != tone:
            button.setProperty("tone", tone)
            repolish(button)
        if month in active:
            all_states.append(MonthState(month, status, has_data, validation, error))
    page._workflow_month_snapshot = (snapshot_key, cached_states)
    states = [s for s in all_states if s.month in selected_period_months] if page._scope_is_period() else [s for s in all_states if s.month == page._current_month]
    failed_id = page._queue_failed_period_id
    failed_period = (page.store.get_period(failed_id) if quality else page.repository.get_work_fixation_period(failed_id)) if failed_id else None
    retry_here = bool(failed_period and work_list and failed_period.work_list_id == work_list.id and failed_period.year == year)
    page.continue_queue_button.setVisible(retry_here)
    page.continue_queue_button.setEnabled(retry_here and not locked and not net_reason)
    if retry_here:
        page.continue_queue_button.setText(f"Продолжить с {MONTHS[failed_period.month - 1]} {year}")
    _local_commands(page, quality, local, sources, clearable, auto_acts, selected_period_months)
    filled = [s for s in states if s.has_data]
    ids_reason = ""
    if work_list and not work_list.gis_work_list_guid:
        ids_reason = "В разделе «Перечни работ и услуг» нажмите «Проверить статус» для выбранного перечня."
    if quality and work_list and (not house or not house.fias_house_guid or not house.house_object_guid):
        ids_reason = "В карточке дома нет нужных идентификаторов ГИС (ФИАС GUID и GUID объекта). Откройте «Дома» и нажмите «Загрузить дома»."
    if not quality and work_list and (not house or not (house.fias_house_guid or house.gis_house_guid)):
        ids_reason = "В разделе «Дома» нажмите «Загрузить дома»: для обмена нужны идентификаторы дома из ГИС."
    current = by_month.get(page._current_month)
    month_filled = [s for s in all_states if s.month == page._current_month and s.has_data]
    period_filled = [s for s in all_states if s.has_data and s.month in selected_period_months]
    eligible_by_scope = {"month": month_filled, "period": period_filled}
    if quality:
        publish_ids = {p.id for p in page._periods_with_quality_for_year("approve_quality_assessment")}
        eligible_by_scope["period"] = [s for s in period_filled if by_month[s.month].id in publish_ids]
        allowed = current and (not current.estimation_guid or str(current.gis_status or "LOCAL").upper() in {"DRAFT", "MODIFIED", "CANCELLED", "LOCAL"})
        eligible_by_scope["month"] = month_filled if allowed else []
    publish_reasons = {}
    for scope, button, targets in (
        ("month", page.publish_button if quality else page.publish_month_button, month_filled),
        ("period", page.publish_period_button, period_filled),
    ):
        candidates = eligible_by_scope[scope]
        validation_error = next((s.publish_error for s in candidates if s.publish_error), "")
        reason = net_reason or ids_reason or validation_error
        if not reason and not targets:
            reason = "Сначала заполните выбранный месяц." if scope == "month" else "В доступном периоде нет заполненных месяцев."
        if not reason and not candidates:
            reason = "Оценки уже размещены. Загрузите их из ГИС для проверки текущего состояния."
        button.setEnabled(net_ready and bool(candidates) and not reason)
        period_tip = f"Отправить {len(candidates)} заполненных мес. в границах перечня. " + (
            "Пустые и уже размещённые оценки пропускаются." if quality else
            "Ранее размещённые заполненные месяцы будут обновлены; пустые месяцы пропускаются."
        )
        month_tip = (
            "Разместить оценку открытого месяца с актами в ГИС." if quality else
            "Разместить фактические показатели открытого месяца в ГИС. Ранее размещённые данные обновятся."
        )
        button.setToolTip(blocked or reason or (month_tip if scope == "month" else period_tip))
        publish_reasons[scope] = reason
    scope = "period" if page._scope_is_period() else "month"
    eligible = eligible_by_scope[scope]
    validation = next((s.publish_error for s in eligible if s.publish_error), "")
    publish_reason = publish_reasons[scope]
    save_for_scope = None
    if quality:
        month_save_allowed = bool(month_filled) and bool(current) and (not current.estimation_guid or str(current.gis_status or "LOCAL").upper() in {"DRAFT", "MODIFIED", "LOCAL"})
        period_save_allowed = bool(page._periods_with_quality_for_year("save_quality_assessment"))
        for button, allowed, targets in ((page.save_button, month_save_allowed, month_filled),
                                        (page.save_period_button, period_save_allowed, period_filled)):
            button.setEnabled(net_ready and allowed and not ids_reason)
            reason = net_reason or ids_reason
            if not targets:
                reason = reason or "Включите работы в оценку."
            elif not allowed:
                reason = reason or "Размещённую оценку нельзя сохранить как проект; для изменений используйте размещение новой версии."
            button.setToolTip(blocked or reason or (
                "Сохранить оценку месяца в ГИС без размещения. Акты необязательны." if button is page.save_button else
                "Сохранить доступные оценки выбранного периода как проекты в ГИС. Акты необязательны."
            ))
        save_for_scope = page.save_period_button if page._scope_is_period() else page.save_button
        cancellable = bool(current and current.estimation_guid and current.gis_status in {"DRAFT", "APPROVED", "MODIFIED"})
        page.cancel_button.setEnabled(net_ready and cancellable)
        page.cancel_button.setToolTip(blocked or net_reason or (
            "Аннулировать оценку открытого месяца в ГИС. Потребуется подтверждение." if cancellable else
            "В этом месяце нет оценки ГИС, доступной для аннулирования."
        ))
    else:
        page.add_unplanned_button.setEnabled(net_ready and not ids_reason)
        page.add_unplanned_button.setToolTip(blocked or net_reason or ids_reason or
                                             "Выбрать работу из справочника ГИС и добавить её в открытый месяц.")
    step = quality_step(states) if quality else fixation_step(states)
    key, title, action, detail, stage, done = step.key, step.title, step.action, step.detail, step.stage, step.done
    reason = ""
    if not has_context:
        key, stage, done = "context", 0, frozenset()
        title, detail, action = prerequisite_step(
            page, "Нужен размещённый перечень", "Выберите размещённый перечень, год и месяц для работы."
        )
    elif retry_here:
        key, title, action, detail = "resume", "Очередь остановлена", page.continue_queue_button.text(), failed_period.gis_last_error or "Проверьте причину в строке операции и повторите оставшиеся месяцы."
        reason = net_reason
    elif quality and key == "save" and not save_for_scope.isEnabled() and not net_reason and not ids_reason:
        # An annulled remote version cannot be edited as a project by the existing helper.
        key, stage, title, action = ("acts", 1, "Подготовьте акты для новой версии", "Подготовить акты") if validation else ("publish", 3, "Оценка готова к новой версии", "Разместить")
    if quality and key == "acts" and validation and "но не указано" in validation:
        key, action = "review_acts", "Проверить акты и дни"
        detail += " Выберите указанный месяц и заполните дни в рабочей таблице."
        invalid_month = next(s.month for s in states if s.publish_error and "но не указано" in s.publish_error)
        def review():
            page._select_month(invalid_month)
            page._open_month_acts()
        page.workflow.register("review_acts", review)
    if quality and key == "next":
        unfinished = [s.month for s in all_states if s.month != page._current_month and s.status != "APPROVED"]
        following = sorted(unfinished, key=lambda month: (month <= (page._current_month or 0), month))
        if following:
            page.workflow.register("next", lambda: page._select_month(following[0]))
            detail = f"Следующая оценка: {MONTHS[following[0] - 1]} {year}."
        else:
            key, action = None, "Все оценки размещены"
    if quality and key == "form":
        missing = [s.month for s in states if not s.has_data and s.month in sources]
        if not missing and not filled:
            key, title, action, detail = "fixation", "Сначала заполните фиксацию", "К фиксации", "Сначала заполните факт в «Фиксации работ и услуг». Работы для оценки также можно отметить вручную."
            page.workflow.register("fixation", lambda: page.workflow.navigateRequested.emit(3))
        elif not missing and filled:
            applicable = [s for s in states if s.has_data]
            partial = quality_step(applicable)
            key, title, action, detail, stage, done = partial.key, partial.title, partial.action, partial.detail, partial.stage, partial.done
            detail += f" Месяцев без оценки и факта: {len(states) - len(applicable)}; они не входят в отправку."
            if key == "next":
                key, title, action = "fixation", "Все сформированные оценки размещены", "К фиксации"
                page.workflow.register("fixation", lambda: page.workflow.navigateRequested.emit(3))
    if page._scope_is_period() and filled and key in {"form", "fill"}:
        empty_months = [s.month for s in states if not s.has_data and (not quality or s.month in sources)]
        target_month = empty_months[0]
        def open_missing():
            page._select_month(target_month)
            page.scope_switcher.set_scope("month")
        page.workflow.register("missing", open_missing)
        key, action = "missing", f"Открыть {MONTHS[target_month - 1]}"
        detail = (f"Пустых месяцев: {len(empty_months)}. Откройте пропущенный месяц и заполните таблицу. "
                  "При заполнении периода уже введённые данные могут измениться.")
    if not quality and key == "fill" and work_list:
        if not any(s.month in sources for s in states):
            key, stage, title, action, detail, done = "plan", 0, "Нет плановых показателей", "К планированию", "Заполните план в разделе «Планирование». Если плана нет, фактические показатели можно внести вручную.", frozenset()
            page.workflow.register("plan", lambda: page.workflow.navigateRequested.emit(2))
    if has_context and not load_reason and any(state.month in unloaded for state in states) and not filled and not retry_here:
        page.workflow.register("load", page._load_scope_from_gis)
        key, title, stage, done = "load", "Проверьте, есть ли данные в ГИС", 0, frozenset()
        action = (page.load_period_button if page._scope_is_period() else load).text()
        detail = f"Нажмите «{action}». Если в ГИС ещё нет сведений, заполните таблицу в программе."
    if quality and key == "acts":
        action = page.month_acts_button.text()
        detail = f"{detail} Откройте «{action.rstrip('…')}» и проверьте документы по работам."
    if key in {"save", "publish"}:
        reason = net_reason or ids_reason or (publish_reason if key == "publish" else "")
    if locked:
        reason = "Дождитесь завершения операции. Затем можно будет менять дом, период и данные."
    elif retry_here:
        page.operation_status.setProperty("tone", "danger")
        page.operation_status.hide_progress()
        repolish(page.operation_status)
    recommended_commands = {
        "form": ("form_month_button", "form_period_button"),
        "save": ("save_button", "save_period_button"),
        "publish": ("publish_button", "publish_period_button") if quality
                   else ("publish_month_button", "publish_period_button"),
        "fill": ("fill_month_button", "fill_period_button"),
    }
    target = load if key == "load" else None
    if key in {"acts", "review_acts"} and quality:
        target = page.month_acts_button
    if key in recommended_commands:
        month_command, period_command = recommended_commands[key]
        target = getattr(page, period_command if page._scope_is_period() else month_command)
        action = target.text()
        if target.isEnabled():
            detail = f"{detail} Нажмите «{action}»."
        if not target.isEnabled() and not reason:
            reason = target.toolTip() or "Нет доступных данных для выбранного действия."
    if has_context and not retry_here:
        if page._scope_is_period():
            scope_label = f"Период {states[0].month:02d}–{states[-1].month:02d}.{year}" if states else ""
        else:
            scope_label = f"{MONTHS[page._current_month - 1]} {year}"
        if scope_label:
            title = f"{scope_label} · {title}"
    page.workflow.show_step(stage, title, detail, key, action, reason=reason, done=set(done))
    recommend_command(page, target if not reason and not page._scope_is_period() else None)
    refresh_commands(page, active)
    if quality and hasattr(page, "current_commands_label"):
        page.scope_hint.hide()
        page.action_scope_hint.hide()
    if hasattr(page, "list_selector"):
        page.list_selector.queue_sync()
    if quality:
        # Label the *actual period commands* independently of the displayed
        # month. The next-step button can recommend a different local action.
        if page._scope_is_period():
            if key == "publish":
                target_months = sorted(s.month for s in eligible_by_scope["period"])
            elif key == "save":
                target_months = sorted(
                    p.month for p in page._periods_with_quality_for_year(
                        "save_quality_assessment"
                    )
                )
            else:
                target_months = sorted(selected_period_months)
        else:
            target_months = [page._current_month] if page._current_month else []
        if not target_months or year is None:
            page.action_scope_hint.setText("Действие: нет доступных месяцев")
        elif page._scope_is_period():
            start, end = target_months[0], target_months[-1]
            page.action_scope_hint.setText(
                f"Действие: {start:02d}–{end:02d}.{year} "
                f"• месяцев: {len(target_months)}"
            )
        else:
            page.action_scope_hint.setText(
                f"Действие: {MONTHS[target_months[0] - 1]} {year}"
            )
        gaps = bool(
            page._scope_is_period() and target_months
            and target_months != list(range(target_months[0], target_months[-1] + 1))
        )
        page.action_months_button.setVisible(gaps)
        page.action_months_detail.setText(
            "Состав: " + ", ".join(MONTHS[m - 1] for m in target_months)
            if gaps else ""
        )
        if not gaps:
            page.action_months_button.setChecked(False)
            page.action_months_detail.hide()


def plan_fingerprint(page, plan_id: str) -> str:
    rows = [asdict(row) for row in page.repository.list_work_plan_months(plan_id)]
    # The month values and dates represent the editable plan; timestamps do not.
    value = [(r["work_plan_item_id"], r["month"], r["count"], r.get("dates_json")) for r in rows]
    return hashlib.sha256(json.dumps(sorted(value), ensure_ascii=False).encode()).hexdigest()


def mark_plan_synced(page, plan_id: str, fingerprint: str | None = None):
    page.repository.set_setting(
        f"ui.plan.synced.{plan_id}",
        plan_fingerprint(page, plan_id) if fingerprint is None else fingerprint,
    )


def refresh_planning(page):
    if not hasattr(page, "workflow"):
        return
    work_list, year, _house = _target(page)
    plan = page.repository.get_work_plan(page._current_plan_id) if page._current_plan_id else None
    locked = busy(page)
    owner = getattr(page.operation_status, "_operation_owner", None)
    if owner is not None and owner != (page._current_work_list_id, year) and not locked:
        page.operation_status.hide()
    context_lock(page, locked)
    local = bool(plan) and not locked
    page.table.setEnabled(local)
    refresh_dates_button(page)
    page.empty_hint.setVisible(not plan)
    net_reason = connection_reason(page, helper_supports_work_plans)
    load_reason = net_reason or ("" if work_list and work_list.gis_work_list_guid
                                 else "Выберите размещённый перечень с идентификатором ГИС.")
    page.load_gis_button.setEnabled(local and not load_reason)
    blocked = "Дождитесь завершения операции." if locked else "" if plan else "Выберите размещённый перечень и год."
    page.load_gis_button.setToolTip(blocked or load_reason or "Загрузить план выбранного года. Перед заменой локальных данных появится подтверждение.")
    if hasattr(page, "list_selector"):
        page.list_selector.queue_sync()
    reason = ""
    if not plan or not work_list:
        recommend_command(page)
        status_tone(page.plan_status, "muted")
        page.distribute_button.setEnabled(False)
        page.clear_button.setEnabled(False)
        page.publish_button.setEnabled(False)
        for button in (page.distribute_button, page.clear_button, page.publish_button):
            button.setToolTip(blocked or "Выберите размещённый перечень и год.")
        page.plan_status.setToolTip("")
        title, detail, action = prerequisite_step(
            page, "Нужен размещённый перечень", "Выберите размещённый перечень и год, чтобы открыть план."
        )
        page.workflow.show_step(0, title, detail, "context", action,
                                reason="Дождитесь завершения операции." if locked else "")
        if not locked:
            page.plan_status.setText("План ещё не выбран")
        return
    items = page.repository.list_work_plan_items(plan.id)
    months = page.repository.list_work_plan_months(plan.id)
    filled = any(row.count or row.dates_json for row in months)
    historical = any(item.work_list_item_id is None for item in items)
    distributable = any((integral_quantity(item.list_quantity) or 0) > 0 for item in items)
    page.distribute_button.setEnabled(local and not historical and distributable)
    page.distribute_button.setToolTip(blocked or (
        "Исторический план доступен только для просмотра." if historical else
        "Распределить количество из перечня. Значения выбранного года заменятся, конкретные даты очистятся." if distributable else
        "В перечне нет работ с целым положительным количеством."
    ))
    page.clear_button.setEnabled(local and not historical and filled)
    page.clear_button.setToolTip(blocked or (
        "Исторический план доступен только для просмотра." if historical else
        "Удалить количества и даты за выбранный год в программе. План в ГИС сохранится." if filled else
        "В плане за этот год нет значений для очистки."
    ))
    if historical:
        reason = "Исторический план содержит работы вне текущего перечня. Доступны загрузка и просмотр."
    else:
        try:
            build_gis_work_plan_command_payload(work_list_guid=work_list.gis_work_list_guid or "", year=plan.year, items=items, months=months)
        except ValueError as exc:
            reason = str(exc)
    fingerprint = plan_fingerprint(page, plan.id)
    saved = page.repository.get_setting(f"ui.plan.synced.{plan.id}")
    # Legacy timestamps alone do not prove that current values match the server.
    # Only a successfully applied load or the exact published snapshot is trusted.
    placed = bool(plan.gis_work_plan_guid and plan.gis_status == "SAVED" and saved == fingerprint and not plan.gis_last_error)
    publish_reason = net_reason or reason or ("" if filled else "Сначала заполните план.")
    page.publish_button.setEnabled(local and not publish_reason)
    page.publish_button.setToolTip(blocked or publish_reason or "Разместить план за выбранный год в ГИС. Существующий план этого года будет заменён.")
    if historical:
        key, stage, title, action, detail, done = None, 0, "Исторический план", "", "Загрузите план из ГИС, чтобы сверить его с сохранёнными данными.", set()
    elif placed:
        key, stage, title, action, detail, done = "next", 3, "План размещён в ГИС", "К фиксации", "Следующий этап — фактические показатели по месяцам.", {0, 1, 2, 3}
    elif not filled and not load_reason and not plan.gis_last_sync_at and not saved and not page.repository.get_setting(f"ui.remote_probe.plan.{plan.id}"):
        key, stage, title, action, detail, done = "load", 0, "План за этот год не загружен", "Загрузить план года", "Нажмите «Загрузить план года из ГИС». Если плана ещё нет, заполните таблицу вручную или нажмите «Автораспределить».", set()
    elif not filled:
        key, stage, title, action, detail, done = "fill", 1, "Заполните план на год", "Автораспределить", "Нажмите «Автораспределить» или укажите количество работ в ячейках нужных месяцев.", {0}
    else:
        key, stage, title, action, detail, done = "publish", 2, "Проверьте распределение по месяцам", ("Обновить план в ГИС" if plan.gis_work_plan_guid else "Разместить план"), "Сверьте количество работ с перечнем и проверьте даты. Кнопка «Разместить план года» заменит данные за этот год в ГИС.", {0, 1}
    blocking = publish_reason if key == "publish" else load_reason if key == "load" else ""
    if historical:
        blocking = reason
    if key == "load" and not distributable:
        detail = "Нажмите «Загрузить план года из ГИС». Если плана ещё нет, заполните таблицу вручную."
    if key == "fill":
        if not distributable:
            key, action = None, ""
            detail = "Для распределения нужно целое количество работ в перечне. Заполните план вручную."
        if load_reason:
            detail += " Перед отправкой проверьте, есть ли в ГИС план за этот год."
    if locked:
        blocking = "Дождитесь завершения текущей операции."
    page.workflow.show_step(stage, title, detail, key, action, reason=blocking, done=done)
    target = {"load": page.load_gis_button, "fill": page.distribute_button, "publish": page.publish_button}.get(key)
    recommend_command(page, None if blocking else target)
    if not locked:
        status = "размещён" if placed else ("изменён локально" if plan.gis_work_plan_guid else "локальный")
        probe = page.repository.get_setting(f"ui.remote_probe.plan.{plan.id}")
        if not filled:
            status = "в ГИС не найден" if probe == "missing" else "не загружен" if not plan.gis_last_sync_at else "загружен, без значений"
        tone = "success" if placed and filled else "warning" if plan.gis_work_plan_guid else "muted"
        status_tone(page.plan_status, "danger" if plan.gis_last_error else tone)
        page.plan_status.setText(f"План {year} • {status}" + (f" • ошибка: {plan.gis_last_error}" if plan.gis_last_error else ""))
        page.plan_status.setToolTip(
            f"{page.plan_status.text()}\nПоследний обмен с ГИС — {plan.gis_last_sync_at or 'ещё не выполнялся'}"
            + (f"\nИдентификатор плана в ГИС — {plan.gis_work_plan_guid}" if plan.gis_work_plan_guid else "")
        )
