"""Доменные правила клинического ревью планов (T-213).

Модуль не зависит от БД: он отвечает только на вопрос, можно ли активировать
план по набору записей :class:`~app.nutrition.models.NutritionReview`.
Проверка владельца, роли ревьюера и запись решения живут в
:mod:`app.nutrition.repository`, HTTP-коды — в :mod:`app.nutrition.api`.

Правило активации (Design v2 §13.5): план без ``vet_review_required``
активируется свободно; план с флагом — только если последняя запись ревью
имеет статус ``approved`` и создана не раньше самого плана. Старое
одобрение не переносится на новую версию плана.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from app.nutrition.models import FeedingPlan, NutritionReview, Recipe


class ReviewRequiredError(Exception):
    """План требует клинического ревью, но действующего approve нет."""

    code: str = "review_required"


class ReviewDecisionError(Exception):
    """Решение нельзя применить: ревью уже закрыто или статус неверный."""

    code: str = "invalid_review_state"


def _as_utc(value: datetime) -> datetime:
    """Привести дату к aware-UTC для сравнения.

    SQLite возвращает ``DateTime(timezone=True)`` как naive datetime, а
    PostgreSQL — как aware. Нормализация не даёт сравнивать aware и naive.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def latest_review(
    reviews: Sequence[NutritionReview],
) -> NutritionReview | None:
    """Самая новая запись ревью или ``None`` для пустого списка."""
    if not reviews:
        return None
    return max(
        reviews,
        key=lambda review: (_as_utc(review.created_at), review.id or 0),
    )


def can_activate_plan(
    plan: FeedingPlan,
    reviews: Sequence[NutritionReview],
) -> bool:
    """Можно ли активировать план с учётом клинического ревью.

    ``True`` если план не требует ветревью. Иначе ``True`` только когда
    последняя запись ревью — ``approved`` и она не старше плана.
    """
    if not plan.vet_review_required:
        return True

    latest = latest_review(reviews)
    if latest is None or latest.status != "approved":
        return False
    return _as_utc(latest.created_at) >= _as_utc(plan.created_at)


def can_activate_recipe(
    recipe: Recipe,
    reviews: Sequence[NutritionReview],
) -> bool:
    """Можно ли активировать домашний рацион (Design §4.8, §13.5).

    Домашний рацион активируется только при ``adequacy.activation_allowed``,
    отсутствии ``nutrient_data_incomplete`` и свежем ``approved``-ревью,
    созданном не раньше самого рецепта. Старое одобрение не переносится на
    изменённую версию.
    """
    adequacy = recipe.adequacy or {}
    if not bool(adequacy.get("activation_allowed")):
        return False
    if bool(adequacy.get("nutrient_data_incomplete")):
        return False

    latest = latest_review(reviews)
    if latest is None or latest.status != "approved":
        return False
    return _as_utc(latest.created_at) >= _as_utc(recipe.created_at)
