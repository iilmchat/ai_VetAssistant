"""HTTP API открытого каталога кормов (T-221).

Read-only поиск по курируемым продуктам Open Pet Food Facts и записям
``source='catalog'``. Каталог общий для всех авторизованных пользователей, но
пользовательские корма (``user_id IS NOT NULL``) в выдачу не попадают: они
изолированы по владельцу, как в ``/v1/nutrition/foods``.

Модуль намеренно не трогает ``repository.py`` и ``api.py``: это отдельный
роутер каталога, чтобы параллельные задачи домена питания не конфликтовали.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.sql.elements import ColumnElement

from app.auth import get_current_user
from app.database import Database, User, get_database
from app.nutrition.models import Food
from app.nutrition.schemas import FoodLifeStage, FoodList, FoodRead, FoodSpecies

router = APIRouter(prefix="/v1/nutrition/catalog", tags=["nutrition"])

#: Источники, которые считаются открытым каталогом (Design v2 §4.7).
CATALOG_SOURCES: tuple[str, ...] = ("open_pet_food_facts", "catalog")

_BARCODE_NOT_FOUND = "Продукт каталога не найден"


def _catalog_filters(
    *,
    query: str | None,
    species: str | None,
    life_stage: str | None,
) -> list[ColumnElement[bool]]:
    """Собрать фильтры выдачи каталога.

    Поиск регистронезависимый по бренду, названию и ``source_id`` (штрихкоду).
    Вид ``both`` и стадия ``all`` совместимы с любым значением фильтра — так же,
    как в библиотеке кормов пользователя.
    """
    filters: list[ColumnElement[bool]] = [
        Food.user_id.is_(None),
        Food.source.in_(CATALOG_SOURCES),
    ]

    if query is not None:
        term = query.strip()
        if term:
            filters.append(
                or_(
                    Food.brand.icontains(term, autoescape=True),
                    Food.product_name.icontains(term, autoescape=True),
                    Food.source_id.icontains(term, autoescape=True),
                )
            )

    if species is not None:
        filters.append(
            Food.species == "both"
            if species == "both"
            else Food.species.in_((species, "both"))
        )

    if life_stage is not None:
        filters.append(
            Food.life_stage == "all"
            if life_stage == "all"
            else Food.life_stage.in_((life_stage, "all"))
        )

    return filters


@router.get("/search", response_model=FoodList)
async def search_catalog(
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
    query: Annotated[str | None, Query(max_length=200)] = None,
    species: Annotated[FoodSpecies | None, Query()] = None,
    life_stage: Annotated[FoodLifeStage | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FoodList:
    """Найти продукты каталога и вернуть страницу с общим числом.

    JWT обязателен: каталог доступен только авторизованным пользователям.
    Личные корма (``user_id IS NOT NULL``) исключены из выдачи.
    """
    filters = _catalog_filters(
        query=query,
        species=species,
        life_stage=life_stage,
    )

    async with database.session() as session:
        total_result = await session.execute(
            select(func.count()).select_from(Food).where(*filters)
        )
        total = int(total_result.scalar_one())

        result = await session.execute(
            select(Food)
            .where(*filters)
            .order_by(Food.brand, Food.product_name, Food.id)
            .limit(limit)
            .offset(offset)
        )
        foods = list(result.scalars().all())

    return FoodList(
        items=[FoodRead.model_validate(food) for food in foods],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{barcode}", response_model=FoodRead)
async def read_catalog_product(
    barcode: str,
    current_user: Annotated[User, Depends(get_current_user)],
    database: Annotated[Database, Depends(get_database)],
) -> FoodRead:
    """Вернуть продукт каталога по штрихкоду (``source_id``) или ``404``.

    Ищется только точное совпадение среди курируемых источников; корм другого
    пользователя с тем же ``source_id`` не раскрывается и выглядит как ``404``.
    """
    code = barcode.strip()

    async with database.session() as session:
        result = await session.execute(
            select(Food)
            .where(
                Food.source_id == code,
                Food.source.in_(CATALOG_SOURCES),
                Food.user_id.is_(None),
            )
            .limit(1)
        )
        food = result.scalar_one_or_none()

    if food is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_BARCODE_NOT_FOUND,
        )

    return FoodRead.model_validate(food)
