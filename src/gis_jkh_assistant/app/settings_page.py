"""Settings for the desktop workspace; changes are saved immediately."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from PySide6.QtCore import Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QRadioButton, QWidget

from gis_jkh_assistant.database import Repository

from .page_layouts import page_root
from .error_messages import error_text
from .workflow_widgets import HelpToggle, SectionCard
from .icons import set_button_icon, set_label_icon

_SHARED_CONTEXT_KEY = "ui.shared_context_enabled"
_THEME_KEY = "ui.theme"
_NEXT_STEP_PANEL_KEY = "ui.next_step_panel_enabled"
SESSION_CONNECTION_GUIDANCE = (
    "Откройте вкладку ГИС ЖКХ и проверьте личный кабинет. "
    "Если сайт показывает форму входа, войдите снова. "
    "Если сайт недоступен или идут технические работы, "
    "дождитесь восстановления и повторите операцию."
)
_CONNECTION_RECOVERY_STEPS = (
    '1. Откройте личный кабинет ГИС в браузере, где установлен помощник.\n'
    '2. Проверьте, что «ГИС ЖКХ помощник» включён в расширениях этого профиля.\n'
    '3. Обновите вкладку ГИС. Если связи нет, перезапустите программу.\n'
    'Если помощник уже установлен, добавлять его повторно не нужно.'
)


def session_diagnostics(status) -> str:
    if not (status.running and status.helper_connected and status.gis_page_ready):
        return ""
    details = []
    tab_state = getattr(status, "session_tab_state", None)
    if tab_state == "frozen":
        details.append("Браузер приостановил вкладку ГИС ЖКХ. Откройте её для возобновления проверки.")
    elif tab_state == "discarded":
        details.append("Браузер выгрузил вкладку ГИС ЖКХ из памяти. Откройте её и дождитесь загрузки.")
    last = getattr(status, "last_keep_alive_success_at", None)
    if last:
        try:
            local = datetime.fromisoformat(last.replace("Z", "+00:00")).astimezone()
        except (ValueError, OverflowError, OSError):
            pass
        else:
            details.append(f"Последняя успешная проверка — {local:%d.%m.%Y %H:%M:%S}.")
    gap = getattr(status, "last_probe_gap_seconds", None)
    if gap:
        hours, minutes = divmod(gap // 60, 60)
        duration = f"{hours} ч {minutes} мин" if hours else f"{minutes} мин"
        details.append(f"Последний перерыв между проверками — {duration}.")
    if details and len(status.browser_names) > 1 and getattr(status, "session_browser", None):
        details.insert(0, f"Проверка сессии в браузере {status.session_browser}")
    return "\n".join(details)


def _performance_help(browsers: tuple[str, ...]) -> str:
    instructions = []
    if "Microsoft Edge" in browsers:
        instructions.append("Edge — Настройки → Система и производительность → Производительность.")
    if "Google Chrome" in browsers or "Chromium" in browsers:
        instructions.append("Chrome и Chromium — Настройки → Производительность (если раздел доступен).")
    if instructions:
        instructions.insert(0, "Если проверки прерываются в фоне, добавьте адрес кабинета в список всегда активных сайтов.")
        instructions.append("Адреса кабинетов — https://my.dom.gosuslugi.ru и https://lk.dom.gosuslugi.ru.")
    if "Яндекс Браузер" in browsers:
        instructions.append(
            "Яндекс Браузер — Настройки → Системные → Производительность. "
            "Если проверки прерываются в фоне, проверьте параметры спящего режима и выгрузки вкладок. "
            "Эти настройки действуют на все сайты."
        )
    return "\n".join(instructions)


class SettingsPage(QWidget):
    sharedContextChanged = Signal(bool)
    themeChanged = Signal(str)
    scaleChanged = Signal(int)
    nextStepPanelChanged = Signal(bool)
    helperSetupRequested = Signal()

    def __init__(self, repository: Repository, parent=None) -> None:
        super().__init__(parent)
        self.repository = repository

        root = page_root(self, "Настройки", "Рабочий контекст, оформление и связь с ГИС ЖКХ")
        self.save_status.setText("Изменения настроек сохраняются автоматически")
        context = SectionCard("Рабочий контекст")
        hint = QLabel(
            "УО выбирается в разделе «УО» и действует во всей программе. Общий выбор переносит дом, перечень и год между разделами."
        )
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        context.setToolTip(hint.text())
        self.shared_radio = QRadioButton("Общий выбор")
        self.shared_radio.setToolTip("При переходе между разделами сохранять выбор дома, перечня и периода.")
        self.independent_radio = QRadioButton("Независимый выбор в каждом разделе")
        self.independent_radio.setToolTip("Запоминать дом и период отдельно для каждого раздела. УО остаётся общей.")
        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.shared_radio)
        group.addButton(self.independent_radio)
        context.body.addWidget(self.shared_radio)
        context.body.addWidget(self.independent_radio)
        self.context_explanation = QLabel(
            "УО общая для всех разделов и выбирается в разделе «УО». В общем режиме дом, перечень и период переносятся между разделами. В независимом каждый раздел запоминает свой выбор."
        )
        self.context_explanation.setWordWrap(True)
        self.context_explanation.setObjectName("Muted")
        context.body.addWidget(self.context_explanation)
        enabled = self.repository.get_setting(_SHARED_CONTEXT_KEY) == "1"
        self.shared_radio.setChecked(enabled)
        self.independent_radio.setChecked(not enabled)
        self.shared_radio.toggled.connect(self._shared_toggled)
        root.addWidget(context)
        context.setMaximumWidth(900)

        appearance = SectionCard("Оформление")
        self.light_radio = QRadioButton("Светлая тема")
        self.dark_radio = QRadioButton("Тёмная тема")
        self.light_radio.setToolTip("Сразу применить светлую тему во всех разделах.")
        self.dark_radio.setToolTip("Сразу применить тёмную тему во всех разделах.")
        set_button_icon(self.light_radio, "sun")
        set_button_icon(self.dark_radio, "moon")
        themes = QButtonGroup(self)
        themes.setExclusive(True)
        themes.addButton(self.light_radio)
        themes.addButton(self.dark_radio)
        theme_row = QHBoxLayout()
        theme_row.addWidget(self.light_radio)
        theme_row.addWidget(self.dark_radio)
        theme_row.addStretch(1)
        appearance.body.addLayout(theme_row)
        self.dark_radio.setChecked(self.theme_name() == "dark")
        self.light_radio.setChecked(self.theme_name() == "light")
        self.light_radio.toggled.connect(lambda checked: self._theme_toggled("light", checked))
        self.dark_radio.toggled.connect(lambda checked: self._theme_toggled("dark", checked))
        # Keep the handle for older integrations, but expose no enlargement UI.
        # Native Windows DPI remains Qt's responsibility.
        self.scale_combo = QComboBox(self)
        self.scale_combo.setObjectName("InterfaceScale")
        self.scale_combo.addItem("100% — Обычный", 100)
        self.scale_combo.setEnabled(False)
        self.scale_combo.hide()
        root.addWidget(appearance)
        appearance.setMaximumWidth(900)

        guidance = SectionCard("Панель следующего шага")
        self.next_step_panel_checkbox = QCheckBox()
        self.next_step_panel_checkbox.setAccessibleName("Панель следующего шага")
        self.next_step_panel_checkbox.setChecked(self.next_step_panel_enabled())
        self._update_next_step_panel_label()
        self.next_step_panel_checkbox.toggled.connect(self._next_step_panel_toggled)
        guidance.body.addWidget(self.next_step_panel_checkbox)
        guidance_hint = QLabel(
            "Показывает следующий шаг под заголовком раздела. "
            "Если скрыть панель, все команды останутся доступны."
        )
        guidance_hint.setObjectName("Muted")
        guidance_hint.setWordWrap(True)
        guidance.body.addWidget(guidance_hint)
        root.addWidget(guidance)
        guidance.setMaximumWidth(900)

        connection = SectionCard("Связь с ГИС ЖКХ")
        self.connection_status = QLabel("Проверка подключения…")
        self.connection_status.setWordWrap(True)
        status_row = QHBoxLayout()
        self.connection_icon = QLabel()
        set_label_icon(self.connection_icon, "pulse")
        status_row.addWidget(self.connection_icon)
        status_row.addWidget(self.connection_status, 1)
        connection.body.addLayout(status_row)
        self.connection_hint = QLabel("Без подключения можно работать с локальными данными.")
        self.connection_hint.setObjectName("Muted")
        self.connection_hint.setWordWrap(True)
        connection.body.addWidget(self.connection_hint)
        self.recovery_steps = QLabel(_CONNECTION_RECOVERY_STEPS)
        self.recovery_steps.setObjectName("Muted")
        self.recovery_steps.setWordWrap(True)
        self.recover_connection_button = HelpToggle(
            self.recovery_steps, "Как восстановить подключение…", "Скрыть инструкцию", "инструкцию по восстановлению связи",
        )
        connection.body.addWidget(self.recover_connection_button)
        connection.body.addWidget(self.recovery_steps)

        self.helper_setup_button = QPushButton("Установить / настроить помощник…")
        set_button_icon(self.helper_setup_button, "browser-helper")
        self.helper_setup_button.setAccessibleName("Настроить браузерный помощник")
        self.helper_setup_button.setToolTip("Выбрать браузер, подготовить файлы помощника и проверить подключение.")
        self.helper_setup_button.clicked.connect(self.helperSetupRequested.emit)
        connection.body.addWidget(self.helper_setup_button, 0)
        root.addWidget(connection)
        connection.setMaximumWidth(900)

        data = SectionCard("Данные и резервная копия")
        self.open_data_folder_button = QPushButton("Открыть папку данных")
        self.open_data_folder_button.setToolTip(
            f"{self.repository.database_path.resolve().parent}\nПеред копированием папки закройте программу."
        )
        self.open_data_folder_button.clicked.connect(self._open_data_folder)
        data.body.addWidget(self.open_data_folder_button)
        backup_hint = QLabel(
            "Перед копированием закройте программу. Для переноса данных "
            "скопируйте папку целиком."
        )
        backup_hint.setObjectName("Muted")
        backup_hint.setWordWrap(True)
        data.body.addWidget(backup_hint)
        root.addWidget(data)
        data.setMaximumWidth(900)
        root.addStretch(1)

    def _open_data_folder(self) -> None:
        folder = self.repository.database_path.resolve().parent
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(
                self, "Не удалось открыть папку данных",
                f"Откройте папку вручную:\n{folder}\n\n"
                "Перед копированием закройте программу.",
            )

    def shared_context_enabled(self) -> bool:
        return self.shared_radio.isChecked()

    def theme_name(self) -> str:
        return "dark" if self.repository.get_setting(_THEME_KEY) == "dark" else "light"

    def scale_percent(self) -> int:
        return 100

    def next_step_panel_enabled(self) -> bool:
        return self.repository.get_setting(_NEXT_STEP_PANEL_KEY) != "0"

    def _update_next_step_panel_label(self) -> None:
        self.next_step_panel_checkbox.setToolTip(
            "Скрыть подсказки следующего шага. Команды останутся доступны."
            if self.next_step_panel_checkbox.isChecked() else "Показывать следующий шаг под заголовком раздела."
        )
        self.next_step_panel_checkbox.setText(
            "Включена" if self.next_step_panel_checkbox.isChecked() else "Выключена"
        )

    def _next_step_panel_toggled(self, checked: bool) -> None:
        previous = self.next_step_panel_enabled()
        if not self._save_setting(
            _NEXT_STEP_PANEL_KEY, "1" if checked else "0", "Панель следующего шага",
        ):
            self.next_step_panel_checkbox.blockSignals(True)
            self.next_step_panel_checkbox.setChecked(previous)
            self.next_step_panel_checkbox.blockSignals(False)
            self._update_next_step_panel_label()
            return
        self._update_next_step_panel_label()
        self.nextStepPanelChanged.emit(checked)

    def _scale_changed(self, _index: int) -> None:
        self.scale_combo.setCurrentIndex(0)

    def _shared_toggled(self, checked: bool) -> None:
        previous = self.repository.get_setting(_SHARED_CONTEXT_KEY) == "1"
        if not self._save_setting(_SHARED_CONTEXT_KEY, "1" if checked else "0", "Рабочий контекст"):
            for control in (self.shared_radio, self.independent_radio):
                control.blockSignals(True)
            self.shared_radio.setChecked(previous)
            self.independent_radio.setChecked(not previous)
            for control in (self.shared_radio, self.independent_radio):
                control.blockSignals(False)
            return
        self.sharedContextChanged.emit(bool(checked))

    def _theme_toggled(self, theme: str, checked: bool) -> None:
        if checked:
            previous = self.theme_name()
            if not self._save_setting(_THEME_KEY, theme, "Тема интерфейса"):
                for control in (self.light_radio, self.dark_radio):
                    control.blockSignals(True)
                self.light_radio.setChecked(previous == "light")
                self.dark_radio.setChecked(previous == "dark")
                for control in (self.light_radio, self.dark_radio):
                    control.blockSignals(False)
                return
            self.themeChanged.emit(theme)

    def _save_setting(self, key: str, value: str, name: str) -> bool:
        try:
            self.repository.set_setting(key, value)
        except (sqlite3.DatabaseError, OSError, ValueError) as exc:
            self.save_status.setText("Локально: ошибка сохранения")
            QMessageBox.warning(self, "Настройка не сохранена", error_text(
                exc, context=name, effect="Сохранена прежняя настройка; изменение не применено.",
            ))
            return False
        self.save_status.setText("Локально: сохранено")
        return True

    def set_connection_status(
        self, text: str, *, helper_connected: bool | None = None,
        gis_page_ready: bool | None = None,
        session_renewal_failed: bool = False,
        browsers: tuple[str, ...] = (),
    ) -> None:
        self.connection_status.setText(text)
        if helper_connected is None:
            return
        self.helper_setup_button.setText(
            "Настроить / обновить помощник…" if helper_connected
            else "Установить / настроить помощник…"
        )
        session_problem = helper_connected and gis_page_ready and session_renewal_failed
        if session_problem:
            self.recover_connection_button.set_show_text("Как проверить сессию ГИС ЖКХ…")
            performance = _performance_help(browsers)
            self.recovery_steps.setText(
                SESSION_CONNECTION_GUIDANCE
                + "\nЛокальная работа доступна. Повторная установка помощника не нужна."
                + ("\n" + performance if performance else "")
            )
        else:
            self.recover_connection_button.set_show_text(
                "Как открыть вкладку ГИС ЖКХ…" if helper_connected and not gis_page_ready
                else "Как восстановить подключение…"
            )
            self.recovery_steps.setText(_CONNECTION_RECOVERY_STEPS)
        # The troubleshooting entry is distinct from the setup wizard, and
        # does not assert that installing the extension fixes a lost session.
        connected = helper_connected and gis_page_ready and not session_problem
        self.connection_hint.setVisible(not connected and not session_problem)
        self.recover_connection_button.setVisible(not connected)
        if connected:
            self.recover_connection_button.setChecked(False)
