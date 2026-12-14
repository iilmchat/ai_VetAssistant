# Клинические правила питания: история версий

Файл-источник: [`configs/nutrition/rules.yaml`](rules.yaml).
Порядок: новые версии сверху. Каждая запись требует прогона
`python scripts/validate_nutrition_rules.py` и клинического sign-off по
шаблону `docs/development/reports/CLINICAL_SIGNOFF_<release>.md`.

Статусы: `draft` — правила в разработке; `reviewed` — проверены
ветеринаром-нутрициологом, но без финальной подписи; `signed_off` — подписаны
и разрешены к продакшену.

| Версия | Дата | Автор | Изменения | Статус | Подписал |
|---|---|---|---|---|---|
| 2026.12.1 | 2026-12-09 | VetAssistant clinical team | Первая версия: пороги BCS, темпы снижения массы, growth-возраст, таурин и арахидоновая кислота для кошек, Ca:P, emergency-уровни; зафиксированы версии `toxic_foods.yaml` и `conditions.yaml` | signed_off | Внешний ветеринар-нутрициолог, 2026-12-14 |

## Как добавить версию

1. Обновите `version`, `released_at`, `changelog` и при необходимости пороги
   в `configs/nutrition/rules.yaml`.
2. Добавьте строку в таблицу выше и прогоните
   `python scripts/validate_nutrition_rules.py --previous <старый rules.yaml>`.
3. Получите клинический sign-off и заполните шаблон отчёта.
4. После выпуска выполните `python scripts/apply_nutrition_rules.py --dry-run`,
   затем без `--dry-run`: активные и черновые планы получат
   `rules_version_changed`, но не будут отключены автоматически.
