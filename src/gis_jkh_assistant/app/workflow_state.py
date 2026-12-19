"""Pure workflow decisions from existing domain state, without changing GIS rules."""
from dataclasses import dataclass


@dataclass(frozen=True)
class MonthState:
    month: int
    status: str = "LOCAL"
    has_data: bool = False
    publish_error: str | None = None
    last_error: str | None = None


@dataclass(frozen=True)
class NextStep:
    stage: int
    key: str | None
    title: str
    action: str
    detail: str
    done: frozenset[int] = frozenset()


def quality_step(months: list[MonthState]) -> NextStep:
    filled = [month for month in months if month.has_data]
    if not filled or len(filled) < len(months):
        return NextStep(0, "form", "Оценка ещё не сформирована", "Сформировать оценку",
                        "Программа отметит работы по данным фиксации. Проверьте состав оценки перед отправкой.")
    unsaved = [month for month in filled if month.status in {"LOCAL", "MODIFIED", "CANCELLED", "ERROR", ""}]
    if unsaved:
        return NextStep(2, "save", "Оценка сохранена локально", "Сохранить проект",
                        "Проект можно сохранить без актов. Для размещения приложите акты к работам.", frozenset({0, 1} if all(not month.publish_error for month in filled) else {0}))
    drafts = [month for month in filled if month.status == "DRAFT"]
    if drafts:
        errors = [month.publish_error for month in drafts if month.publish_error]
        if errors:
            return NextStep(1, "acts", "Проект в ГИС • подготовьте акты", "Подготовить акты",
                            errors[0], frozenset({0, 2}))
        return NextStep(3, "publish", "Проект готов к размещению", "Разместить",
                        "Проверьте работы и привязанные к ним акты перед размещением.", frozenset({0, 1, 2}))
    if all(month.status == "APPROVED" for month in filled):
        return NextStep(3, "next", "Оценка размещена в ГИС", "Следующий месяц",
                        "Все выбранные оценки размещены. При необходимости загрузите их из ГИС для сверки.", frozenset({0, 1, 2, 3}))
    return NextStep(2, "save", "Проверьте состояние оценки", "Сохранить проект",
                    "Проверьте локальные данные и последний ответ ГИС.", frozenset({0}))


def fixation_step(months: list[MonthState]) -> NextStep:
    filled = [month for month in months if month.has_data]
    if not filled or len(filled) < len(months):
        return NextStep(1, "fill", "Факт ещё не заполнен", "Заполнить по плану",
                        "Можно внести фактические показатели вручную или перенести значения из плана.", frozenset({0}))
    pending = [month for month in filled if month.status not in {"SAVED", "APPROVED"} or month.last_error]
    if pending:
        return NextStep(2, "publish", "Фактические показатели готовы к проверке", "Разместить",
                        ("Проверьте суммы и фотографии. При размещении программа обновит данные открытого месяца в ГИС."
                         if len(months) == 1 else
                         f"Проверьте суммы и фотографии. При размещении обновятся все заполненные месяцы периода ({len(filled)}), включая ранее размещённые."), frozenset({0, 1}))
    return NextStep(3, "next", "Фиксация размещена в ГИС", "К оценке качества",
                    "В разделе «Оценка качества» можно сформировать оценку по фактическим показателям.", frozenset({0, 1, 2, 3}))
