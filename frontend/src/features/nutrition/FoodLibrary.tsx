/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ChevronLeft,
  ChevronRight,
  FileText,
  Pencil,
  Plus,
  RefreshCw,
  ScanLine,
  Search,
  Trash2,
} from 'lucide-react'
import type { Patient } from '../../types'
import { deleteFood, listFoods } from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import type {
  Food,
  FoodSourceRead,
  FoodSpecies,
  LifeStage,
} from './types'
import { FOOD_LIFE_STAGES, FOOD_SPECIES } from './FoodLabelForm'
import { FoodLabelForm } from './FoodLabelForm'
import { FoodEvaluation } from './FoodEvaluation'
import { FoodScanner } from './FoodScanner'
import { formatNutritionNumber } from './PlanCard'
import { WarningBanner } from './WarningBanner'

/** Сколько кормов на страницу библиотеки. */
export const FOOD_PAGE_SIZE = 20

/** Ключ перевода бейджа источника. */
export function foodSourceKey(source: FoodSourceRead): string {
  return `nutrition.food.sources.${source}`
}

/**
 * Можно ли менять корм.
 *
 * Свои корма (`manual`, `label_photo`) редактируются и удаляются; курируемые,
 * каталог и Open Pet Food Facts — только чтение.
 */
export function isFoodEditable(food: Food): boolean {
  return food.source === 'manual' || food.source === 'label_photo'
}

/** Совпадение корма с поиском и фильтрами (клиентская проверка). */
export function matchesFoodFilters(
  food: Food,
  query = '',
  species: FoodSpecies | '' = '',
  lifeStage: LifeStage | '' = '',
): boolean {
  const needle = query.trim().toLocaleLowerCase()
  if (needle) {
    const haystack =
      `${food.brand} ${food.product_name}`.toLocaleLowerCase()
    if (!haystack.includes(needle)) {
      return false
    }
  }
  if (species && food.species !== species) {
    return false
  }
  if (lifeStage && food.life_stage !== lifeStage) {
    return false
  }
  return true
}

const SOURCE_CLASS: Record<FoodSourceRead, string> = {
  manual: 'border-line bg-tint text-ink-muted',
  label_photo: 'border-emerald-500/25 bg-emerald-500/10 text-accent',
  curated: 'border-sky-500/25 bg-sky-500/10 text-sky-text',
  catalog: 'border-sky-500/25 bg-sky-500/10 text-sky-text',
  open_pet_food_facts: 'border-sky-500/25 bg-sky-500/10 text-sky-text',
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

export interface FoodLibraryProps {
  patient: Patient
  online: boolean
  /** Готовый список (например, в тестах); иначе компонент загружает сам. */
  foods?: Food[]
  total?: number
  loading?: boolean
  error?: string | null
  onRetry?: () => void
  onSaved?: (food: Food) => void
  onDeleted?: (id: number) => void
  onAddToPlan?: (food: Food) => void
}

type LibraryTab = 'mine' | 'scanner'

interface FormTarget {
  mode: 'new' | 'edit'
  food: Food | null
}

/**
 * Библиотека кормов и сканер этикетки (NUTRITION_UX_SPEC §4–5).
 *
 * Подтабы «Мои корма» и «Сканер». Список объединяет свои и курируемые корма,
 * поддерживает поиск, фильтры вида/стадии и пагинацию. Курируемые записи
 * доступны только для чтения.
 */
export function FoodLibrary({
  patient,
  online,
  foods,
  total,
  loading,
  error,
  onRetry,
  onSaved,
  onDeleted,
  onAddToPlan,
}: FoodLibraryProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [tab, setTab] = useState<LibraryTab>('mine')
  const [target, setTarget] = useState<FormTarget | null>(null)
  const [items, setItems] = useState<Food[]>(foods ?? [])
  const [internalLoading, setInternalLoading] = useState(foods === undefined)
  const [internalError, setInternalError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [query, setQuery] = useState('')
  const [species, setSpecies] = useState<FoodSpecies | ''>('')
  const [lifeStage, setLifeStage] = useState<LifeStage | ''>('')
  const [offset, setOffset] = useState(0)
  const [totalCount, setTotalCount] = useState(total ?? foods?.length ?? 0)
  const [evaluatedId, setEvaluatedId] = useState<number | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)

  useEffect(() => {
    if (foods !== undefined) {
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalError(null)
    const timer = setTimeout(() => {
      listFoods({
        query: query.trim() || undefined,
        species: species || undefined,
        life_stage: lifeStage || undefined,
        limit: FOOD_PAGE_SIZE,
        offset,
        signal: controller.signal,
      })
        .then((page) => {
          setItems(page.items)
          setTotalCount(page.total)
        })
        .catch((cause: unknown) => {
          if (!isAbortError(cause)) {
            setInternalError(errorMessage(cause))
          }
        })
        .finally(() => setInternalLoading(false))
    }, 250)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [foods, query, species, lifeStage, offset, reloadKey])

  const filtered = foods === undefined
    ? items
    : foods.filter((food) =>
        matchesFoodFilters(food, query, species, lifeStage),
      )
  const visible = foods === undefined
    ? items
    : filtered.slice(offset, offset + FOOD_PAGE_SIZE)
  const visibleTotal = foods === undefined ? totalCount : filtered.length
  const isLoading = loading ?? (foods === undefined ? internalLoading : false)
  const errorText = error !== undefined ? error : internalError
  const page = Math.floor(offset / FOOD_PAGE_SIZE) + 1
  const pageCount = Math.max(1, Math.ceil(visibleTotal / FOOD_PAGE_SIZE))

  function resetOffset() {
    setOffset(0)
  }

  function handleSaved(saved: Food) {
    setItems((previous) => [
      saved,
      ...previous.filter((food) => food.id !== saved.id),
    ])
    setTotalCount((previous) =>
      items.some((food) => food.id === saved.id)
        ? previous
        : previous + 1,
    )
    setTarget(null)
    onSaved?.(saved)
  }

  async function handleDelete(food: Food) {
    if (!isFoodEditable(food) || deletingId !== null) {
      return
    }
    setDeletingId(food.id)
    setDeleteError(null)
    try {
      await deleteFood(food.id)
      setItems((previous) => previous.filter((item) => item.id !== food.id))
      setTotalCount((previous) => Math.max(0, previous - 1))
      setConfirmDeleteId(null)
      onDeleted?.(food.id)
    } catch (cause) {
      setDeleteError(errorMessage(cause))
    } finally {
      setDeletingId(null)
    }
  }

  if (target !== null) {
    return (
      <FoodLabelForm
        key={target.food?.id ?? 'new'}
        food={target.food}
        online={online}
        onCancel={() => setTarget(null)}
        onSaved={handleSaved}
      />
    )
  }

  return (
    <div className="space-y-3.5" aria-busy={isLoading}>
      <header className="flex flex-wrap items-end justify-between gap-2">
        <div className="min-w-0">
          <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
            <FileText className="h-4 w-4 text-accent-icon" />
            {t('nutrition.food.title')}
          </h2>
          <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
            {t('nutrition.food.subtitle')}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setTarget({ mode: 'new', food: null })}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
        >
          <Plus className="h-4 w-4" />
          {t('nutrition.food.addManual')}
        </button>
      </header>

      <div role="tablist" aria-label={t('nutrition.food.title')} className="flex gap-1.5">
        {(
          [
            ['mine', 'nutrition.food.myFoods'],
            ['scanner', 'nutrition.food.scannerTab'],
          ] as const
        ).map(([value, key]) => {
          const selected = tab === value
          return (
            <button
              key={value}
              id={`food-tab-${value}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`food-panel-${value}`}
              onClick={() => setTab(value)}
              className={`inline-flex min-h-11 items-center gap-1.5 rounded-xl border px-3.5 text-[12px] font-medium transition-colors ${
                selected
                  ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                  : 'border-line bg-tint text-ink-soft hover:bg-hover'
              }`}
            >
              {value === 'scanner' ? (
                <ScanLine className="h-3.5 w-3.5" />
              ) : (
                <FileText className="h-3.5 w-3.5" />
              )}
              {t(key)}
            </button>
          )
        })}
      </div>

      <div
        id={`food-panel-${tab}`}
        role="tabpanel"
        aria-labelledby={`food-tab-${tab}`}
      >
      {tab === 'scanner' ? (
        <FoodScanner
          patient={patient}
          online={online}
          onAddToPlan={onAddToPlan}
          onSaved={handleSaved}
        />
      ) : (
        <>
          {!online && (
            <WarningBanner
              variant="info"
              title={t('nutrition.offline.title')}
              text={t('nutrition.offline.body')}
            />
          )}

          {errorText && (
            <WarningBanner
              variant="warning"
              title={t('nutrition.food.loadError')}
              text={errorText}
              action={{
                label: t('nutrition.retry'),
                onClick:
                  onRetry ??
                  (() => setReloadKey((previous) => previous + 1)),
              }}
            />
          )}
          {deleteError && (
            <WarningBanner
              variant="warning"
              title={t('nutrition.food.deleteError')}
              text={deleteError}
            />
          )}

          <div className="grid gap-2 sm:grid-cols-[1fr_auto_auto]">
            <label htmlFor="food-library-search" className="block">
              <span className="sr-only">{t('nutrition.food.searchLabel')}</span>
              <span className="relative block">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-faint" />
                <input
                  id="food-library-search"
                  type="search"
                  value={query}
                  placeholder={t('nutrition.food.searchPlaceholder')}
                  aria-label={t('nutrition.food.searchLabel')}
                  onChange={(event) => {
                    setQuery(event.target.value)
                    resetOffset()
                  }}
                  className="min-h-11 w-full rounded-xl border border-line bg-tint pl-9 pr-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40"
                />
              </span>
            </label>
            <label htmlFor="food-library-species">
              <span className="sr-only">{t('nutrition.food.fields.species')}</span>
              <select
                id="food-library-species"
                value={species}
                aria-label={t('nutrition.food.fields.species')}
                onChange={(event) => {
                  setSpecies(event.target.value as FoodSpecies | '')
                  resetOffset()
                }}
                className="min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40 sm:w-auto"
              >
                <option value="">{t('nutrition.food.filterAllSpecies')}</option>
                {FOOD_SPECIES.map((value) => (
                  <option key={value} value={value}>
                    {t(`nutrition.food.species.${value}`)}
                  </option>
                ))}
              </select>
            </label>
            <label htmlFor="food-library-life-stage">
              <span className="sr-only">
                {t('nutrition.food.fields.lifeStage')}
              </span>
              <select
                id="food-library-life-stage"
                value={lifeStage}
                aria-label={t('nutrition.food.fields.lifeStage')}
                onChange={(event) => {
                  setLifeStage(event.target.value as LifeStage | '')
                  resetOffset()
                }}
                className="min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40 sm:w-auto"
              >
                <option value="">{t('nutrition.food.filterAllStages')}</option>
                {FOOD_LIFE_STAGES.map((value) => (
                  <option key={value} value={value}>
                    {t(`nutrition.food.lifeStages.${value}`)}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {isLoading ? (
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
          ) : visible.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-line px-4 py-8 text-center">
              <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
                <FileText className="h-5 w-5" />
              </div>
              <h3 className="mt-2.5 text-[13.5px] font-semibold text-ink-strong">
                {t('nutrition.food.emptyTitle')}
              </h3>
              <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
                {t('nutrition.food.empty')}
              </p>
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                <button
                  type="button"
                  onClick={() => setTarget({ mode: 'new', food: null })}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
                >
                  <Plus className="h-4 w-4" />
                  {t('nutrition.food.addManual')}
                </button>
                <button
                  type="button"
                  onClick={() => setTab('scanner')}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                >
                  <ScanLine className="h-4 w-4" />
                  {t('nutrition.food.scannerTab')}
                </button>
              </div>
            </div>
          ) : (
            <ul className="space-y-1.5">
              {visible.map((food) => {
                const editable = isFoodEditable(food)
                const evaluating = evaluatedId === food.id
                return (
                  <li
                    key={food.id}
                    className="rounded-2xl border border-line bg-panel/70 px-3.5 py-3"
                  >
                    <div className="flex flex-wrap items-start gap-2">
                      <div className="min-w-0 flex-1">
                        <p className="break-words text-[12.5px] font-semibold text-ink">
                          {food.brand} · {food.product_name}
                        </p>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5">
                          <span
                            className={`rounded-full border px-1.5 py-0.5 text-[9px] font-semibold ${SOURCE_CLASS[food.source]}`}
                          >
                            {t(foodSourceKey(food.source))}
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
                          {food.kcal_me_per_kg !== null ? (
                            <span className="text-[10.5px] text-ink-muted">
                              {formatNutritionNumber(
                                food.kcal_me_per_kg,
                                language,
                                0,
                              )}{' '}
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
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          aria-expanded={evaluating}
                          onClick={() =>
                            setEvaluatedId(evaluating ? null : food.id)
                          }
                          className="inline-flex min-h-11 items-center rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                        >
                          {t('nutrition.food.evaluate')}
                        </button>
                        {onAddToPlan && (
                          <button
                            type="button"
                            onClick={() => onAddToPlan(food)}
                            className="inline-flex min-h-11 items-center rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                          >
                            {t('nutrition.food.toPlan')}
                          </button>
                        )}
                        {editable ? (
                          <>
                            <button
                              type="button"
                              aria-label={t('nutrition.food.editNamed', {
                                name: food.product_name,
                              })}
                              onClick={() =>
                                setTarget({ mode: 'edit', food })
                              }
                              className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-line bg-tint text-ink-muted transition-colors hover:bg-hover hover:text-ink"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              aria-label={t('nutrition.food.deleteNamed', {
                                name: food.product_name,
                              })}
                              onClick={() => setConfirmDeleteId(food.id)}
                              className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-line bg-tint text-ink-muted transition-colors hover:bg-hover hover:text-danger"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </>
                        ) : (
                          <span className="rounded-full border border-line bg-tint px-2 py-0.5 text-[9px] text-ink-faint">
                            {t('nutrition.food.curatedReadOnly')}
                          </span>
                        )}
                      </div>
                    </div>

                    {confirmDeleteId === food.id && (
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-500/25 bg-rose-500/[0.07] px-2.5 py-2">
                        <p className="text-[11px] text-ink-soft">
                          {t('nutrition.food.deleteConfirm', {
                            name: food.product_name,
                          })}
                        </p>
                        <div className="flex gap-1.5">
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(null)}
                            className="inline-flex min-h-11 items-center rounded-lg border border-line bg-tint px-2.5 text-[11px] text-ink-soft transition-colors hover:bg-hover"
                          >
                            {t('nutrition.food.cancel')}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              void handleDelete(food)
                            }}
                            disabled={deletingId === food.id}
                            className="inline-flex min-h-11 items-center rounded-lg bg-rose-500 px-2.5 text-[11px] font-semibold text-white transition-colors hover:bg-rose-400 disabled:opacity-50"
                          >
                            {t('nutrition.food.delete')}
                          </button>
                        </div>
                      </div>
                    )}

                    {evaluating && (
                      <div className="mt-2">
                        <FoodEvaluation food={food} patient={patient} compact />
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          )}

          {visibleTotal > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[10.5px] text-ink-muted">
                {t('nutrition.food.totalCount', { count: visibleTotal })}
                {' · '}
                {t('nutrition.food.pageOf', { page, pages: pageCount })}
              </span>
              <div className="flex gap-1.5">
                <button
                  type="button"
                  onClick={() =>
                    setOffset((previous) =>
                      Math.max(0, previous - FOOD_PAGE_SIZE),
                    )
                  }
                  disabled={offset === 0 || isLoading}
                  className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-45"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                  {t('nutrition.food.prev')}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setOffset((previous) => previous + FOOD_PAGE_SIZE)
                  }
                  disabled={offset + FOOD_PAGE_SIZE >= visibleTotal || isLoading}
                  className="inline-flex min-h-11 items-center gap-1 rounded-xl border border-line bg-tint px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-45"
                >
                  {t('nutrition.food.next')}
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          )}

          <div className="flex justify-center">
            <button
              type="button"
              onClick={
                onRetry ?? (() => setReloadKey((previous) => previous + 1))
              }
              disabled={isLoading}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`}
              />
              {t('nutrition.retry')}
            </button>
          </div>
        </>
      )}
      </div>
    </div>
  )
}
