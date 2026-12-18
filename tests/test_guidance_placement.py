"""Guidance stays above section controls, outside the resizable work area."""

import test_ui_workflow as workflows
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from gis_jkh_assistant.app.workflow_widgets import WorkflowPanel

desktop, qt_app = workflows.desktop, workflows.qt_app


def test_guidance_follows_title_in_every_existing_working_section(desktop):
    window = desktop.window
    pages = (
        window.organizations_page, window.houses_page, window.work_lists_page,
        window.planning_page, window.fixation_page, window.quality_page,
    )
    for width in (1366, 1024):
        window.resize(width, 768)
        for page in pages:
            window.navigation.setCurrentRow(window.pages.indexOf(page))
            workflows._settle(desktop.app)
            panel = page.workflow
            body = page.page_content.layout()
            assert panel.parentWidget() is page.page_content
            assert body.indexOf(panel) == 1, (type(page).__name__, width)
            assert panel.isVisibleTo(page)
            assert panel.geometry().top() > body.itemAt(0).geometry().bottom()
            assert panel.help_button.parentWidget() is panel
            assert panel.help_button.isVisibleTo(panel)
            for name in ("context_card", "workspace_splitter", "months_card"):
                control = getattr(page, name, None)
                if control is not None and control.isVisibleTo(page):
                    assert panel.geometry().bottom() < control.mapTo(page.page_content, QPoint()).y()

    toggle = window.settings_page.next_step_panel_checkbox
    toggle.setChecked(False)
    assert all(page.workflow.isHidden() for page in pages)
    toggle.setChecked(True)
    assert all(not page.workflow.isHidden() for page in pages)
    assert all(page.page_content.layout().indexOf(page.workflow) == 1 for page in pages)
    assert window.management_fees_page.findChildren(WorkflowPanel) == []


def test_help_opens_below_stable_header_and_follows_live_context(desktop):
    window = desktop.window
    window.resize(1024, 720)
    for page in (window.organizations_page, window.houses_page, window.work_lists_page,
                 window.planning_page, window.fixation_page, window.quality_page):
        window.navigation.setCurrentRow(window.pages.indexOf(page))
        workflows._settle(desktop.app)
        panel = page.workflow
        button = panel.help_button
        assert button.text() == "Подробнее"
        assert button.property("iconName") == "chevron_down"
        assert panel.help_panel.isHidden()
        assert panel.title.isVisibleTo(page)
        right_margin = panel.width() - button.geometry().right()
        initial_size = button.size()
        collapsed = panel.height()
        button.setFocus()
        QTest.keyClick(button, Qt.Key.Key_Space)
        window._refresh_integration_status()
        workflows._settle(desktop.app)
        assert button.isChecked() and button.text() == "Скрыть"
        assert button.property("iconName") == "chevron_up"
        assert "Скрыть" in button.accessibleDescription()
        # A vertical scrollbar may reduce the width of the whole page.
        assert panel.width() - button.geometry().right() == right_margin
        assert button.size() == initial_size
        assert panel.detail.isVisibleTo(page)
        assert panel.help_panel.y() > button.geometry().bottom()
        assert panel.detail.width() >= panel.body.contentsRect().width() - 2
        assert panel.height() > collapsed
        assert all(step.isVisibleTo(page) for step in panel.step_widgets)
        button.click()
        workflows._settle(desktop.app)
        assert not button.isChecked() and button.text() == "Подробнее"
        assert panel.help_panel.isHidden()
        assert panel.height() == collapsed
        assert panel.title.isVisibleTo(page)

    quality = window.quality_page
    panel = quality.workflow
    panel.help_button.click()
    quality._select_month(2)
    workflows._settle(desktop.app)
    assert "Февраль" in panel.title.text()
    assert panel.help_button.text() == "Скрыть"
    assert panel.detail.isVisibleTo(quality)
    assert quality.load_gis_button.text() in panel.detail.text()
    assert "Загрузить" in panel.steps[0].text()
    assert panel.steps[0].property("stage") == "current"
