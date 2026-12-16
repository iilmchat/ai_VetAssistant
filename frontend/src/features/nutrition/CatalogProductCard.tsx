/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import { BookOpen, ScanLine, Utensils } from 'lucide-react'
import type { Food } from './types'
import { formatNutritionNumber } from './PlanCard'

/** Публичная страница каталога Open Pet Food Facts. */
export const CATALOG_SOURCE_URL = 'https://world.openpetfoodfacts.org'

/** Страница лицензии ODbL 1.0. */
export const ODBL_LICENSE_URL = 'https://opendatacommons.org/licenses/odbl/1-0/'

/** Корм пришёл из открытого каталога (ODbL, требуется атрибуция). */
export function isOpenCatalogFood(food: Food): boolean {
  return food.source === 'open_pet_food_facts' || food.license === 'ODbL-1.0'
}

/** Ключ перевода бейджа источника каталога. */
export function catalogSourceBadgeKey(food: Food): string {
  return isOpenCatalogFood(food)
    ? 'nutrition.catalog.badge.open'
    : `nutrition.food.sources.${food.source}`
}

/**
 * Передать каталожный корм в мастер плана.
 *
 * Вынесено отдельной функцией, чтобы кнопка карточки и тесты использовали один
 * и тот же контракт: callback получает весь `Food`, а не только id.
 */
export function catalogUseInPlan(
  food: Food,
  onUseInPlan?: (food: Food) => void,
): boolean {
  if (onUseInPlan === undefined) {
    return false
  }
  onUseInPlan(food)
  return true
}

const GA_CARD_FIELDS = [
  'protein',
  'fat',
  'fiber',
  'ash',
  'moisture',
  'calcium',
  'phosphorus',
] as const

export interface CatalogProductCardProps {
  food: Food
  onUseInPlan?: (food: Food) => void
  onScanLabel?: (food: Food) => void
}

/**
 * Карточка продукта открытого каталога (NUTRITION_UX_SPEC §5.1).
 *
 * Показывает бренд, название, вид/стадию/форму, гарантированный анализ и
 * калорийность. Для данных Open Pet Food Facts обязательна атрибуция ODbL со
 * ссылкой на источник и лицензию. Кнопки ведут в мастер плана или в сканер
 * этикетки.
 */
export function CatalogProductCard({
  food,
  onUseInPlan,
  onScanLabel,
}: CatalogProductCardProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const openCatalog = isOpenCatalogFood(food)

  return (
    <article
      aria-label={[food.brand, food.product_name].filter(Boolean).join(' · ')}
      className="rounded-2xl border border-line bg-panel/70 px-3.5 py-3"
    >
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="break-words text-[12.5px] font-semibold text-ink">
            {food.brand} · {food.product_name}
          </p>

          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <span className="rounded-full border border-sky-500/25 bg-sky-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-sky-text">
              {t(catalogSourceBadgeKey(food))}
            </span>
            <span
              className={`rounded-full border px-1.5 py-0.5 text-[9px] font-semibold ${
                food.is_complete === true
                  ? 'border-emerald-500/25 bg-emerald-500/10 text-accent'
                  : food.is_complete === false
                    ? 'border-amber-500/25 bg-amber-500/10 text-warn'
                    : 'border-line bg-tint text-ink-muted'
              }`}
            >
              {food.is_complete === true
                ? t('nutrition.food.complete')
                : food.is_complete === false
                  ? t('nutrition.food.incomplete')
                  : t('nutrition.food.unknown')}
            </span>
            <span className="text-[10.5px] text-ink-muted">
              {t(`nutrition.food.species.${food.species}`)}
              {' · '}
              {t(`nutrition.food.lifeStages.${food.life_stage}`)}
              {' · '}
              {t(`nutrition.food.forms.${food.form}`)}
            </span>
            {food.kcal_me_per_kg !== null ? (
              <span className="text-[10.5px] text-ink-muted">
                {formatNutritionNumber(food.kcal_me_per_kg, language, 0)}{' '}
                {t('nutrition.food.unitKcalKg')}
              </span>
            ) : (
              <span className="text-[10.5px] text-ink-faint">
                {t('nutrition.food.kcalMissing')}
              </span>
            )}
          </div>

          <dl className="mt-1.5 grid grid-cols-3 gap-1 sm:grid-cols-4">
            {GA_CARD_FIELDS.map((field) => {
              const value = food.guaranteed_analysis[field]
              if (value === null || value === undefined) {
                return null
              }
              return (
                <div
                  key={field}
                  className="rounded-lg border border-line-soft bg-tint px-1.5 py-1"
                >
                  <dt className="text-[8.5px] uppercase tracking-wide text-ink-faint">
                    {t(`nutrition.food.ga.${field}`)}
                  </dt>
                  <dd className="text-[10.5px] font-semibold text-ink-soft">
                    {formatNutritionNumber(value, language, 1)} %
                  </dd>
                </div>
              )
            })}
          </dl>

          {food.ingredients && (
            <p className="mt-1.5 line-clamp-2 text-[10.5px] leading-4 text-ink-muted">
              {food.ingredients}
            </p>
          )}

          {food.source_id && (
            <p className="mt-1 text-[10px] text-ink-faint">
              {t('nutrition.catalog.barcode.label')}: {food.source_id}
            </p>
          )}

          {openCatalog && (
            <p className="mt-1.5 flex flex-wrap items-center gap-1 text-[10px] leading-4 text-ink-muted">
              <BookOpen className="h-3 w-3 shrink-0 text-ink-faint" />
              {t('nutrition.catalog.attribution')}{' '}
              <a
                href={ODBL_LICENSE_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-11 items-center text-accent underline decoration-dotted underline-offset-2 hover:text-accent-strong"
              >
                {t('nutrition.catalog.attributionLicense')}
              </a>
              {' · '}
              <a
                href={food.source_url ?? CATALOG_SOURCE_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-11 items-center text-accent underline decoration-dotted underline-offset-2 hover:text-accent-strong"
              >
                {t('nutrition.catalog.attributionSource')}
              </a>
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {onUseInPlan && (
            <button
              type="button"
              onClick={() => catalogUseInPlan(food, onUseInPlan)}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-2.5 text-[11px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
            >
              <Utensils className="h-3.5 w-3.5" />
              {t('nutrition.catalog.useInPlan')}
            </button>
          )}
          {onScanLabel && (
            <button
              type="button"
              onClick={() => onScanLabel(food)}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <ScanLine className="h-3.5 w-3.5" />
              {t('nutrition.catalog.scanLabel')}
            </button>
          )}
        </div>
      </div>
    </article>
  )
}
