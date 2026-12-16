/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Loader2,
  Plus,
  RefreshCw,
  Scale,
  Trash2,
  TrendingUp,
} from 'lucide-react'
import type { Patient } from '../../types'
import {
  createWeight,
  deleteWeightLog,
  listWeights,
} from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import type {
  NutritionProfile,
  WeightLog,
  WeightLogCreate,
} from './types'
import { formatNutritionNumber } from './PlanCard'
import { bcsZone } from './BcsScale'
import { WarningBanner } from './WarningBanner'
import {
  dateRangeQuery,
  defaultDayRange,
  deleteEntryErrorKey,
  formatDiaryDate,
  toDateInput,
} from './Diary'

export interface WeightChartProps {
  patient: Patient
  online: boolean
  /** Профиль питания: из него берётся целевой вес. */
  profile?: NutritionProfile | null
  /** Готовый список измерений; иначе компонент загружает его сам. */
  weights?: WeightLog[]
  loading?: boolean
  error?: string | null
  onRetry?: () => void
}

/** Поля формы измерения. */
export interface WeightForm {
  weightKg: string
  bcs: string
  measuredAt: string
}

/** Точка графика веса. */
export interface WeightChartPoint {
  x: number
  y: number
  weight: number
  bcs: number | null
  date: string
}

/** Точка BCS на графике. */
export interface BcsChartPoint {
  x: number
  y: number
  bcs: number
}

/** Геометрия SVG-графика без сторонних библиотек. */
export interface WeightChartGeometry {
  width: number
  height: number
  points: WeightChartPoint[]
  bcsPoints: BcsChartPoint[]
  targetY: number | null
  minWeight: number
  maxWeight: number
}

const CHART_WIDTH = 320
const CHART_HEIGHT = 140
const CHART_PADDING = 18

function chartRange(weights: WeightLog[], target: number | null): [number, number] {
  const values = weights.map((item) => item.weight_kg)
  if (target !== null && target > 0) {
    values.push(target)
  }
  if (values.length === 0) {
    return [0, 1]
  }
  let min = Math.min(...values)
  let max = Math.max(...values)
  if (min === max) {
    min -= 1
    max += 1
  }
  const span = max - min
  return [min - span * 0.08, max + span * 0.08]
}

/**
 * Рассчитать координаты графика веса и точек BCS.
 *
 * Вес масштабируется по вертикали вместе с целевой линией; BCS (1–9)
 * откладывается по той же высоте отдельной шкалой, чтобы показать тренд
 * кондиции без второй диаграммы.
 */
export function weightChartGeometry(
  weights: WeightLog[],
  targetWeightKg: number | null,
  width = CHART_WIDTH,
  height = CHART_HEIGHT,
): WeightChartGeometry {
  const ordered = [...weights].sort((left, right) =>
    left.measured_at.localeCompare(right.measured_at),
  )
  const [minWeight, maxWeight] = chartRange(ordered, targetWeightKg)
  const innerWidth = width - CHART_PADDING * 2
  const innerHeight = height - CHART_PADDING * 2
  const top = CHART_PADDING

  const xFor = (index: number): number => {
    if (ordered.length <= 1) {
      return width / 2
    }
    return CHART_PADDING + (index / (ordered.length - 1)) * innerWidth
  }
  const yFor = (value: number): number =>
    top + ((maxWeight - value) / (maxWeight - minWeight)) * innerHeight

  const points: WeightChartPoint[] = ordered.map((item, index) => ({
    x: xFor(index),
    y: yFor(item.weight_kg),
    weight: item.weight_kg,
    bcs: item.bcs,
    date: item.measured_at,
  }))

  const bcsPoints: BcsChartPoint[] = ordered.flatMap((item, index) =>
    item.bcs === null
      ? []
      : [
          {
            x: xFor(index),
            y: top + ((9 - item.bcs) / 8) * innerHeight,
            bcs: item.bcs,
          },
        ],
  )

  const targetY =
    targetWeightKg !== null && targetWeightKg > 0
      ? yFor(targetWeightKg)
      : null

  return {
    width,
    height,
    points,
    bcsPoints,
    targetY,
    minWeight,
    maxWeight,
  }
}

/** Пустая форма измерения: вес не задан, BCS не указан, дата — сегодня. */
export function emptyWeightForm(): WeightForm {
  return {
    weightKg: '',
    bcs: '',
    measuredAt: toDateInput(new Date()),
  }
}

/** Валидация формы веса: возвращает ключи переводов. */
export function weightFormErrors(form: WeightForm): string[] {
  const errors: string[] = []
  const weight = Number(form.weightKg.replace(',', '.'))
  if (!form.weightKg.trim() || Number.isNaN(weight)) {
    errors.push('nutrition.weight.errors.weightRequired')
  } else if (weight <= 0 || weight >= 200) {
    errors.push('nutrition.weight.errors.weightRange')
  }
  if (form.bcs) {
    const bcs = Number(form.bcs)
    if (!Number.isInteger(bcs) || bcs < 1 || bcs > 9) {
      errors.push('nutrition.weight.errors.bcsRange')
    }
  }
  return errors
}

/**
 * Удалить измерение веса через API и вернуть обновлённый список.
 *
 * График и последний вес пересчитываются из возвращённого массива.
 */
export async function deleteWeightEntry(
  weightId: number,
  weights: WeightLog[],
): Promise<WeightLog[]> {
  await deleteWeightLog(weightId)
  return weights.filter((item) => item.id !== weightId)
}

function WeightSkeleton() {
  return (
    <div className="animate-pulse rounded-2xl border border-line bg-panel/60 p-4" aria-hidden="true">
      <div className="h-3 w-32 rounded bg-tint-3" />
      <div className="mt-3 h-24 rounded-xl bg-tint-2" />
    </div>
  )
}

/**
 * Вес и BCS (NUTRITION_UX_SPEC §6.2, Design v2 §11.4).
 *
 * Форма вес/BCS/дата, список измерений и SVG-график с целевой линией из
 * профиля и точками BCS. Пустое состояние подсказывает частоту взвешивания.
 */
export function WeightChart({
  patient,
  online,
  profile,
  weights,
  loading,
  error,
  onRetry,
}: WeightChartProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [loadedWeights, setLoadedWeights] = useState<WeightLog[]>([])
  const [internalLoading, setInternalLoading] = useState(
    weights === undefined,
  )
  const [internalError, setInternalError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [form, setForm] = useState<WeightForm>(emptyWeightForm)
  const [formErrors, setFormErrors] = useState<string[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [notice, setNotice] = useState<{
    title: string
    text: string
  } | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [removedWeightIds, setRemovedWeightIds] = useState<number[]>([])

  useEffect(() => {
    if (weights !== undefined) {
      return
    }
    const controller = new AbortController()
    const range = defaultDayRange(365)
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalError(null)
    listWeights(patient.id, {
      ...dateRangeQuery(range.from, range.to),
      limit: 200,
      signal: controller.signal,
    })
      .then((page) => setLoadedWeights(page.items))
      .catch((cause: unknown) => {
        if (!isAbortError(cause)) {
          setInternalError(errorMessage(cause))
        }
      })
      .finally(() => setInternalLoading(false))
    return () => controller.abort()
  }, [patient.id, weights, reloadKey])

  const items = (weights ?? loadedWeights).filter(
    (item) => !removedWeightIds.includes(item.id),
  )
  const isLoading = loading ?? (weights === undefined ? internalLoading : false)
  const errorText = error !== undefined ? error : internalError
  const targetWeightKg = profile?.target_weight_kg ?? null
  const ordered = [...items].sort((left, right) =>
    right.measured_at.localeCompare(left.measured_at),
  )
  const chart = weightChartGeometry(items, targetWeightKg)
  const latest = ordered[0] ?? null

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const errors = weightFormErrors(form)
    setFormErrors(errors)
    if (errors.length > 0 || submitting || !online) {
      return
    }
    setSubmitting(true)
    setActionError(null)
    setNotice(null)
    try {
      const payload: WeightLogCreate = {
        patient_id: patient.id,
        weight_kg: Number(form.weightKg.replace(',', '.')),
        bcs: form.bcs ? Number(form.bcs) : null,
      }
      if (form.measuredAt) {
        const measured = new Date(`${form.measuredAt}T12:00:00`)
        if (!Number.isNaN(measured.getTime())) {
          payload.measured_at = measured.toISOString()
        }
      }
      const created = await createWeight(payload)
      if (weights === undefined) {
        setLoadedWeights((previous) => [created, ...previous])
      }
      setForm((previous) => ({ ...previous, weightKg: '', bcs: '' }))
      setNotice({
        title: t('nutrition.weight.form.title'),
        text: t('nutrition.weight.form.saved'),
      })
    } catch (cause) {
      setActionError(errorMessage(cause))
    } finally {
      setSubmitting(false)
    }
  }

  async function handleDeleteWeight(item: WeightLog) {
    if (deletingId !== null || !online) {
      return
    }
    setDeletingId(item.id)
    setActionError(null)
    setNotice(null)
    try {
      const next = await deleteWeightEntry(item.id, items)
      if (weights === undefined) {
        setLoadedWeights(next)
      }
      setRemovedWeightIds((previous) =>
        previous.includes(item.id) ? previous : [...previous, item.id],
      )
      setConfirmDeleteId(null)
      setNotice({
        title: t('nutrition.delete.weightDeletedTitle'),
        text: t('nutrition.delete.weightDeleted'),
      })
    } catch (cause) {
      setActionError(t(deleteEntryErrorKey(cause, 'weightError')))
    } finally {
      setDeletingId(null)
    }
  }

  const fieldClass =
    'min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40'
  const labelClass = 'text-[10px] uppercase tracking-wide text-ink-muted'

  return (
    <div className="space-y-3.5">
      <header>
        <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
          <Scale className="h-4 w-4 text-accent-icon" />
          {t('nutrition.weight.title')}
        </h2>
        <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
          {t('nutrition.weight.subtitle')}
        </p>
      </header>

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
          title={t('nutrition.weight.loadError')}
          text={errorText}
          action={{
            label: t('nutrition.retry'),
            onClick: onRetry ?? (() => setReloadKey((key) => key + 1)),
          }}
        />
      )}

      {notice && (
        <WarningBanner
          variant="info"
          title={notice.title}
          text={notice.text}
        />
      )}

      {actionError && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.weight.errors.title')}
          text={actionError}
        />
      )}

      <form
        onSubmit={(event) => {
          void handleSubmit(event)
        }}
        className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4"
      >
        <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
          <Plus className="h-3.5 w-3.5 text-accent-icon" />
          {t('nutrition.weight.form.title')}
        </h3>
        <div className="mt-2 grid gap-2 sm:grid-cols-3">
          <label htmlFor="weight-form-weight" className="flex flex-col gap-1">
            <span className={labelClass}>
              {t('nutrition.weight.form.weight')}
            </span>
            <input
              id="weight-form-weight"
              type="number"
              inputMode="decimal"
              min="0"
              step="0.1"
              value={form.weightKg}
              aria-describedby={
                formErrors.length > 0 ? 'weight-form-errors' : undefined
              }
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  weightKg: event.target.value,
                }))
              }
              placeholder={t('nutrition.weight.form.weightPlaceholder')}
              aria-invalid={
                formErrors.includes(
                  'nutrition.weight.errors.weightRequired',
                ) ||
                formErrors.includes('nutrition.weight.errors.weightRange')
              }
              className={fieldClass}
            />
          </label>

          <label htmlFor="weight-form-bcs" className="flex flex-col gap-1">
            <span className={labelClass}>
              {t('nutrition.weight.form.bcs')}
            </span>
            <select
              id="weight-form-bcs"
              value={form.bcs}
              aria-describedby={
                formErrors.length > 0 ? 'weight-form-errors' : undefined
              }
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  bcs: event.target.value,
                }))
              }
              aria-invalid={formErrors.includes(
                'nutrition.weight.errors.bcsRange',
              )}
              className={fieldClass}
            >
              <option value="">{t('nutrition.weight.form.bcsNone')}</option>
              {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((value) => (
                <option key={value} value={value}>
                  {t('nutrition.bcs.value', { bcs: value })}
                </option>
              ))}
            </select>
          </label>

          <label htmlFor="weight-form-date" className="flex flex-col gap-1">
            <span className={labelClass}>
              {t('nutrition.weight.form.date')}
            </span>
            <input
              id="weight-form-date"
              type="date"
              value={form.measuredAt}
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  measuredAt: event.target.value,
                }))
              }
              className={fieldClass}
            />
          </label>
        </div>

        {formErrors.length > 0 && (
          <ul id="weight-form-errors" className="mt-2 space-y-0.5" role="alert">
            {formErrors.map((key) => (
              <li key={key} className="text-[10.5px] text-danger">
                {t(key)}
              </li>
            ))}
          </ul>
        )}

        <button
          type="submit"
          disabled={submitting || !online}
          className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:opacity-50"
        >
          {submitting ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Plus className="h-3.5 w-3.5" />
          )}
          {submitting
            ? t('nutrition.weight.form.saving')
            : t('nutrition.weight.form.submit')}
        </button>
      </form>

      {isLoading && items.length === 0 ? (
        <WeightSkeleton />
      ) : items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line px-4 py-8 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
            <TrendingUp className="h-5 w-5" />
          </div>
          <h3 className="mt-2 text-[13px] font-semibold text-ink">
            {t('nutrition.weight.emptyTitle')}
          </h3>
          <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.weight.emptyBody')}
          </p>
          <p className="mx-auto mt-2 max-w-md text-[10.5px] leading-4 text-ink-faint">
            {t('nutrition.weight.hint')}
          </p>
        </div>
      ) : (
        <>
          <section className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4">
            <header className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
                <TrendingUp className="h-3.5 w-3.5 text-accent-icon" />
                {t('nutrition.weight.chart.title')}
              </h3>
              {latest && (
                <span className="text-[10.5px] text-ink-muted">
                  {t('nutrition.weight.chart.latest', {
                    weight: formatNutritionNumber(latest.weight_kg, language, 1),
                  })}
                </span>
              )}
            </header>

            <svg
              viewBox={`0 0 ${chart.width} ${chart.height}`}
              role="img"
              aria-label={t('nutrition.weight.chart.title')}
              className="mt-2 h-auto w-full"
            >
              {chart.points.length > 1 && (
                <polyline
                  fill="none"
                  stroke="#34d399"
                  strokeWidth="2"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                  points={chart.points
                    .map((point) => `${point.x},${point.y}`)
                    .join(' ')}
                />
              )}
              {chart.targetY !== null && (
                <line
                  x1={CHART_PADDING}
                  x2={chart.width - CHART_PADDING}
                  y1={chart.targetY}
                  y2={chart.targetY}
                  stroke="#10b981"
                  strokeWidth="1"
                  strokeDasharray="4 4"
                />
              )}
              {chart.points.map((point) => (
                <circle
                  key={`weight-${point.date}`}
                  cx={point.x}
                  cy={point.y}
                  r="3"
                  fill="#34d399"
                  stroke="#065f46"
                  strokeWidth="1"
                >
                  <title>
                    {`${formatDiaryDate(point.date, language)} · ${formatNutritionNumber(point.weight, language, 1)} ${t('nutrition.units.kg')}`}
                  </title>
                </circle>
              ))}
              {chart.bcsPoints.map((point) => (
                <circle
                  key={`bcs-${point.x}-${point.bcs}`}
                  cx={point.x}
                  cy={point.y}
                  r="2"
                  fill="#f59e0b"
                  opacity="0.9"
                >
                  <title>{`BCS ${point.bcs}/9`}</title>
                </circle>
              ))}
            </svg>

            <div className="mt-1 flex flex-wrap gap-3 text-[10px] text-ink-muted">
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-emerald-400" />
                {t('nutrition.weight.chart.weightLegend')}
              </span>
              <span className="inline-flex items-center gap-1">
                <span className="h-2 w-2 rounded-full bg-amber-400" />
                {t('nutrition.weight.chart.bcsLegend')}
              </span>
              {targetWeightKg !== null && (
                <span className="inline-flex items-center gap-1">
                  <span className="h-0.5 w-3 border-t border-dashed border-emerald-500" />
                  {t('nutrition.weight.chart.target', {
                    weight: formatNutritionNumber(
                      targetWeightKg,
                      language,
                      1,
                    ),
                  })}
                </span>
              )}
            </div>
          </section>

          <section className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4">
            <h3 className="text-[12.5px] font-semibold text-ink-strong">
              {t('nutrition.weight.list.title')}
            </h3>
            <ul className="mt-2 space-y-1.5">
              {ordered.map((item) => {
                const zone = bcsZone(item.bcs)
                return (
                  <li
                    key={item.id}
                    className="flex flex-wrap items-baseline justify-between gap-2 rounded-xl bg-tint px-2.5 py-2 text-[11px]"
                  >
                    <span className="text-ink-muted">
                      {formatDiaryDate(item.measured_at, language)}
                    </span>
                    <span className="font-medium text-ink">
                      {formatNutritionNumber(item.weight_kg, language, 2)}{' '}
                      {t('nutrition.units.kg')}
                    </span>
                    <span className="text-ink-muted">
                      {item.bcs !== null
                        ? `${t('nutrition.bcs.value', { bcs: item.bcs })}${
                            zone
                              ? ` · ${t(`nutrition.bcs.zones.${zone}`)}`
                              : ''
                          }`
                        : t('nutrition.weight.list.bcsNone')}
                    </span>
                    {confirmDeleteId === item.id ? (
                      <span className="flex items-center gap-1">
                        <span className="text-ink-soft">
                          {t('nutrition.delete.confirmPrompt')}
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            void handleDeleteWeight(item)
                          }}
                          disabled={deletingId !== null || !online}
                          className="inline-flex min-h-11 items-center gap-1 rounded-lg bg-rose-500/15 px-2.5 text-[10.5px] font-medium text-danger transition-colors hover:bg-rose-500/25 disabled:opacity-50"
                        >
                          {deletingId === item.id && (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          )}
                          {t('nutrition.delete.yes')}
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(null)}
                          disabled={deletingId === item.id}
                          className="inline-flex min-h-11 items-center rounded-lg border border-line px-2.5 text-[10.5px] text-ink-soft transition-colors hover:bg-hover disabled:opacity-50"
                        >
                          {t('nutrition.delete.no')}
                        </button>
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmDeleteId(item.id)}
                        disabled={deletingId !== null || !online}
                        aria-label={t('nutrition.delete.weightAria')}
                        title={t('nutrition.delete.action')}
                        className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-rose-500/10 hover:text-danger disabled:opacity-50"
                      >
                        {deletingId === item.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Trash2 className="h-3.5 w-3.5" />
                        )}
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
          </section>
        </>
      )}

      <p className="rounded-xl border border-line-soft bg-tint px-3 py-2.5 text-[11px] leading-4 text-ink-muted">
        {t('nutrition.weight.hint')}
      </p>

      <div className="flex justify-center">
        <button
          type="button"
          onClick={() => {
            if (onRetry) {
              onRetry()
            } else {
              setReloadKey((key) => key + 1)
            }
          }}
          disabled={isLoading}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`}
          />
          {t('nutrition.retry')}
        </button>
      </div>
    </div>
  )
}
