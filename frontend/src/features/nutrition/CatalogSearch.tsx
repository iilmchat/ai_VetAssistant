/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Library,
  Search,
} from 'lucide-react'
import type { Food, FoodSpecies, LifeStage } from './types'
import { searchCatalog } from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import { FOOD_LIFE_STAGES, FOOD_SPECIES } from './FoodLabelForm'
import {
  CATALOG_SOURCE_URL,
  CatalogProductCard,
  ODBL_LICENSE_URL,
} from './CatalogProductCard'
import { WarningBanner } from './WarningBanner'

/** Сколько продуктов каталога на страницу. */
export const CATALOG_PAGE_SIZE = 20

export interface CatalogResultsProps {
  items: Food[]
  total: number
  loading: boolean
  error: string | null
  page: number
  pageCount: number
  onPrev?: () => void
  onNext?: () => void
  onRetry?: () => void
  onUseInPlan?: (food: Food) => void
  onScanLabel?: (food: Food) => void
}

/**
 * Выдача каталога и её состояния: загрузка, ошибка, пустой список.
 *
 * Вынесено из `CatalogSearch`, чтобы тесты могли проверять состояния без
 * DOM-событий, а сама форма поиска оставалась компактной.
 */
export function CatalogResults({
  items,
  total,
  loading,
  error,
  page,
  pageCount,
  onPrev,
  onNext,
  onRetry,
  onUseInPlan,
  onScanLabel,
}: CatalogResultsProps) {
  const { t } = useTranslation()

  if (error !== null) {
    return (
      <WarningBanner
        variant="warning"
        title={t('nutrition.catalog.loadError')}
        text={error}
        {...(onRetry !== undefined
          ? { action: { label: t('nutrition.retry'), onClick: onRetry } }
          : {})}
      />
    )
  }

  if (loading) {
    return (
      <div className="space-y-2" aria-hidden="true">
        {[0, 1, 2].map((index) => (
          <div
            key={index}
            className="animate-pulse rounded-2xl border border-line bg-panel/60 px-3.5 py-3"
          >
            <div className="h-3 w-40 rounded bg-tint-3" />
            <div className="mt-2 h-2.5 w-24 rounded bg-tint-2" />
          </div>
        ))}
      </div>
    )
  }

  if (items.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-line px-4 py-8 text-center">
        <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
          <Library className="h-5 w-5" />
        </div>
        <h3 className="mt-2.5 text-[13.5px] font-semibold text-ink-strong">
          {t('nutrition.catalog.emptyTitle')}
        </h3>
        <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
          {t('nutrition.catalog.emptyBody')}
        </p>
      </div>
    )
  }

  return (
    <div className="space-y-2">
      <ul className="space-y-1.5">
        {items.map((food) => (
          <li key={food.id}>
            <CatalogProductCard
              food={food}
              onUseInPlan={onUseInPlan}
              onScanLabel={onScanLabel}
            />
          </li>
        ))}
      </ul>

      {total > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[10.5px] text-ink-muted">
            {t('nutrition.catalog.totalCount', { count: total })}
            {' · '}
            {t('nutrition.catalog.pageOf', { page, pages: pageCount })}
          </span>
          <div className="flex gap-1.5">
            <button
              type="button"
              onClick={onPrev}
              disabled={onPrev === undefined || page <= 1}
              className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-45"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              {t('nutrition.catalog.prev')}
            </button>
            <button
              type="button"
              onClick={onNext}
              disabled={onNext === undefined || page >= pageCount}
              className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-45"
            >
              {t('nutrition.catalog.next')}
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      <p className="flex flex-wrap items-center gap-1 text-[10px] leading-4 text-ink-muted">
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
          href={CATALOG_SOURCE_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-11 items-center text-accent underline decoration-dotted underline-offset-2 hover:text-accent-strong"
        >
          {t('nutrition.catalog.attributionSource')}
        </a>
      </p>
    </div>
  )
}

export interface CatalogSearchProps {
  online: boolean
  onUseInPlan?: (food: Food) => void
  onScanLabel?: (food?: Food) => void
}

/**
 * Поиск по открытому каталогу (NUTRITION_UX_SPEC §5.1).
 *
 * Серверный поиск по бренду/названию/штрихкоду с фильтрами вида и стадии,
 * пагинацией и явными состояниями. Карточка продукта показывает провенанс и
 * атрибуцию ODbL.
 */
export function CatalogSearch({
  online,
  onUseInPlan,
  onScanLabel,
}: CatalogSearchProps) {
  const { t } = useTranslation()
  const [query, setQuery] = useState('')
  const [species, setSpecies] = useState<FoodSpecies | ''>('')
  const [lifeStage, setLifeStage] = useState<LifeStage | ''>('')
  const [offset, setOffset] = useState(0)
  const [items, setItems] = useState<Food[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setError(null)

    const timer = setTimeout(() => {
      searchCatalog({
        query: query.trim() || undefined,
        species: species || undefined,
        life_stage: lifeStage || undefined,
        limit: CATALOG_PAGE_SIZE,
        offset,
        signal: controller.signal,
      })
        .then((page) => {
          setItems(page.items)
          setTotal(page.total)
        })
        .catch((cause: unknown) => {
          if (!isAbortError(cause)) {
            setError(errorMessage(cause))
          }
        })
        .finally(() => setLoading(false))
    }, 250)

    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query, species, lifeStage, offset, reloadKey])

  const page = Math.floor(offset / CATALOG_PAGE_SIZE) + 1
  const pageCount = Math.max(1, Math.ceil(total / CATALOG_PAGE_SIZE))

  function resetOffset() {
    setOffset(0)
  }

  return (
    <div className="space-y-3.5" aria-busy={loading}>
      <header className="flex flex-wrap items-end justify-between gap-2">
        <div className="min-w-0">
          <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
            <Library className="h-4 w-4 text-accent-icon" />
            {t('nutrition.catalog.title')}
          </h2>
          <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
            {t('nutrition.catalog.subtitle')}
          </p>
        </div>
      </header>

      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}

      <div className="grid gap-2 sm:grid-cols-[1fr_auto_auto]">
        <label htmlFor="catalog-search-input" className="block">
          <span className="sr-only">{t('nutrition.catalog.searchLabel')}</span>
          <span className="relative block">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" />
            <input
              id="catalog-search-input"
              type="search"
              value={query}
              placeholder={t('nutrition.catalog.searchPlaceholder')}
              aria-label={t('nutrition.catalog.searchLabel')}
              onChange={(event) => {
                setQuery(event.target.value)
                resetOffset()
              }}
              className="min-h-11 w-full rounded-xl border border-line bg-tint pl-9 pr-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40"
            />
          </span>
        </label>
        <label htmlFor="catalog-search-species">
          <span className="sr-only">{t('nutrition.food.fields.species')}</span>
          <select
            id="catalog-search-species"
            value={species}
            aria-label={t('nutrition.food.fields.species')}
            onChange={(event) => {
              setSpecies(event.target.value as FoodSpecies | '')
              resetOffset()
            }}
            className="min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40 sm:w-auto"
          >
            <option value="">{t('nutrition.catalog.filterAllSpecies')}</option>
            {FOOD_SPECIES.map((value) => (
              <option key={value} value={value}>
                {t(`nutrition.food.species.${value}`)}
              </option>
            ))}
          </select>
        </label>
        <label htmlFor="catalog-search-life-stage">
          <span className="sr-only">{t('nutrition.food.fields.lifeStage')}</span>
          <select
            id="catalog-search-life-stage"
            value={lifeStage}
            aria-label={t('nutrition.food.fields.lifeStage')}
            onChange={(event) => {
              setLifeStage(event.target.value as LifeStage | '')
              resetOffset()
            }}
            className="min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40 sm:w-auto"
          >
            <option value="">{t('nutrition.catalog.filterAllStages')}</option>
            {FOOD_LIFE_STAGES.map((value) => (
              <option key={value} value={value}>
                {t(`nutrition.food.lifeStages.${value}`)}
              </option>
            ))}
          </select>
        </label>
      </div>

      <CatalogResults
        items={items}
        total={total}
        loading={loading}
        error={error}
        page={page}
        pageCount={pageCount}
        onPrev={
          offset > 0
            ? () => setOffset((previous) => Math.max(0, previous - CATALOG_PAGE_SIZE))
            : undefined
        }
        onNext={
          offset + CATALOG_PAGE_SIZE < total
            ? () => setOffset((previous) => previous + CATALOG_PAGE_SIZE)
            : undefined
        }
        onRetry={() => setReloadKey((previous) => previous + 1)}
        onUseInPlan={onUseInPlan}
        onScanLabel={
          onScanLabel ? (food) => onScanLabel(food) : undefined
        }
      />
    </div>
  )
}
