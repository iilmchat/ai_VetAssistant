/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import {
  BookOpen,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  Utensils,
} from 'lucide-react'
import type { Patient } from '../../types'
import {
  createFeedingLog,
  deleteFeedingLog,
  listFeedingLogs,
  listFoods,
} from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import type {
  FeedingLog,
  FeedingLogCreate,
  FeedingPlan,
  Food,
} from './types'
import { formatNutritionNumber } from './PlanCard'
import { WarningBanner } from './WarningBanner'

export interface DiaryProps {
  patient: Patient
  online: boolean
  /** Активный или последний план питомца (сравнение и быстрое добавление). */
  plan?: FeedingPlan | null
  /** Готовый список кормов; иначе компонент загружает его сам. */
  foods?: Food[]
  /** Готовые записи (например, в тестах); иначе компонент загружает сам. */
  logs?: FeedingLog[]
  loading?: boolean
  error?: string | null
  onRetry?: () => void
}

/** Поля формы ручного добавления кормления. */
export interface FeedingForm {
  foodId: string
  grams: string
  eatenAt: string
  note: string
}

/** Сводка по одному дню дневника. */
export interface DiaryDay {
  date: string
  kcal: number
  count: number
  logs: FeedingLog[]
}

/** Сравнение суммы ккал за день с целью активного плана. */
export interface PlanComparison {
  totalKcal: number
  targetMin: number
  targetMax: number
  /** Отклонение от ближайшей границы цели: < 0 — ниже, > 0 — выше. */
  delta: number
  status: 'below' | 'within' | 'above'
}

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

/** `Date` → `YYYY-MM-DD` в локальной зоне. */
export function toDateInput(value: Date): string {
  return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}`
}

/** `Date` → значение для `datetime-local`. */
export function toDateTimeInput(value: Date): string {
  return `${toDateInput(value)}T${pad(value.getHours())}:${pad(value.getMinutes())}`
}

/** Локальный ключ дня `YYYY-MM-DD` для ISO-даты с сервера. */
export function localDateKey(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return iso.slice(0, 10)
  }
  return toDateInput(date)
}

/** Сегодняшний день в локальной зоне (`YYYY-MM-DD`). */
export function currentDateKey(): string {
  return toDateInput(new Date())
}

/** Диапазон дат по умолчанию: последние `days` дней включительно. */
export function defaultDayRange(days: number): { from: string; to: string } {
  const to = new Date()
  const from = new Date()
  from.setDate(from.getDate() - Math.max(days - 1, 0))
  return { from: toDateInput(from), to: toDateInput(to) }
}

/** Превратить date-инпуты (`YYYY-MM-DD`) в ISO-datetime для query. */
export function dateRangeQuery(
  from: string,
  to: string,
): { from?: string; to?: string } {
  const query: { from?: string; to?: string } = {}
  if (from) {
    const start = new Date(`${from}T00:00:00`)
    if (!Number.isNaN(start.getTime())) {
      query.from = start.toISOString()
    }
  }
  if (to) {
    const end = new Date(`${to}T23:59:59.999`)
    if (!Number.isNaN(end.getTime())) {
      query.to = end.toISOString()
    }
  }
  return query
}

/** `datetime-local` → ISO-строка (или `null`, если значение некорректно). */
export function toInstant(value: string): string | null {
  if (!value) {
    return null
  }
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date.toISOString()
}

/** Дата дня в локали интерфейса (`09.12.2026`). */
export function formatDiaryDate(value: string, language: string): string {
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value)
  const date = new Date(dateOnly ? `${value}T00:00:00` : value)
  if (Number.isNaN(date.getTime())) {
    return '—'
  }
  return date.toLocaleDateString(
    language.startsWith('en') ? 'en-US' : 'ru-RU',
  )
}

/** Время кормления в локали интерфейса (`09:30`). */
export function formatDiaryTime(value: string, language: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return '—'
  }
  return date.toLocaleTimeString(
    language.startsWith('en') ? 'en-US' : 'ru-RU',
    { hour: '2-digit', minute: '2-digit' },
  )
}

/** Название корма или запасной «Корм #id». */
export function diaryFoodLabel(
  foodId: number | null,
  foods: Food[],
  fallback: string,
): string {
  const food = foods.find((item) => item.id === foodId)
  if (!food) {
    return fallback
  }
  return [food.brand, food.product_name].filter(Boolean).join(' · ')
}

/** Сгруппировать записи по локальным дням, новые дни и записи первыми. */
export function groupFeedingLogs(logs: FeedingLog[]): DiaryDay[] {
  const days = new Map<string, DiaryDay>()
  for (const log of logs) {
    const date = localDateKey(log.eaten_at)
    let day = days.get(date)
    if (!day) {
      day = { date, kcal: 0, count: 0, logs: [] }
      days.set(date, day)
    }
    day.kcal += log.kcal
    day.count += 1
    day.logs.push(log)
  }
  for (const day of days.values()) {
    day.logs.sort((left, right) =>
      right.eaten_at.localeCompare(left.eaten_at),
    )
  }
  return [...days.values()].sort((left, right) =>
    right.date.localeCompare(left.date),
  )
}

/** Суммы ккал по дням (без самих записей). */
export function dailyKcalTotals(
  logs: FeedingLog[],
): { date: string; kcal: number; count: number }[] {
  return groupFeedingLogs(logs).map(({ date, kcal, count }) => ({
    date,
    kcal,
    count,
  }))
}

/** Сравнить сумму ккал с целью активного плана. */
export function compareKcalToPlan(
  totalKcal: number,
  plan: FeedingPlan | null | undefined,
): PlanComparison | null {
  if (!plan) {
    return null
  }
  const targetMin = plan.kcal_target_min
  const targetMax = plan.kcal_target_max
  if (totalKcal < targetMin) {
    return {
      totalKcal,
      targetMin,
      targetMax,
      delta: totalKcal - targetMin,
      status: 'below',
    }
  }
  if (totalKcal > targetMax) {
    return {
      totalKcal,
      targetMin,
      targetMax,
      delta: totalKcal - targetMax,
      status: 'above',
    }
  }
  return {
    totalKcal,
    targetMin,
    targetMax,
    delta: 0,
    status: 'within',
  }
}

/** Пустая форма кормления с текущим временем. */
export function emptyFeedingForm(): FeedingForm {
  return {
    foodId: '',
    grams: '',
    eatenAt: toDateTimeInput(new Date()),
    note: '',
  }
}

/** Валидация формы кормления: возвращает ключи переводов. */
export function feedingFormErrors(form: FeedingForm): string[] {
  const errors: string[] = []
  if (!form.foodId) {
    errors.push('nutrition.diary.errors.foodRequired')
  }
  const grams = Number(form.grams.replace(',', '.'))
  if (!form.grams.trim() || Number.isNaN(grams) || grams <= 0) {
    errors.push('nutrition.diary.errors.gramsRequired')
  }
  return errors
}

function errorCode(error: unknown): string | null {
  if (typeof error !== 'object' || error === null || !('code' in error)) {
    return null
  }
  const code = (error as { code?: unknown }).code
  return typeof code === 'string' ? code : null
}

/** Ключ перевода для известных ошибок дневника. */
export function diaryErrorKey(error: unknown): string | null {
  const code = errorCode(error)
  if (code === 'food_missing_calories') {
    return 'nutrition.diary.errors.foodMissingCalories'
  }
  if (code === 'food_not_found') {
    return 'nutrition.diary.errors.foodNotFound'
  }
  return null
}

/** Ключ перевода для ошибок удаления записи/измерения. */
export function deleteEntryErrorKey(
  error: unknown,
  fallback: 'logError' | 'weightError',
): string {
  const code = errorCode(error)
  if (code === 'not_found') {
    return 'nutrition.delete.notFound'
  }
  if (code === 'forbidden') {
    return 'nutrition.delete.forbidden'
  }
  if (code === 'network_error') {
    return 'nutrition.delete.network'
  }
  return `nutrition.delete.${fallback}`
}

/**
 * Удалить запись дневника через API и вернуть обновлённый список.
 *
 * Вынесено из компонента, чтобы тестировать контракт без DOM: после успеха
 * возвращается список без удалённой записи, поэтому суммы ккал пересчитаются.
 */
export async function deleteFeedingLogEntry(
  logId: number,
  logs: FeedingLog[],
): Promise<FeedingLog[]> {
  await deleteFeedingLog(logId)
  return logs.filter((log) => log.id !== logId)
}

function DiarySkeleton() {
  return (
    <div className="space-y-2" aria-hidden="true">
      {[0, 1, 2].map((index) => (
        <div
          key={index}
          className="animate-pulse rounded-2xl border border-line bg-panel/60 p-3"
        >
          <div className="h-3 w-28 rounded bg-tint-3" />
          <div className="mt-2 h-2.5 w-44 rounded bg-tint-2" />
        </div>
      ))}
    </div>
  )
}

/**
 * Дневник кормления (NUTRITION_UX_SPEC §6.1, Design v2 §11.4).
 *
 * Период по умолчанию — 7 дней с переключателем 7/30 и ручными датами.
 * Показывает записи и суммы ккал по дням, сравнивает их с целью активного
 * плана, умеет быстро добавить «Покормил по плану» и заполнить форму вручную.
 */
export function Diary({
  patient,
  online,
  plan,
  foods,
  logs,
  loading,
  error,
  onRetry,
}: DiaryProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [days, setDays] = useState<7 | 30>(7)
  const [range, setRange] = useState(() => defaultDayRange(7))
  const [loadedLogs, setLoadedLogs] = useState<FeedingLog[]>([])
  const [loadedFoods, setLoadedFoods] = useState<Food[]>([])
  const [internalLoading, setInternalLoading] = useState(logs === undefined)
  const [internalError, setInternalError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [form, setForm] = useState<FeedingForm>(emptyFeedingForm)
  const [formErrors, setFormErrors] = useState<string[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [quickBusy, setQuickBusy] = useState(false)
  const [notice, setNotice] = useState<{
    title: string
    text: string
  } | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null)
  const [deletingId, setDeletingId] = useState<number | null>(null)
  const [removedLogIds, setRemovedLogIds] = useState<number[]>([])

  useEffect(() => {
    if (logs !== undefined) {
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalError(null)
    listFeedingLogs(patient.id, {
      ...dateRangeQuery(range.from, range.to),
      limit: 100,
      signal: controller.signal,
    })
      .then((page) => setLoadedLogs(page.items))
      .catch((cause: unknown) => {
        if (!isAbortError(cause)) {
          setInternalError(errorMessage(cause))
        }
      })
      .finally(() => setInternalLoading(false))
    return () => controller.abort()
  }, [patient.id, range.from, range.to, logs, reloadKey])

  useEffect(() => {
    if (foods !== undefined) {
      return
    }
    const controller = new AbortController()
    listFoods({
      species: patient.species,
      limit: 100,
      signal: controller.signal,
    })
      .then((page) => setLoadedFoods(page.items))
      .catch(() => undefined)
    return () => controller.abort()
  }, [foods, patient.species, patient.id])

  const items = (logs ?? loadedLogs).filter(
    (log) => !removedLogIds.includes(log.id),
  )
  const foodList = foods ?? loadedFoods
  const isLoading = loading ?? (logs === undefined ? internalLoading : false)
  const errorText = error !== undefined ? error : internalError
  const activePlan = plan && plan.status === 'active' ? plan : null
  const daysData = groupFeedingLogs(items)
  const todayKey = currentDateKey()
  const todayKcal =
    daysData.find((day) => day.date === todayKey)?.kcal ?? 0
  const todayComparison = compareKcalToPlan(todayKcal, activePlan)
  const planItem = activePlan?.items[0] ?? null

  function applyDays(nextDays: 7 | 30) {
    setDays(nextDays)
    setRange(defaultDayRange(nextDays))
  }

  function prependLog(created: FeedingLog) {
    if (logs === undefined) {
      setLoadedLogs((previous) => [created, ...previous])
    }
  }

  async function handleQuickAdd() {
    if (!activePlan || !planItem || quickBusy || !online) {
      return
    }
    setQuickBusy(true)
    setActionError(null)
    setNotice(null)
    try {
      const created = await createFeedingLog({
        patient_id: patient.id,
        food_id: planItem.food_id,
        amount_g: planItem.grams_per_day,
        note: t('nutrition.diary.quick.note', {
          version: activePlan.version,
        }),
      })
      prependLog(created)
      setNotice({
        title: t('nutrition.diary.addedTitle'),
        text: t('nutrition.diary.quick.addedBody'),
      })
    } catch (cause) {
      const key = diaryErrorKey(cause)
      setActionError(key ? t(key) : errorMessage(cause))
    } finally {
      setQuickBusy(false)
    }
  }

  async function handleDeleteLog(log: FeedingLog) {
    if (deletingId !== null || !online) {
      return
    }
    setDeletingId(log.id)
    setActionError(null)
    setNotice(null)
    try {
      const next = await deleteFeedingLogEntry(log.id, items)
      if (logs === undefined) {
        setLoadedLogs(next)
      }
      setRemovedLogIds((previous) =>
        previous.includes(log.id) ? previous : [...previous, log.id],
      )
      setConfirmDeleteId(null)
      setNotice({
        title: t('nutrition.delete.logDeletedTitle'),
        text: t('nutrition.delete.logDeleted'),
      })
    } catch (cause) {
      setActionError(t(deleteEntryErrorKey(cause, 'logError')))
    } finally {
      setDeletingId(null)
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const errors = feedingFormErrors(form)
    setFormErrors(errors)
    if (errors.length > 0 || submitting || !online) {
      return
    }
    setSubmitting(true)
    setActionError(null)
    setNotice(null)
    try {
      const payload: FeedingLogCreate = {
        patient_id: patient.id,
        food_id: Number(form.foodId),
        amount_g: Number(form.grams.replace(',', '.')),
        note: form.note.trim() || null,
      }
      const eatenAt = toInstant(form.eatenAt)
      if (eatenAt !== null) {
        payload.eaten_at = eatenAt
      }
      const created = await createFeedingLog(payload)
      prependLog(created)
      setForm((previous) => ({
        ...previous,
        grams: '',
        note: '',
      }))
      setNotice({
        title: t('nutrition.diary.addedTitle'),
        text: t('nutrition.diary.form.added'),
      })
    } catch (cause) {
      const key = diaryErrorKey(cause)
      setActionError(key ? t(key) : errorMessage(cause))
    } finally {
      setSubmitting(false)
    }
  }

  function planDeviationText(comparison: PlanComparison): string {
    if (comparison.status === 'within') {
      return t('nutrition.diary.plan.within')
    }
    const key =
      comparison.status === 'below'
        ? 'nutrition.diary.plan.below'
        : 'nutrition.diary.plan.above'
    return t(key, {
      delta: formatNutritionNumber(
        Math.abs(comparison.delta),
        language,
        0,
      ),
    })
  }

  const fieldClass =
    'min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40'
  const labelClass = 'text-[10px] uppercase tracking-wide text-ink-muted'

  return (
    <div className="space-y-3.5">
      <header>
        <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
          <BookOpen className="h-4 w-4 text-accent-icon" />
          {t('nutrition.diary.title')}
        </h2>
        <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
          {t('nutrition.diary.subtitle')}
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
          title={t('nutrition.diary.loadError')}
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
          title={t('nutrition.diary.errors.title')}
          text={actionError}
        />
      )}

      <section className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4">
        <div className="flex flex-wrap items-end gap-2">
          <div className="flex gap-1">
            {([7, 30] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={days === value}
                onClick={() => applyDays(value)}
                className={`inline-flex min-h-11 items-center rounded-xl border px-3 text-[11.5px] font-medium transition-colors ${
                  days === value
                    ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                    : 'border-line bg-tint text-ink-soft hover:bg-hover'
                }`}
              >
                {t(
                  value === 7
                    ? 'nutrition.diary.period.days7'
                    : 'nutrition.diary.period.days30',
                )}
              </button>
            ))}
          </div>
          <label
            htmlFor="diary-period-from"
            className="flex min-w-0 flex-1 flex-col gap-1"
          >
            <span className={labelClass}>
              {t('nutrition.diary.period.from')}
            </span>
            <input
              id="diary-period-from"
              type="date"
              value={range.from}
              onChange={(event) =>
                setRange((previous) => ({
                  ...previous,
                  from: event.target.value,
                }))
              }
              className={fieldClass}
            />
          </label>
          <label
            htmlFor="diary-period-to"
            className="flex min-w-0 flex-1 flex-col gap-1"
          >
            <span className={labelClass}>
              {t('nutrition.diary.period.to')}
            </span>
            <input
              id="diary-period-to"
              type="date"
              value={range.to}
              onChange={(event) =>
                setRange((previous) => ({
                  ...previous,
                  to: event.target.value,
                }))
              }
              className={fieldClass}
            />
          </label>
        </div>
      </section>

      {activePlan && (
        <section className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4">
          <p className="text-[11.5px] font-medium text-ink">
            {t('nutrition.diary.plan.target', {
              min: formatNutritionNumber(activePlan.kcal_target_min, language, 0),
              max: formatNutritionNumber(activePlan.kcal_target_max, language, 0),
            })}
          </p>
          <p className="mt-1 text-[11px] text-ink-muted">
            {t('nutrition.diary.plan.today', {
              kcal: formatNutritionNumber(todayKcal, language, 0),
            })}
          </p>
          {todayComparison && (
            <p
              className={`mt-1 text-[11px] ${
                todayComparison.status === 'within'
                  ? 'text-accent'
                  : 'text-warn'
              }`}
            >
              {planDeviationText(todayComparison)}
            </p>
          )}

          {planItem ? (
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  void handleQuickAdd()
                }}
                disabled={quickBusy || !online}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:opacity-50"
              >
                {quickBusy ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Utensils className="h-3.5 w-3.5" />
                )}
                {quickBusy
                  ? t('nutrition.diary.quick.adding')
                  : t('nutrition.diary.quick.plan')}
              </button>
              <p className="min-w-0 text-[10.5px] leading-4 text-ink-muted">
                {t('nutrition.diary.quick.planHint', {
                  food: diaryFoodLabel(
                    planItem.food_id,
                    foodList,
                    t('nutrition.diary.foodFallback', {
                      id: planItem.food_id,
                    }),
                  ),
                  grams: formatNutritionNumber(planItem.grams_per_day, language, 0),
                })}
              </p>
            </div>
          ) : (
            <p className="mt-2 text-[10.5px] text-ink-muted">
              {t('nutrition.diary.quick.noItems')}
            </p>
          )}
        </section>
      )}

      {!activePlan && (
        <p className="rounded-xl border border-dashed border-line px-3 py-2.5 text-[11px] leading-4 text-ink-muted">
          {t('nutrition.diary.quick.noPlan')}
        </p>
      )}

      {isLoading && items.length === 0 ? (
        <DiarySkeleton />
      ) : items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line px-4 py-8 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
            <Utensils className="h-5 w-5" />
          </div>
          <h3 className="mt-2 text-[13px] font-semibold text-ink">
            {t('nutrition.diary.emptyTitle')}
          </h3>
          <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.diary.emptyBody')}
          </p>
        </div>
      ) : (
        <div className="space-y-2.5">
          {daysData.map((day) => {
            const comparison = compareKcalToPlan(day.kcal, activePlan)
            return (
              <section
                key={day.date}
                className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4"
              >
                <header className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-[12.5px] font-semibold text-ink-strong">
                    {formatDiaryDate(day.date, language)}
                  </h3>
                  <div className="flex items-baseline gap-2 text-[10.5px] text-ink-muted">
                    <span>
                      {t('nutrition.diary.entries', { count: day.count })}
                    </span>
                    <span className="font-semibold text-ink">
                      {t('nutrition.diary.dayTotal', {
                        kcal: formatNutritionNumber(day.kcal, language, 0),
                      })}
                    </span>
                  </div>
                </header>
                {comparison && (
                  <p
                    className={`mt-1 text-[10.5px] ${
                      comparison.status === 'within'
                        ? 'text-accent'
                        : 'text-warn'
                    }`}
                  >
                    {planDeviationText(comparison)}
                  </p>
                )}
                <ul className="mt-2 space-y-1.5">
                  {day.logs.map((log) => (
                    <li
                      key={log.id}
                      className="flex flex-wrap items-baseline justify-between gap-2 rounded-xl bg-tint px-2.5 py-2"
                    >
                      <div className="min-w-0">
                        <p className="text-[11.5px] font-medium text-ink">
                          {diaryFoodLabel(
                            log.food_id,
                            foodList,
                            t('nutrition.diary.foodFallback', {
                              id: log.food_id ?? '—',
                            }),
                          )}
                        </p>
                        {log.note && (
                          <p className="mt-0.5 break-words text-[10.5px] text-ink-muted">
                            {log.note}
                          </p>
                        )}
                      </div>
                      <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 text-[10.5px] text-ink-muted">
                        <span>{formatDiaryTime(log.eaten_at, language)}</span>
                        <span>
                          {formatNutritionNumber(log.amount_g, language, 1)}{' '}
                          {t('nutrition.units.gram')}
                        </span>
                        <span className="font-semibold text-ink">
                          {formatNutritionNumber(log.kcal, language, 1)}{' '}
                          {t('nutrition.units.kcal')}
                        </span>
                        {confirmDeleteId === log.id ? (
                          <span className="flex items-center gap-1">
                            <span className="text-ink-soft">
                              {t('nutrition.delete.confirmPrompt')}
                            </span>
                            <button
                              type="button"
                              onClick={() => {
                                void handleDeleteLog(log)
                              }}
                              disabled={deletingId !== null || !online}
                              className="inline-flex min-h-11 items-center gap-1 rounded-lg bg-rose-500/15 px-2.5 text-[10.5px] font-medium text-danger transition-colors hover:bg-rose-500/25 disabled:opacity-50"
                            >
                              {deletingId === log.id && (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              )}
                              {t('nutrition.delete.yes')}
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteId(null)}
                              disabled={deletingId === log.id}
                              className="inline-flex min-h-11 items-center rounded-lg border border-line px-2.5 text-[10.5px] text-ink-soft transition-colors hover:bg-hover disabled:opacity-50"
                            >
                              {t('nutrition.delete.no')}
                            </button>
                          </span>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(log.id)}
                            disabled={deletingId !== null || !online}
                            aria-label={t('nutrition.delete.logAria')}
                            title={t('nutrition.delete.action')}
                            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-rose-500/10 hover:text-danger disabled:opacity-50"
                          >
                            {deletingId === log.id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="h-3.5 w-3.5" />
                            )}
                          </button>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            )
          })}
        </div>
      )}

      <form
        onSubmit={(event) => {
          void handleSubmit(event)
        }}
        className="rounded-2xl border border-line bg-panel/60 p-3 sm:p-4"
      >
        <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
          <Plus className="h-3.5 w-3.5 text-accent-icon" />
          {t('nutrition.diary.form.title')}
        </h3>

        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <label
            htmlFor="diary-form-food"
            className="flex flex-col gap-1 sm:col-span-2"
          >
            <span className={labelClass}>
              {t('nutrition.diary.form.food')}
            </span>
            <select
              id="diary-form-food"
              value={form.foodId}
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  foodId: event.target.value,
                }))
              }
              aria-invalid={formErrors.includes(
                'nutrition.diary.errors.foodRequired',
              )}
              aria-describedby={
                formErrors.length > 0 ? 'diary-form-errors' : undefined
              }
              className={fieldClass}
            >
              <option value="">
                {t('nutrition.diary.form.foodPlaceholder')}
              </option>
              {foodList.map((food) => (
                <option key={food.id} value={food.id}>
                  {[food.brand, food.product_name]
                    .filter(Boolean)
                    .join(' · ')}
                </option>
              ))}
            </select>
            {foodList.length === 0 && (
              <span className="text-[10.5px] text-ink-muted">
                {t('nutrition.diary.form.noFoods')}
              </span>
            )}
          </label>

          <label htmlFor="diary-form-grams" className="flex flex-col gap-1">
            <span className={labelClass}>
              {t('nutrition.diary.form.grams')}
            </span>
            <input
              id="diary-form-grams"
              type="number"
              inputMode="decimal"
              min="0"
              step="1"
              value={form.grams}
              aria-describedby={
                formErrors.length > 0 ? 'diary-form-errors' : undefined
              }
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  grams: event.target.value,
                }))
              }
              placeholder={t('nutrition.diary.form.gramsPlaceholder')}
              aria-invalid={formErrors.includes(
                'nutrition.diary.errors.gramsRequired',
              )}
              className={fieldClass}
            />
          </label>

          <label htmlFor="diary-form-eaten-at" className="flex flex-col gap-1">
            <span className={labelClass}>
              {t('nutrition.diary.form.eatenAt')}
            </span>
            <input
              id="diary-form-eaten-at"
              type="datetime-local"
              value={form.eatenAt}
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  eatenAt: event.target.value,
                }))
              }
              className={fieldClass}
            />
          </label>

          <label
            htmlFor="diary-form-note"
            className="flex flex-col gap-1 sm:col-span-2"
          >
            <span className={labelClass}>
              {t('nutrition.diary.form.note')}
            </span>
            <input
              id="diary-form-note"
              type="text"
              maxLength={500}
              value={form.note}
              onChange={(event) =>
                setForm((previous) => ({
                  ...previous,
                  note: event.target.value,
                }))
              }
              placeholder={t('nutrition.diary.form.notePlaceholder')}
              className={fieldClass}
            />
          </label>
        </div>

        {formErrors.length > 0 && (
          <ul id="diary-form-errors" className="mt-2 space-y-0.5" role="alert">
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
            ? t('nutrition.diary.form.saving')
            : t('nutrition.diary.form.submit')}
        </button>
      </form>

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
