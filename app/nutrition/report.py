"""Markdown-отчёт для ветеринарного врача (T-211).

Отчёт собирается только из данных пользователя и его питомца: профиль,
активный план (или активный домашний рацион), динамика веса/BCS и дневник
кормления. Никаких полных диалогов, контактов и чужих данных. Отчёт носит
справочный характер: он не является ветеринарным назначением и не содержит
дозировок.

Модуль не меняет БД: все запросы идут через ``repository`` со скоупом по
``user_id``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Patient, get_patient
from app.nutrition.models import (
    FeedingLog,
    FeedingPlan,
    NutritionProfile,
    NutritionReview,
    Recipe,
    WeightLog,
)
from app.nutrition.repository import (
    get_active_plan_for_patient,
    get_active_recipe_for_patient,
    get_food,
    get_plan_items,
    get_plan_reviews,
    get_profile,
    list_feeding_logs,
    list_weight_logs,
)

#: Период отчёта по умолчанию, если клиент не передал границы.
DEFAULT_REPORT_DAYS = 30

#: Максимум записей дневника/веса, попадающих в отчёт (защита от гигантских
#: выгрузок; для MVP этого достаточно).
_MAX_REPORT_LOGS = 10_000
_MAX_REPORT_WEIGHTS = 1_000

#: Обязательный дисклеймер (Design v2 §13).
DISCLAIMER = (
    "Не является ветеринарным назначением. При заболевании, беременности, "
    "лактации и росте согласуйте рацион с ветеринарным врачом."
)

_SPECIES_LABELS: dict[str, str] = {"dog": "Собака", "cat": "Кошка"}
_ACTIVITY_LABELS: dict[str, str] = {
    "low": "низкая",
    "moderate": "умеренная",
    "high": "высокая",
    "working": "рабочая/спортивная",
}
_DIET_LABELS: dict[str, str] = {
    "commercial": "промышленный корм",
    "mixed": "смешанный",
    "home_cooked": "домашняя еда",
    "raw": "сырой рацион",
    "unknown": "не указан",
}
_CONDITION_LABELS: dict[str, str] = {
    "obesity": "ожирение",
    "ckd": "хроническая болезнь почек",
    "diabetes": "сахарный диабет",
    "pancreatitis": "панкреатит",
    "food_allergy": "пищевая аллергия",
    "gi": "заболевания ЖКТ",
    "urolithiasis": "мочекаменная болезнь",
    "heart": "сердечная недостаточность",
    "liver": "болезнь печени",
    "hypothyroidism": "гипотиреоз",
    "epilepsy": "эпилепсия",
    "pregnancy": "беременность",
    "lactation": "лактация",
    "growth": "рост",
    "senior": "пожилой возраст",
    "neutered": "кастрация/стерилизация",
    "weight_loss": "снижение веса",
    "weight_gain": "набор веса",
    "maintenance": "поддержание",
}
_FLAG_LABELS: dict[str, str] = {
    "high_risk_condition": "состояние высокого риска",
    "vet_review_required": "требуется согласование с врачом",
    "cat_weight_loss_risk": "риск быстрого снижения веса у кошки",
    "rapid_weight_change": "заметное изменение веса",
    "not_complete_food": "корм неполнорационный",
    "completeness_unknown": "полнорационность не подтверждена",
    "missing_calories": "нет калорийности корма",
    "life_stage_mismatch": "корм не соответствует возрасту",
    "high_bcs": "BCS 8–9 (ожирение)",
    "raw_diet_risk": "риски сырого рациона",
    "nutrient_data_incomplete": "неполные нутриентные данные",
}
_REVIEW_LABELS: dict[str, str] = {
    "pending": "ожидает ревью",
    "approved": "одобрено",
    "changes_requested": "возвращено на правки",
    "rejected": "отклонено",
}


def _fmt(value: float | Decimal | None, digits: int = 1) -> str:
    """Отформатировать число (в том числе ``Decimal``) или прочерк."""
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def _fmt_date(value: date | datetime | None) -> str:
    """Дата в формате ``ДД.ММ.ГГГГ`` или прочерк."""
    if value is None:
        return "—"
    return value.strftime("%d.%m.%Y")


def _cell(value: str | None) -> str:
    """Безопасное значение для ячейки Markdown-таблицы."""
    if value is None:
        return "—"
    cleaned = " ".join(value.split())
    return cleaned.replace("|", "\\|") or "—"


def _format_age(birth_date: date | None) -> str:
    """Возраст в годах и месяцах без даты рождения в отчёте."""
    if birth_date is None:
        return "не указан"
    today = date.today()
    months = (today.year - birth_date.year) * 12 + today.month - birth_date.month
    if today.day < birth_date.day:
        months -= 1
    if months < 0:
        return "не указан"
    years, rest = divmod(months, 12)
    if years == 0:
        return f"{rest} мес."
    if rest == 0:
        return f"{years} г."
    return f"{years} г. {rest} мес."


def _bcs_label(bcs: int | None) -> str:
    """Короткая трактовка BCS по девятибалльной шкале."""
    if bcs is None:
        return "—"
    if bcs <= 3:
        return f"{bcs}/9 — недостаточная масса"
    if bcs <= 5:
        return f"{bcs}/9 — идеальная"
    if bcs <= 7:
        return f"{bcs}/9 — избыточная масса"
    return f"{bcs}/9 — ожирение"


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Собрать Markdown-таблицу."""
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def _condition_text(conditions: Sequence[str]) -> str:
    """Перевести коды состояний в подписи (неизвестные оставить кодом)."""
    if not conditions:
        return "—"
    return ", ".join(_CONDITION_LABELS.get(code, code) for code in conditions)


def _weight_goal(patient: Patient, profile: NutritionProfile | None) -> str:
    """Цель по весу из профиля питания."""
    if profile is None or profile.target_weight_kg is None:
        return "не задана"
    target = float(profile.target_weight_kg)
    current = float(patient.weight) if patient.weight is not None else None
    if current is None or current <= 0:
        return f"целевой вес {target:.1f} кг"
    if target < current * 0.98:
        return f"снижение до {target:.1f} кг"
    if target > current * 1.02:
        return f"набор до {target:.1f} кг"
    return f"поддержание ({target:.1f} кг)"


def _patient_section(patient: Patient) -> str:
    """Раздел с профилем питомца (минимум ПДн, без контактов владельца)."""
    weight = (
        f"{_fmt(patient.weight, 2)} кг" if patient.weight is not None else "—"
    )
    rows = [
        ("Имя", _cell(patient.name)),
        ("Вид", _SPECIES_LABELS.get(patient.species, patient.species)),
        ("Порода", _cell(patient.breed)),
        ("Возраст", _format_age(patient.birth_date)),
        ("Вес в карточке", weight),
        ("Аллергии", _cell(patient.known_allergies)),
        ("Хронические состояния", _cell(patient.chronic_conditions)),
    ]
    return "## Профиль питомца\n\n" + _table(("Показатель", "Значение"), rows)


def _nutrition_section(
    patient: Patient,
    profile: NutritionProfile | None,
) -> str:
    """Раздел профиля питания: BCS, цель, состояния."""
    if profile is None:
        return "## Профиль питания\n\nПрофиль питания не заполнен."

    conditions = [str(code) for code in (profile.medical_conditions or [])]
    rows = [
        ("BCS", _bcs_label(profile.bcs)),
        ("Активность", _ACTIVITY_LABELS.get(profile.activity_level, profile.activity_level)),
        ("Стерилизация", "да" if profile.neutered else "нет"),
        ("Тип рациона", _DIET_LABELS.get(profile.diet_type, profile.diet_type)),
        ("Цель по весу", _weight_goal(patient, profile)),
        ("Аллергии (профиль)", _cell(profile.food_allergies)),
        ("Состояния", _condition_text(conditions)),
    ]
    return "## Профиль питания\n\n" + _table(("Показатель", "Значение"), rows)


def _review_status(reviews: Sequence[NutritionReview]) -> str:
    """Статус последнего клинического ревью плана."""
    if not reviews:
        return "не отправлялся"
    return _REVIEW_LABELS.get(reviews[0].status, reviews[0].status)


def _plan_section(
    plan: FeedingPlan,
    *,
    review_status: str,
    items: Sequence[tuple[str, float, float, int, str]],
) -> str:
    """Раздел активного плана кормления."""
    target_weight = (
        f"{_fmt(plan.target_weight_kg, 1)} кг"
        if plan.target_weight_kg is not None
        else "—"
    )
    rows = [
        ("Версия", str(plan.version)),
        ("RER", f"{_fmt(plan.rer_kcal)} ккал/день"),
        ("MER", f"{_fmt(plan.mer_kcal)} ккал/день"),
        (
            "Диапазон",
            f"{_fmt(plan.kcal_target_min)}–{_fmt(plan.kcal_target_max)} ккал/день",
        ),
        (
            "Вода",
            f"{_fmt(plan.water_ml_min, 0)}–{_fmt(plan.water_ml_max, 0)} мл/день",
        ),
        ("BCS на момент плана", _bcs_label(plan.bcs)),
        ("Целевой вес", target_weight),
        ("Ветфлаг", "да" if plan.vet_review_required else "нет"),
        ("Клиническое ревью", review_status),
    ]
    parts = [
        "## Активный план кормления",
        "",
        _table(("Показатель", "Значение"), rows),
    ]

    if items:
        item_rows = [
            (name, _fmt(grams), _fmt(kcal), str(meals), schedule or "—")
            for name, grams, kcal, meals, schedule in items
        ]
        parts.extend(
            [
                "",
                "### Корма в плане",
                "",
                _table(
                    ("Корм", "г/день", "ккал/день", "Приёмов", "График"),
                    item_rows,
                ),
            ]
        )
    else:
        parts.extend(["", "Позиции плана не найдены."])

    return "\n".join(parts)


def _recipe_section(recipe: Recipe) -> str:
    """Раздел активного домашнего рациона."""
    rows = [
        ("Название", _cell(recipe.name)),
        ("Статус", _REVIEW_LABELS.get(recipe.status, recipe.status)),
        ("Ккал/день", _fmt(recipe.kcal_per_day)),
        ("Граммов/день", _fmt(recipe.grams_per_day)),
        ("Приёмов", str(recipe.meals_per_day)),
        ("Комментарий ревью", _cell(recipe.review_comment)),
    ]
    return "## Активный домашний рацион\n\n" + _table(
        ("Показатель", "Значение"),
        rows,
    )


def _weights_section(
    weights: Sequence[WeightLog],
) -> tuple[str, float | None, int | None]:
    """Раздел динамики веса/BCS.

    Returns:
        Готовый раздел, изменение веса в кг (или ``None``) и последний BCS.
    """
    latest_bcs: int | None = None
    for weight in weights:
        if weight.bcs is not None:
            latest_bcs = weight.bcs
            break

    if not weights:
        return (
            "## Динамика веса и BCS\n\nИзмерений веса за период нет.",
            None,
            latest_bcs,
        )

    ordered = list(reversed(weights))
    rows = [
        (
            _fmt_date(weight.measured_at),
            _fmt(weight.weight_kg, 2),
            str(weight.bcs) if weight.bcs is not None else "—",
        )
        for weight in ordered
    ]
    parts = [
        "## Динамика веса и BCS",
        "",
        _table(("Дата", "Вес, кг", "BCS"), rows),
    ]

    first_value = float(ordered[0].weight_kg)
    last_value = float(ordered[-1].weight_kg)
    change = last_value - first_value
    percent = (change / first_value * 100.0) if first_value > 0 else 0.0
    parts.extend(
        [
            "",
            f"**Изменение за период:** {change:+.2f} кг ({percent:+.1f} %).",
        ]
    )

    return "\n".join(parts), change, latest_bcs


def _diary_section(logs: Sequence[FeedingLog]) -> str:
    """Раздел дневника: сумма ккал и число записей по дням."""
    if not logs:
        return "## Дневник кормления\n\nЗаписей в дневнике за период нет."

    daily: dict[date, list[float]] = {}
    for log in logs:
        day = log.eaten_at.date()
        daily.setdefault(day, []).append(float(log.kcal))

    rows = [
        (day.strftime("%d.%m.%Y"), str(len(values)), f"{sum(values):.1f}")
        for day, values in sorted(daily.items())
    ]
    total_kcal = sum(sum(values) for values in daily.values())
    days = len(daily)
    average = total_kcal / days if days else 0.0

    return "\n".join(
        [
            "## Дневник кормления",
            "",
            _table(("День", "Записей", "Сумма, ккал"), rows),
            "",
            f"**Итого:** {len(logs)} записей, {total_kcal:.1f} ккал за {days} дн.",
            f"**В среднем:** {average:.1f} ккал/день по дням с записями.",
        ]
    )


def _safety_section(
    patient: Patient,
    profile: NutritionProfile | None,
    plan: FeedingPlan | None,
    latest_bcs: int | None,
) -> str:
    """Раздел safety-флагов и вопросов врачу без дозировок."""
    flags: list[str] = list(plan.safety_flags) if plan is not None else []
    if (
        plan is not None
        and plan.vet_review_required
        and "vet_review_required" not in flags
    ):
        flags.append("vet_review_required")
    if latest_bcs is not None and latest_bcs >= 8 and "high_bcs" not in flags:
        flags.append("high_bcs")

    conditions = (
        [str(code) for code in (profile.medical_conditions or [])]
        if profile is not None
        else []
    )

    lines = ["## Safety-флаги и вопросы врачу", ""]
    vet_flag = "да" if plan is not None and plan.vet_review_required else "нет"
    lines.append(f"**Ветфлаг:** {vet_flag}.")

    if flags:
        lines.append("")
        lines.append("**Флаги:**")
        lines.extend(
            f"- `{code}` — {_FLAG_LABELS.get(code, 'требует обсуждения')}"
            for code in flags
        )
    else:
        lines.append("")
        lines.append("Существенных safety-флагов не выявлено.")

    questions: list[str] = []
    if plan is not None and plan.vet_review_required:
        questions.append(
            "Подходит ли текущий план кормления с учётом состояния питомца?"
        )
    if conditions:
        questions.append("Как перечисленные состояния влияют на рацион и контроль веса?")
    if patient.known_allergies or (profile is not None and profile.food_allergies):
        questions.append("Нужна ли элиминационная диета и как её контролировать?")
    if latest_bcs is not None and latest_bcs >= 8:
        questions.append("Какой безопасный темп снижения веса и целевой вес выбрать?")
    if "not_complete_food" in flags:
        questions.append("Допустимо ли использовать неполнорационный корм как основной?")

    lines.extend(["", "### Вопросы ветеринарному врачу", ""])
    if questions:
        lines.extend(f"{index}. {question}" for index, question in enumerate(questions, 1))
    else:
        lines.append("Отдельных вопросов врачу не сформировано.")

    return "\n".join(lines)


def _header(patient: Patient, period_from: datetime, period_to: datetime) -> str:
    """Заголовок отчёта с периодом и дисклеймером."""
    generated = datetime.now(UTC).strftime("%d.%m.%Y %H:%M")
    return "\n".join(
        [
            f"# Отчёт о питании: {_cell(patient.name)}",
            "",
            (
                f"_Период: {_fmt_date(period_from)} — {_fmt_date(period_to)}. "
                f"Сформирован: {generated} UTC._"
            ),
            "",
            f"> {DISCLAIMER}",
        ]
    )


async def build_vet_report(
    session: AsyncSession,
    user_id: int,
    patient_id: int,
    *,
    from_: datetime | None = None,
    to: datetime | None = None,
) -> str:
    """Собрать Markdown-отчёт для ветврача по питомцу пользователя.

    Args:
        session: активная async-сессия.
        user_id: владелец данных; чужие питомцы не видны.
        patient_id: карточка питомца.
        from_: начало периода (по умолчанию — 30 дней назад).
        to: конец периода (по умолчанию — сейчас).

    Raises:
        LookupError: карточка не найдена или принадлежит другому пользователю.
        ValueError: начало периода позже конца.
    """
    period_to = to if to is not None else datetime.now(UTC)
    period_from = from_ if from_ is not None else period_to - timedelta(
        days=DEFAULT_REPORT_DAYS
    )
    if period_from > period_to:
        raise ValueError("from_after_to")

    patient = await get_patient(session, user_id=user_id, patient_id=patient_id)
    if patient is None:
        raise LookupError("питомец не найден")

    profile = await get_profile(session, user_id, patient_id)
    plan = await get_active_plan_for_patient(session, user_id, patient_id)
    recipe = await get_active_recipe_for_patient(session, user_id, patient_id)

    weights, _ = await list_weight_logs(
        session,
        user_id,
        patient_id,
        from_=period_from,
        to=period_to,
        limit=_MAX_REPORT_WEIGHTS,
    )
    logs, _ = await list_feeding_logs(
        session,
        user_id,
        patient_id,
        from_=period_from,
        to=period_to,
        limit=_MAX_REPORT_LOGS,
    )

    sections: list[str] = [
        _header(patient, period_from, period_to),
        _patient_section(patient),
        _nutrition_section(patient, profile),
    ]

    review_status = "не отправлялся"
    if plan is not None:
        plan_items = await get_plan_items(session, plan.id)
        review_status = _review_status(
            await get_plan_reviews(session, user_id, plan.id)
        )
        plan_rows: list[tuple[str, float, float, int, str]] = []
        for item in plan_items:
            food = await get_food(session, user_id, item.food_id)
            food_name = (
                f"{food.brand} — {food.product_name}"
                if food is not None
                else f"корм #{item.food_id}"
            )
            plan_rows.append(
                (
                    _cell(food_name),
                    float(item.grams_per_day),
                    float(item.kcal_per_day),
                    item.meals_per_day,
                    ", ".join(item.schedule) if item.schedule else "—",
                )
            )
        sections.append(
            _plan_section(plan, review_status=review_status, items=plan_rows)
        )
    else:
        sections.append(
            "## Активный план кормления\n\nАктивный план кормления не найден."
        )

    if recipe is not None:
        sections.append(_recipe_section(recipe))

    weights_section, _weight_change, latest_bcs = _weights_section(weights)
    sections.append(weights_section)
    if latest_bcs is None and profile is not None:
        latest_bcs = profile.bcs

    sections.append(_diary_section(logs))
    sections.append(_safety_section(patient, profile, plan, latest_bcs))
    sections.append(
        "---\n_Отчёт сформирован автоматически и не заменяет приём у "
        "ветеринарного врача._"
    )

    return "\n\n".join(sections)
