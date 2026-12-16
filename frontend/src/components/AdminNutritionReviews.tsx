import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ClipboardCheck,
  Eye,
  History,
  Loader2,
  MessageSquare,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  X,
} from 'lucide-react'
import type {
  NutritionReview,
  ReviewContext,
  ReviewContextPatient,
  ReviewContextPlan,
  ReviewContextProfile,
  ReviewContextRecipe,
  ReviewDecisionValue,
  ReviewHistoryItem,
} from '../features/nutrition/types'
import {
  ApiError,
  decideReview,
  getReviewContext,
  listReviewQueue,
} from '../lib/nutrition'
import { formatDate, formatDateTime } from '../lib/format'
import { errorMessage } from '../lib/utils'
import { findingMessage } from '../features/nutrition/RecipeAdequacy'
import { formatNutritionNumber } from '../features/nutrition/PlanCard'

/** Сколько заявок показываем на странице очереди. */
export const REVIEW_PAGE_SIZE = 20

/** SLA клинического ревью из Design v2 §13.5. */
export const REVIEW_SLA_HOURS = 48

/** За сколько часов до дедлайна подсвечиваем заявку как «скоро SLA». */
export const REVIEW_SLA_WARNING_HOURS = 36

/** Максимальная длина комментария ревьюера (совпадает с API). */
export const REVIEW_COMMENT_MAX = 2000

export type ReviewKind = 'plan' | 'recipe'
export type ReviewKindFilter = 'all' | ReviewKind
export type ReviewSlaState = 'ok' | 'warning' | 'overdue'

/** Тип сущности ревью: план кормления или домашний рацион. */
export function reviewKind(review: NutritionReview): ReviewKind {
  return review.recipe_id !== null ? 'recipe' : 'plan'
}

/** Возраст заявки в часах (не меньше нуля). */
export function reviewAgeHours(createdAt: string, now = Date.now()): number {
  const created = Date.parse(createdAt)
  if (Number.isNaN(created)) {
    return 0
  }
  return Math.max(0, (now - created) / 3_600_000)
}

/** Состояние SLA: в норме, близко к дедлайну или просрочено. */
export function reviewSlaState(
  createdAt: string,
  now = Date.now(),
): ReviewSlaState {
  const hours = reviewAgeHours(createdAt, now)
  if (hours >= REVIEW_SLA_HOURS) {
    return 'overdue'
  }
  if (hours >= REVIEW_SLA_WARNING_HOURS) {
    return 'warning'
  }
  return 'ok'
}

/** Оставить в очереди только выбранный тип ревью. */
export function filterReviews(
  reviews: NutritionReview[],
  kind: ReviewKindFilter,
): NutritionReview[] {
  if (kind === 'all') {
    return reviews
  }
  return reviews.filter((review) => reviewKind(review) === kind)
}

/** Сколько страниц в очереди при текущем размере страницы. */
export function reviewPageCount(total: number): number {
  return Math.max(1, Math.ceil(total / REVIEW_PAGE_SIZE))
}

/** Есть ли следующая страница. */
export function reviewHasNext(total: number, page: number): boolean {
  return (page + 1) * REVIEW_PAGE_SIZE < total
}

/** Счётчики по типам для выбранной страницы/очереди. */
export function countReviewKinds(reviews: NutritionReview[]): {
  plans: number
  recipes: number
} {
  let plans = 0
  let recipes = 0
  for (const review of reviews) {
    if (reviewKind(review) === 'recipe') {
      recipes += 1
    } else {
      plans += 1
    }
  }
  return { plans, recipes }
}

/**
 * Проверка комментария перед отправкой решения.
 *
 * Для ``changes_requested`` и ``rejected`` комментарий обязателен и не может
 * быть длиннее 2000 символов — те же правила, что в ``ReviewDecision``.
 */
export function decisionCommentError(
  decision: ReviewDecisionValue,
  comment: string,
): 'required' | 'too_long' | null {
  const trimmed = comment.trim()
  if (decision !== 'approved' && !trimmed) {
    return 'required'
  }
  if (trimmed.length > REVIEW_COMMENT_MAX) {
    return 'too_long'
  }
  return null
}

/**
 * Перевод ошибки API ревью в ключ i18n.
 *
 * ``null`` означает «показываем исходный текст ошибки»: сообщения сети и
 * неожиданных 5xx полезнее не подменять общей фразой.
 */
export function reviewErrorKey(error: unknown): string | null {
  if (!(error instanceof ApiError)) {
    return null
  }
  const code = error.code ?? error.detail
  if (code === 'self_review_forbidden') {
    return 'admin.nutrition.errors.selfReview'
  }
  if (
    code === 'review_not_pending' ||
    code === 'invalid_review_state' ||
    error.status === 409
  ) {
    return 'admin.nutrition.errors.invalidState'
  }
  if (error.status === 404) {
    return 'admin.nutrition.errors.notFound'
  }
  if (error.status === 403) {
    return 'admin.nutrition.errors.forbidden'
  }
  return null
}

/**
 * Отправить решение ревьюера в API.
 *
 * Вынесено из компонента, чтобы тестировать контракт без DOM: для
 * ``changes_requested``/``rejected`` комментарий обязателен, пустой
 * комментарий при approve уходит как ``null``.
 */
export async function submitReviewDecision(
  reviewId: number,
  decision: ReviewDecisionValue,
  comment: string,
): Promise<NutritionReview> {
  const validation = decisionCommentError(decision, comment)
  if (validation !== null) {
    throw new Error(`decision_comment_${validation}`)
  }
  const trimmed = comment.trim()
  return decideReview(reviewId, {
    decision,
    comment: trimmed ? trimmed : null,
  })
}

function slaBadgeClass(state: ReviewSlaState): string {
  if (state === 'overdue') {
    return 'border-rose-500/25 bg-rose-500/10 text-danger'
  }
  if (state === 'warning') {
    return 'border-amber-500/25 bg-amber-500/10 text-warn'
  }
  return 'border-emerald-500/25 bg-emerald-500/10 text-accent'
}

function statusBadgeClass(status: NutritionReview['status']): string {
  if (status === 'approved') {
    return 'border-emerald-500/25 bg-emerald-500/10 text-accent'
  }
  if (status === 'rejected') {
    return 'border-rose-500/25 bg-rose-500/10 text-danger'
  }
  if (status === 'changes_requested') {
    return 'border-amber-500/25 bg-amber-500/10 text-warn'
  }
  return 'border-sky-500/25 bg-sky-500/10 text-sky-text'
}

/**
 * U-12: поведение модального окна — Escape закрывает, Tab не выходит за
 * пределы диалога, при открытии фокус ставится внутрь, при закрытии
 * возвращается на элемент, который открыл диалог.
 */
function useDialogBehavior<T extends HTMLElement>(
  onClose: () => void,
): RefObject<T | null> {
  const dialogRef = useRef<T | null>(null)
  const onCloseRef = useRef(onClose)

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  useEffect(() => {
    const previous =
      typeof document !== 'undefined'
        ? (document.activeElement as HTMLElement | null)
        : null
    const node = dialogRef.current
    if (!node) {
      return
    }
    const dialogNode = node

    const focusable = () =>
      Array.from(
        dialogNode.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => element.tabIndex !== -1)

    if (!dialogNode.contains(document.activeElement)) {
      const first = focusable()[0] ?? dialogNode
      first.focus()
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') {
        return
      }
      const items = focusable()
      if (items.length === 0) {
        event.preventDefault()
        dialogNode.focus()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      if (
        event.shiftKey &&
        (active === first || !dialogNode.contains(active))
      ) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && active === last) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
      if (previous && typeof previous.focus === 'function') {
        previous.focus()
      }
    }
  }, [])

  return dialogRef
}

function formatAge(hours: number, t: TFunction): string {
  if (hours < 1) {
    return t('admin.nutrition.age.justNow')
  }
  if (hours < REVIEW_SLA_HOURS) {
    return t('admin.nutrition.age.hours', { count: Math.floor(hours) })
  }
  return t('admin.nutrition.age.days', {
    count: Math.floor(hours / 24),
  })
}

export interface ReviewQueueViewProps {
  reviews: NutritionReview[]
  counts: { plans: number; recipes: number }
  total: number
  kind: ReviewKindFilter
  loading: boolean
  error: string | null
  onKindChange?: (kind: ReviewKindFilter) => void
  onDecide?: (review: NutritionReview, decision: ReviewDecisionValue) => void
  onOpenContext?: (review: NutritionReview) => void
}

/**
 * Таблица очереди клинического ревью.
 *
 * Чистый презентационный компонент: данные и колбэки приходят сверху, поэтому
 * его можно рендерить статически в тестах без сети и эффектов.
 */
export function ReviewQueueView({
  reviews,
  counts,
  total,
  kind,
  loading,
  error,
  onKindChange,
  onDecide,
  onOpenContext,
}: ReviewQueueViewProps) {
  const { t, i18n } = useTranslation()
  const visible = useMemo(() => filterReviews(reviews, kind), [reviews, kind])

  const kindFilters: { value: ReviewKindFilter; labelKey: string }[] = [
    { value: 'all', labelKey: 'admin.nutrition.filters.all' },
    { value: 'plan', labelKey: 'admin.nutrition.filters.plan' },
    { value: 'recipe', labelKey: 'admin.nutrition.filters.recipe' },
  ]

  return (
    <section aria-label={t('a11y.nutrition.reviewQueue')}>
      <h2 className="sr-only">{t('a11y.nutrition.reviewQueue')}</h2>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div
          role="group"
          aria-label={t('a11y.nutrition.filterGroup')}
          className="flex flex-wrap gap-1.5"
        >
          {kindFilters.map((item) => (
            <button
              key={item.value}
              type="button"
              aria-pressed={kind === item.value}
              onClick={() => onKindChange?.(item.value)}
              className={`inline-flex min-h-11 items-center rounded-lg px-3 text-[12px] font-medium transition-colors ${
                kind === item.value
                  ? 'bg-emerald-500 text-emerald-950'
                  : 'border border-line text-ink-soft hover:bg-hover hover:text-ink'
              }`}
            >
              {t(item.labelKey)}
            </button>
          ))}
        </div>
        <p className="text-[11.5px] text-ink-muted">
          {t('admin.nutrition.counts', {
            plans: counts.plans,
            recipes: counts.recipes,
            total,
          })}
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-4 rounded-xl border border-rose-500/20 bg-rose-500/[0.07] px-3.5 py-3 text-[12.5px] text-danger"
        >
          {error}
        </div>
      )}

      {loading ? (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center justify-center gap-2 rounded-2xl border border-line-soft bg-tint py-16 text-sm text-ink-muted"
        >
          <Loader2 className="h-4 w-4 animate-spin" />
          {t('admin.nutrition.loading')}
        </div>
      ) : visible.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line py-16 text-center text-[13px] text-ink-muted">
          {t('admin.nutrition.empty')}
        </div>
      ) : (
        <div className="overflow-x-auto rounded-2xl border border-line-soft">
          <table className="w-full min-w-[860px] border-collapse text-left">
            <caption className="sr-only">
              {t('a11y.nutrition.reviewQueue')}
            </caption>
            <thead>
              <tr className="border-b border-line-soft bg-tint text-[10.5px] font-semibold uppercase tracking-[0.12em] text-ink-muted">
                <th className="px-4 py-3">{t('admin.nutrition.table.type')}</th>
                <th className="px-4 py-3">
                  {t('admin.nutrition.table.patient')}
                </th>
                <th className="px-4 py-3">{t('admin.nutrition.table.status')}</th>
                <th className="px-4 py-3">{t('admin.nutrition.table.created')}</th>
                <th className="px-4 py-3">{t('admin.nutrition.table.sla')}</th>
                <th className="px-4 py-3">{t('admin.nutrition.table.comment')}</th>
                <th className="px-4 py-3 text-right">
                  {t('admin.nutrition.table.actions')}
                </th>
              </tr>
            </thead>
            <tbody>
              {visible.map((review) => {
                const reviewType = reviewKind(review)
                const ageHours = reviewAgeHours(review.created_at)
                const sla = reviewSlaState(review.created_at)
                return (
                  <tr
                    key={review.id}
                    className="border-b border-line-soft align-top text-[12.5px] last:border-b-0"
                  >
                    <td className="px-4 py-3">
                      <span className="font-medium text-ink">
                        {t(`admin.nutrition.kind.${reviewType}`)}
                      </span>
                      <span className="mt-0.5 block text-[11px] text-ink-muted">
                        {reviewType === 'recipe'
                          ? t('admin.nutrition.ids.recipe', {
                              id: review.recipe_id,
                            })
                          : t('admin.nutrition.ids.plan', {
                              id: review.plan_id,
                            })}
                      </span>
                      <span className="block text-[10.5px] text-ink-faint">
                        {t('admin.nutrition.ids.rules', {
                          version: review.rules_version,
                        })}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-ink-soft">
                      {t('admin.nutrition.ids.patient', {
                        id: review.patient_id,
                      })}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex rounded-full border px-2 py-0.5 text-[10.5px] font-medium ${statusBadgeClass(review.status)}`}
                      >
                        {t(`admin.nutrition.status.${review.status}`)}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-ink-muted">
                      {formatDateTime(review.created_at, i18n.language)}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <span
                        className={`inline-flex rounded-full border px-2 py-0.5 text-[10.5px] font-medium ${slaBadgeClass(sla)}`}
                      >
                        {formatAge(ageHours, t)}
                      </span>
                      <span className="mt-1 block text-[10.5px] text-ink-faint">
                        {sla === 'overdue'
                          ? t('admin.nutrition.sla.overdue')
                          : t('admin.nutrition.sla.limit', {
                              hours: REVIEW_SLA_HOURS,
                            })}
                      </span>
                    </td>
                    <td className="max-w-[220px] px-4 py-3 text-ink-soft">
                      {review.comment ? (
                        <span className="line-clamp-3">{review.comment}</span>
                      ) : (
                        <span className="text-ink-faint">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="flex flex-wrap justify-end gap-1.5">
                        <button
                          type="button"
                          onClick={() => onOpenContext?.(review)}
                          className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-line px-2.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                        >
                          <Eye className="h-3.5 w-3.5" />
                          {t('admin.nutrition.actions.details')}
                        </button>
                        {review.status === 'pending' && (
                          <>
                            <button
                              type="button"
                              onClick={() => onDecide?.(review, 'approved')}
                              className="inline-flex min-h-11 items-center rounded-lg bg-emerald-500/15 px-2.5 text-[11.5px] font-medium text-accent transition-colors hover:bg-emerald-500/25"
                            >
                              {t('admin.nutrition.actions.approve')}
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                onDecide?.(review, 'changes_requested')
                              }
                              className="inline-flex min-h-11 items-center rounded-lg bg-amber-500/10 px-2.5 text-[11.5px] font-medium text-warn transition-colors hover:bg-amber-500/20"
                            >
                              {t('admin.nutrition.actions.changes')}
                            </button>
                            <button
                              type="button"
                              onClick={() => onDecide?.(review, 'rejected')}
                              className="inline-flex min-h-11 items-center rounded-lg bg-rose-500/10 px-2.5 text-[11.5px] font-medium text-danger transition-colors hover:bg-rose-500/20"
                            >
                              {t('admin.nutrition.actions.reject')}
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

interface DecisionTarget {
  review: NutritionReview
  decision: ReviewDecisionValue
}

function decisionTitleKey(decision: ReviewDecisionValue): string {
  if (decision === 'approved') {
    return 'admin.nutrition.decide.approveTitle'
  }
  if (decision === 'changes_requested') {
    return 'admin.nutrition.decide.changesTitle'
  }
  return 'admin.nutrition.decide.rejectTitle'
}

/** Возраст питомца в полных годах по дате рождения (`YYYY-MM-DD`). */
export function reviewContextAgeYears(
  birthDate: string | null,
  now = new Date(),
): number | null {
  if (!birthDate) {
    return null
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(birthDate.trim())
  if (!match) {
    return null
  }
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const birth = new Date(year, month - 1, day)
  if (Number.isNaN(birth.getTime())) {
    return null
  }
  let years = now.getFullYear() - birth.getFullYear()
  const beforeBirthday =
    now.getMonth() < birth.getMonth() ||
    (now.getMonth() === birth.getMonth() && now.getDate() < birth.getDate())
  if (beforeBirthday) {
    years -= 1
  }
  return years >= 0 ? years : null
}

/** Загрузить контекст ревью через API (вынесено для тестирования). */
export async function loadReviewContext(reviewId: number): Promise<ReviewContext> {
  return getReviewContext(reviewId)
}

function reviewPlanStatusLabel(
  status: ReviewContextPlan['status'],
  t: TFunction,
): string {
  if (status === 'draft') {
    return t('nutrition.plan.statusDraft')
  }
  if (status === 'active') {
    return t('nutrition.plan.statusActive')
  }
  return t('nutrition.plan.statusArchived')
}

export interface ReviewContextModalProps {
  review: NutritionReview
  context: ReviewContext | null
  loading: boolean
  error: string | null
  onClose: () => void
}

/**
 * Модальное окно с полным контекстом ревью (U-06).
 *
 * Показывает питомца, профиль питания, план или рецепт, adequacy и историю
 * ревью. Контакты и email владельца в ответе API отсутствуют и не выводятся.
 */
export function ReviewContextModal({
  review,
  context,
  loading,
  error,
  onClose,
}: ReviewContextModalProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const dash = t('admin.nutrition.context.notSet')
  const dialogRef = useDialogBehavior<HTMLDivElement>(onClose)

  function field(label: string, value: string) {
    return (
      <div className="min-w-0">
        <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
          {label}
        </dt>
        <dd className="mt-0.5 break-words text-[12px] text-ink-soft">
          {value}
        </dd>
      </div>
    )
  }

  function renderPatient(patient: ReviewContextPatient) {
    const age = reviewContextAgeYears(patient.birth_date)
    const weight =
      patient.weight !== null
        ? t('admin.nutrition.context.patient.weightValue', {
            weight: formatNutritionNumber(patient.weight, language, 1),
          })
        : dash
    return (
      <section className="rounded-xl border border-line-soft bg-tint p-3.5">
        <h3 className="text-[12.5px] font-semibold text-ink-strong">
          {t('admin.nutrition.context.patient.title')}
        </h3>
        <dl className="mt-2 grid gap-2 sm:grid-cols-2">
          {field(
            t('admin.nutrition.context.patient.name'),
            patient.name || dash,
          )}
          {field(
            t('admin.nutrition.context.patient.species'),
            t(`nutrition.food.species.${patient.species}`, {
              defaultValue: patient.species,
            }),
          )}
          {field(
            t('admin.nutrition.context.patient.breed'),
            patient.breed || dash,
          )}
          {field(
            t('admin.nutrition.context.patient.birthDate'),
            patient.birth_date
              ? formatDate(patient.birth_date, language)
              : dash,
          )}
          {field(
            t('admin.nutrition.context.patient.age'),
            age !== null
              ? t('admin.nutrition.context.patient.ageYears', { years: age })
              : dash,
          )}
          {field(t('admin.nutrition.context.patient.weight'), weight)}
          {field(
            t('admin.nutrition.context.patient.allergies'),
            patient.known_allergies || dash,
          )}
          {field(
            t('admin.nutrition.context.patient.chronic'),
            patient.chronic_conditions || dash,
          )}
        </dl>
      </section>
    )
  }

  function renderProfile(profile: ReviewContextProfile) {
    const conditions =
      profile.medical_conditions.length > 0
        ? profile.medical_conditions
            .map((code) =>
              t(`nutrition.conditions.${code}`, { defaultValue: code }),
            )
            .join(', ')
        : dash
    const targetWeight =
      profile.target_weight_kg !== null
        ? t('admin.nutrition.context.profile.targetWeightValue', {
            weight: formatNutritionNumber(
              profile.target_weight_kg,
              language,
              1,
            ),
          })
        : dash
    return (
      <section className="rounded-xl border border-line-soft bg-tint p-3.5">
        <h3 className="text-[12.5px] font-semibold text-ink-strong">
          {t('admin.nutrition.context.profile.title')}
        </h3>
        <dl className="mt-2 grid gap-2 sm:grid-cols-2">
          {field(
            t('admin.nutrition.context.profile.bcs'),
            profile.bcs !== null ? `${profile.bcs}/9` : dash,
          )}
          {field(
            t('admin.nutrition.context.profile.mcs'),
            profile.mcs !== null ? `${profile.mcs}/3` : dash,
          )}
          {field(
            t('admin.nutrition.context.profile.neutered'),
            profile.neutered
              ? t('admin.nutrition.context.profile.yes')
              : t('admin.nutrition.context.profile.no'),
          )}
          {field(
            t('admin.nutrition.context.profile.activity'),
            t(`nutrition.activityLevels.${profile.activity_level}`, {
              defaultValue: profile.activity_level,
            }),
          )}
          {field(
            t('admin.nutrition.context.profile.dietType'),
            t(`nutrition.dietTypes.${profile.diet_type}`, {
              defaultValue: profile.diet_type,
            }),
          )}
          {field(
            t('admin.nutrition.context.profile.targetWeight'),
            targetWeight,
          )}
          {field(
            t('admin.nutrition.context.profile.conditions'),
            conditions,
          )}
          {field(
            t('admin.nutrition.context.profile.foodAllergies'),
            profile.food_allergies || dash,
          )}
          {field(
            t('admin.nutrition.context.profile.currentFood'),
            profile.current_food_id !== null
              ? t('admin.nutrition.context.profile.currentFoodValue', {
                  id: profile.current_food_id,
                })
              : dash,
          )}
          {field(
            t('admin.nutrition.context.profile.notes'),
            profile.notes || dash,
          )}
        </dl>
      </section>
    )
  }

  function renderPlan(plan: ReviewContextPlan) {
    return (
      <section className="rounded-xl border border-line-soft bg-tint p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[12.5px] font-semibold text-ink-strong">
            {t('admin.nutrition.context.plan.title')}
          </h3>
          <span className="text-[11px] text-ink-muted">
            {t('admin.nutrition.context.plan.version', {
              version: plan.version,
            })}
          </span>
          <span className="rounded-full border border-line bg-panel px-2 py-0.5 text-[10.5px] text-ink-soft">
            {reviewPlanStatusLabel(plan.status, t)}
          </span>
        </div>
        <dl className="mt-2 grid gap-2 sm:grid-cols-3">
          {field(
            t('admin.nutrition.context.plan.rer'),
            `${formatNutritionNumber(plan.rer_kcal, language, 0)} ${t('nutrition.units.kcal')}`,
          )}
          {field(
            t('admin.nutrition.context.plan.mer'),
            `${formatNutritionNumber(plan.mer_kcal, language, 0)} ${t('nutrition.units.kcal')} × ${formatNutritionNumber(plan.mer_factor, language, 2)}`,
          )}
          {field(
            t('admin.nutrition.context.plan.kcal'),
            t('admin.nutrition.context.plan.range', {
              min: formatNutritionNumber(plan.kcal_target_min, language, 0),
              max: formatNutritionNumber(plan.kcal_target_max, language, 0),
            }),
          )}
          {field(
            t('admin.nutrition.context.plan.water'),
            `${t('admin.nutrition.context.plan.range', {
              min: formatNutritionNumber(plan.water_ml_min, language, 0),
              max: formatNutritionNumber(plan.water_ml_max, language, 0),
            })} ${t('nutrition.units.ml')}`,
          )}
          {field(
            t('admin.nutrition.context.plan.vetReview'),
            plan.vet_review_required
              ? t('admin.nutrition.context.profile.yes')
              : t('admin.nutrition.context.profile.no'),
          )}
          {field(
            t('admin.nutrition.context.plan.rules'),
            plan.rules_version || dash,
          )}
          {field(
            t('admin.nutrition.context.plan.flags'),
            plan.safety_flags.length > 0
              ? plan.safety_flags
                  .map((code) =>
                    t(`nutrition.warnings.${code}`, { defaultValue: code }),
                  )
                  .join('; ')
              : dash,
          )}
          {field(
            t('admin.nutrition.context.plan.explanation'),
            plan.explanation || dash,
          )}
          {field(
            t('admin.nutrition.context.plan.sources'),
            plan.sources.length > 0 ? plan.sources.join(', ') : dash,
          )}
        </dl>
        <h4 className="mt-3 text-[11.5px] font-semibold text-ink">
          {t('admin.nutrition.context.plan.items')}
        </h4>
        {plan.items.length === 0 ? (
          <p className="mt-1 text-[11.5px] text-ink-muted">
            {t('admin.nutrition.context.plan.noItems')}
          </p>
        ) : (
          <ul className="mt-1.5 space-y-1.5">
            {plan.items.map((item, index) => (
              <li
                key={`${item.food_id}-${item.role}-${index}`}
                className="rounded-lg border border-line-soft bg-panel px-2.5 py-2 text-[11.5px]"
              >
                <p className="font-medium text-ink">
                  {[item.food_brand, item.food_name]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
                <p className="mt-1 text-ink-muted">
                  {t('admin.nutrition.context.plan.itemRole')}:{' '}
                  {t(`admin.nutrition.context.roles.${item.role}`, {
                    defaultValue: item.role,
                  })}{' '}
                  · {t('admin.nutrition.context.plan.itemGrams')}:{' '}
                  {formatNutritionNumber(item.grams_per_day, language, 0)}{' '}
                  {t('nutrition.units.gram')} ·{' '}
                  {t('admin.nutrition.context.plan.itemKcal')}:{' '}
                  {formatNutritionNumber(item.kcal_per_day, language, 0)}{' '}
                  {t('nutrition.units.kcal')} ·{' '}
                  {t('admin.nutrition.context.plan.itemMeals')}:{' '}
                  {item.meals_per_day}
                </p>
                {item.schedule.length > 0 && (
                  <p className="mt-0.5 text-ink-muted">
                    {t('admin.nutrition.context.plan.itemSchedule')}:{' '}
                    {item.schedule.join(', ')}
                  </p>
                )}
                {item.notes && (
                  <p className="mt-0.5 break-words text-ink-muted">
                    {t('admin.nutrition.context.plan.itemNotes')}:{' '}
                    {item.notes}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    )
  }

  function renderRecipe(recipe: ReviewContextRecipe) {
    const findings = recipe.adequacy?.findings ?? []
    const nutrientEntries = Object.entries(recipe.nutrients ?? {})
    return (
      <section className="rounded-xl border border-line-soft bg-tint p-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[12.5px] font-semibold text-ink-strong">
            {t('admin.nutrition.context.recipe.title')}
          </h3>
          <span className="text-[12px] font-medium text-ink">
            {recipe.name}
          </span>
          <span className="rounded-full border border-line bg-panel px-2 py-0.5 text-[10.5px] text-ink-soft">
            {t(`nutrition.recipes.status.${recipe.status}`, {
              defaultValue: recipe.status,
            })}
          </span>
          {recipe.is_active && (
            <span className="rounded-full border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[10.5px] text-accent">
              {t('admin.nutrition.context.recipe.active')}
            </span>
          )}
        </div>
        <dl className="mt-2 grid gap-2 sm:grid-cols-3">
          {field(
            t('admin.nutrition.context.recipe.kcal'),
            `${formatNutritionNumber(recipe.total_kcal, language, 1)} ${t('nutrition.units.kcal')}`,
          )}
          {field(
            t('admin.nutrition.context.recipe.grams'),
            `${formatNutritionNumber(recipe.total_grams, language, 1)} ${t('nutrition.units.gram')}`,
          )}
          {field(
            t('admin.nutrition.context.recipe.meals'),
            String(recipe.meals_per_day),
          )}
          {field(
            t('admin.nutrition.context.recipe.kcalPerDay'),
            recipe.kcal_per_day !== null
              ? `${formatNutritionNumber(recipe.kcal_per_day, language, 0)} ${t('nutrition.units.kcal')}`
              : dash,
          )}
          {field(
            t('admin.nutrition.context.recipe.gramsPerDay'),
            recipe.grams_per_day !== null
              ? `${formatNutritionNumber(recipe.grams_per_day, language, 0)} ${t('nutrition.units.gram')}`
              : dash,
          )}
          {field(
            t('admin.nutrition.context.recipe.rules'),
            recipe.rules_version || dash,
          )}
        </dl>

        {nutrientEntries.length > 0 && (
          <>
            <h4 className="mt-3 text-[11.5px] font-semibold text-ink">
              {t('admin.nutrition.context.recipe.nutrients')}
            </h4>
            <dl className="mt-1 grid gap-1.5 sm:grid-cols-3">
              {nutrientEntries.map(([key, value]) =>
                field(
                  t(`nutrition.recipes.nutrients.${key}`, {
                    defaultValue: key,
                  }),
                  value !== null && typeof value === 'number'
                    ? formatNutritionNumber(value, language, 2)
                    : dash,
                ),
              )}
            </dl>
          </>
        )}

        <h4 className="mt-3 text-[11.5px] font-semibold text-ink">
          {t('admin.nutrition.context.recipe.adequacy')}
        </h4>
        {recipe.adequacy?.nutrient_data_incomplete && (
          <p className="mt-1 rounded-lg border border-amber-500/25 bg-amber-500/[0.07] px-2.5 py-2 text-[11px] text-warn">
            {t('admin.nutrition.context.recipe.incomplete')}
          </p>
        )}
        {findings.length === 0 ? (
          <p className="mt-1 text-[11.5px] text-ink-muted">
            {t('admin.nutrition.context.recipe.noFindings')}
          </p>
        ) : (
          <ul className="mt-1.5 space-y-1">
            {findings.map((finding, index) => {
              const localized = i18n.language.startsWith('en')
                ? t(`nutrition.recipes.findings.${finding.code}`, {
                    defaultValue: findingMessage(finding, i18n.language),
                  })
                : findingMessage(finding, i18n.language)
              return (
                <li
                  key={`${finding.code}-${finding.nutrient}-${index}`}
                  className="rounded-lg border border-line-soft bg-panel px-2.5 py-1.5 text-[11px] text-ink-soft"
                >
                  <span className="font-medium">
                    {t(
                      `nutrition.recipes.adequacy.severity.${finding.severity}`,
                      { defaultValue: finding.severity },
                    )}
                    :
                  </span>{' '}
                  {localized}
                </li>
              )
            })}
          </ul>
        )}

        <h4 className="mt-3 text-[11.5px] font-semibold text-ink">
          {t('admin.nutrition.context.recipe.items')}
        </h4>
        {recipe.items.length === 0 ? (
          <p className="mt-1 text-[11.5px] text-ink-muted">
            {t('admin.nutrition.context.recipe.noItems')}
          </p>
        ) : (
          <ul className="mt-1.5 space-y-1.5">
            {recipe.items.map((item, index) => {
              const name = i18n.language.startsWith('en')
                ? item.ingredient_name_en || item.ingredient_name_ru
                : item.ingredient_name_ru || item.ingredient_name_en
              return (
                <li
                  key={`${item.ingredient_id}-${index}`}
                  className="rounded-lg border border-line-soft bg-panel px-2.5 py-2 text-[11.5px]"
                >
                  <p className="font-medium text-ink">{name}</p>
                  <p className="mt-0.5 text-ink-muted">
                    {t('admin.nutrition.context.recipe.itemGrams')}:{' '}
                    {formatNutritionNumber(item.grams, language, 1)}{' '}
                    {t('nutrition.units.gram')} ·{' '}
                    {t('admin.nutrition.context.recipe.itemState')}:{' '}
                    {t(`nutrition.recipes.item.${item.state}`, {
                      defaultValue: item.state,
                    })}
                  </p>
                  {item.note && (
                    <p className="mt-0.5 break-words text-ink-muted">
                      {t('admin.nutrition.context.recipe.itemNote')}:{' '}
                      {item.note}
                    </p>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </section>
    )
  }

  function renderHistory(history: ReviewHistoryItem[]) {
    return (
      <section className="rounded-xl border border-line-soft bg-tint p-3.5">
        <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
          <History className="h-3.5 w-3.5 text-accent-icon" />
          {t('admin.nutrition.context.history.title')}
        </h3>
        {history.length === 0 ? (
          <p className="mt-1.5 text-[11.5px] text-ink-muted">
            {t('admin.nutrition.context.history.empty')}
          </p>
        ) : (
          <ul className="mt-2 space-y-1.5">
            {history.map((item) => (
              <li
                key={item.id}
                className="rounded-lg border border-line-soft bg-panel px-2.5 py-2 text-[11.5px]"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`inline-flex rounded-full border px-2 py-0.5 text-[10.5px] font-medium ${statusBadgeClass(item.status)}`}
                  >
                    {t(`admin.nutrition.status.${item.status}`)}
                  </span>
                  <span className="text-ink-muted">
                    {t('admin.nutrition.context.history.created')}:{' '}
                    {formatDateTime(item.created_at, language)}
                  </span>
                  {item.resolved_at && (
                    <span className="text-ink-muted">
                      {t('admin.nutrition.context.history.resolved')}:{' '}
                      {formatDateTime(item.resolved_at, language)}
                    </span>
                  )}
                  {item.reviewer_id !== null && (
                    <span className="text-ink-muted">
                      {t('admin.nutrition.context.history.reviewer', {
                        id: item.reviewer_id,
                      })}
                    </span>
                  )}
                </div>
                <p className="mt-1 break-words text-ink-soft">
                  {item.comment ||
                    t('admin.nutrition.context.history.noComment')}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    )
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay px-4 py-6 backdrop-blur-sm"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-context-title"
        tabIndex={-1}
        className="max-h-[90vh] w-full max-w-3xl overflow-y-auto overscroll-contain rounded-2xl border border-line bg-panel-2 p-5 shadow-2xl"
      >
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
            <ClipboardCheck className="h-5 w-5" />
          </div>
          <div className="min-w-0 flex-1">
            <h2
              id="review-context-title"
              className="text-[15px] font-semibold text-ink-strong"
            >
              {t('admin.nutrition.context.title')}
            </h2>
            <p className="mt-0.5 text-[11.5px] text-ink-muted">
              {t(`admin.nutrition.kind.${reviewKind(review)}`)}{' '}
              {t('admin.nutrition.decide.reviewId', { id: review.id })}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('admin.nutrition.context.close')}
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-hover hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {loading && (
          <div
            role="status"
            className="mt-4 flex items-center justify-center gap-2 rounded-xl border border-line-soft bg-tint py-10 text-[12.5px] text-ink-muted"
          >
            <Loader2 className="h-4 w-4 animate-spin" />
            {t('admin.nutrition.context.loading')}
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-xl border border-rose-500/20 bg-rose-500/[0.07] px-3.5 py-3 text-[12.5px] text-danger"
          >
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {error}
          </div>
        )}

        {!loading && !error && context && (
          <div className="mt-4 space-y-3">
            {renderPatient(context.patient)}
            {context.profile && renderProfile(context.profile)}
            {context.plan && renderPlan(context.plan)}
            {context.recipe && renderRecipe(context.recipe)}
            {renderHistory(context.history)}
          </div>
        )}

        <div className="mt-4 flex justify-end">
          <button
            type="button"
            onClick={onClose}
            className="inline-flex min-h-11 items-center rounded-xl border border-line px-4 text-[12.5px] text-ink-soft transition-colors hover:bg-hover"
          >
            {t('admin.nutrition.context.close')}
          </button>
        </div>
      </div>
    </div>
  )
}

interface ReviewDecisionDialogProps {
  target: DecisionTarget
  comment: string
  actionLoading: boolean
  actionError: string | null
  onCommentChange: (value: string) => void
  onClose: () => void
  onSubmit: () => void
}

/**
 * U-12: модалка решения ревьюера.
 *
 * Вынесена в отдельный компонент, чтобы focus-trap/Escape работали только
 * пока окно смонтировано, а фокус возвращался на кнопку, открывшую его.
 */
function ReviewDecisionDialog({
  target,
  comment,
  actionLoading,
  actionError,
  onCommentChange,
  onClose,
  onSubmit,
}: ReviewDecisionDialogProps) {
  const { t } = useTranslation()
  const dialogRef = useDialogBehavior<HTMLFormElement>(() => {
    if (!actionLoading) {
      onClose()
    }
  })

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay px-4 py-6 backdrop-blur-sm"
      onClick={(event) => {
        if (!actionLoading && event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <form
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="review-decision-title"
        tabIndex={-1}
        onSubmit={(event) => {
          event.preventDefault()
          onSubmit()
        }}
        className="max-h-[90vh] w-full max-w-[440px] overflow-y-auto overscroll-contain rounded-2xl border border-line bg-panel-2 p-5 shadow-2xl"
      >
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
            <MessageSquare className="h-5 w-5" />
          </div>
          <div className="min-w-0 flex-1">
            <h2
              id="review-decision-title"
              className="text-[15px] font-semibold text-ink-strong"
            >
              {t(decisionTitleKey(target.decision))}
            </h2>
            <p className="mt-0.5 text-[11.5px] text-ink-muted">
              {t(`admin.nutrition.kind.${reviewKind(target.review)}`)}{' '}
              {t('admin.nutrition.decide.reviewId', {
                id: target.review.id,
              })}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={actionLoading}
            aria-label={t('admin.nutrition.close')}
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-ink-muted transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p className="mt-3 break-words text-[12.5px] leading-5 text-ink-soft">
          {t('admin.nutrition.decide.body', {
            patient: target.review.patient_id,
          })}
        </p>

        <label htmlFor="review-decision-comment" className="mt-3 block">
          <span className="mb-1.5 block text-[11px] font-medium uppercase tracking-wide text-ink-muted">
            {target.decision === 'approved'
              ? t('admin.nutrition.decide.commentOptional')
              : t('admin.nutrition.decide.commentLabel')}
          </span>
          <textarea
            id="review-decision-comment"
            autoFocus
            rows={3}
            maxLength={REVIEW_COMMENT_MAX}
            value={comment}
            aria-invalid={actionError !== null}
            aria-describedby={
              actionError !== null ? 'review-decision-error' : undefined
            }
            onChange={(event) => onCommentChange(event.target.value)}
            placeholder={t('admin.nutrition.decide.commentPlaceholder')}
            className="w-full resize-none rounded-xl border border-line bg-field px-3 py-2.5 text-[13.5px] text-ink outline-none placeholder:text-ink-faint focus:border-emerald-500/40"
          />
          <span className="mt-1 block text-right text-[10.5px] text-ink-faint">
            {comment.length}/{REVIEW_COMMENT_MAX}
          </span>
        </label>

        {actionError && (
          <p
            id="review-decision-error"
            role="alert"
            className="mt-2 flex items-start gap-1.5 break-words rounded-lg border border-rose-500/20 bg-rose-500/[0.07] px-3 py-2 text-[12px] text-danger"
          >
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            {actionError}
          </p>
        )}

        <div className="mt-4 flex gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={actionLoading}
            className="inline-flex min-h-11 flex-1 items-center justify-center rounded-xl border border-line px-4 text-[13px] text-ink-soft transition-colors hover:bg-hover disabled:opacity-50"
          >
            {t('admin.nutrition.cancel')}
          </button>
          <button
            type="submit"
            disabled={actionLoading}
            className={`inline-flex min-h-11 flex-1 items-center justify-center gap-2 rounded-xl px-4 text-[13px] font-semibold transition-colors disabled:opacity-60 ${
              target.decision === 'approved'
                ? 'bg-emerald-500 text-emerald-950 hover:bg-emerald-400'
                : target.decision === 'changes_requested'
                  ? 'bg-amber-500 text-amber-950 hover:bg-amber-400'
                  : 'bg-rose-500 text-rose-950 hover:bg-rose-400'
            }`}
          >
            {actionLoading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : target.decision === 'approved' ? (
              <Check className="h-4 w-4" />
            ) : target.decision === 'changes_requested' ? (
              <RotateCcw className="h-4 w-4" />
            ) : (
              <X className="h-4 w-4" />
            )}
            {target.decision === 'approved'
              ? t('admin.nutrition.actions.approve')
              : target.decision === 'changes_requested'
                ? t('admin.nutrition.actions.changes')
                : t('admin.nutrition.actions.reject')}
          </button>
        </div>
      </form>
    </div>
  )
}

/**
 * Очередь клинического ревью питания для админ-панели.
 *
 * Показывает только ``pending``-заявки (бэкенд отдаёт очередь FIFO), позволяет
 * фильтровать по типу на клиенте и закрывать ревью решением с комментарием.
 */
export function AdminNutritionReviews() {
  const { t } = useTranslation()
  const [reviews, setReviews] = useState<NutritionReview[]>([])
  const [countReviews, setCountReviews] = useState<NutritionReview[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(0)
  const [kind, setKind] = useState<ReviewKindFilter>('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [target, setTarget] = useState<DecisionTarget | null>(null)
  const [comment, setComment] = useState('')
  const [actionLoading, setActionLoading] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const [contextTarget, setContextTarget] = useState<NutritionReview | null>(
    null,
  )
  const [context, setContext] = useState<ReviewContext | null>(null)
  const [contextLoading, setContextLoading] = useState(false)
  const [contextError, setContextError] = useState<string | null>(null)
  const contextRequestRef = useRef(0)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [pageData, countData] = await Promise.all([
        listReviewQueue({
          limit: REVIEW_PAGE_SIZE,
          offset: page * REVIEW_PAGE_SIZE,
        }),
        listReviewQueue({ limit: 100, offset: 0 }),
      ])
      setReviews(pageData.items)
      setCountReviews(countData.items)
      setTotal(pageData.total)
    } catch (requestError) {
      setError(errorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }, [page])

  useEffect(() => {
    // Загрузка очереди при смене страницы.
    // oxlint-disable-next-line react/set-state-in-effect
    void load()
  }, [load])

  const counts = useMemo(() => countReviewKinds(countReviews), [countReviews])
  const pageCount = reviewPageCount(total)

  function openDecision(
    review: NutritionReview,
    decision: ReviewDecisionValue,
  ) {
    setTarget({ review, decision })
    setComment('')
    setActionError(null)
    setNotice(null)
  }

  function closeDecision() {
    setTarget(null)
    setComment('')
    setActionError(null)
  }

  async function openContext(review: NutritionReview) {
    const requestId = contextRequestRef.current + 1
    contextRequestRef.current = requestId
    setContextTarget(review)
    setContext(null)
    setContextLoading(true)
    setContextError(null)
    setNotice(null)
    try {
      const loaded = await loadReviewContext(review.id)
      if (contextRequestRef.current === requestId) {
        setContext(loaded)
      }
    } catch (requestError) {
      if (contextRequestRef.current === requestId) {
        const key = reviewErrorKey(requestError)
        setContextError(key ? t(key) : errorMessage(requestError))
      }
    } finally {
      if (contextRequestRef.current === requestId) {
        setContextLoading(false)
      }
    }
  }

  function closeContext() {
    contextRequestRef.current += 1
    setContextTarget(null)
    setContext(null)
    setContextLoading(false)
    setContextError(null)
  }

  async function submitDecision() {
    if (!target) {
      return
    }
    const validation = decisionCommentError(target.decision, comment)
    if (validation === 'required') {
      setActionError(t('admin.nutrition.decide.commentRequired'))
      return
    }
    if (validation === 'too_long') {
      setActionError(t('admin.nutrition.decide.commentTooLong'))
      return
    }

    setActionLoading(true)
    setActionError(null)
    try {
      await submitReviewDecision(target.review.id, target.decision, comment)
      setTarget(null)
      setComment('')
      setNotice(t('admin.nutrition.notices.decided'))
      await load()
    } catch (requestError) {
      const key = reviewErrorKey(requestError)
      setActionError(key ? t(key) : errorMessage(requestError))
    } finally {
      setActionLoading(false)
    }
  }

  return (
    <div>
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[12.5px] text-ink-soft">
          <ClipboardCheck className="h-4 w-4 text-accent" />
          {t('admin.nutrition.queueHint', { hours: REVIEW_SLA_HOURS })}
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          aria-label={t('admin.nutrition.refresh')}
          className="inline-flex min-h-11 items-center gap-2 rounded-lg border border-line px-2.5 text-[11.5px] text-ink-soft transition-colors hover:bg-hover disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`}
          />
          {t('admin.nutrition.refresh')}
        </button>
      </div>

      {notice && (
        <div
          role="status"
          aria-live="polite"
          className="mb-3 flex items-start gap-2 rounded-xl border border-emerald-500/20 bg-emerald-500/[0.07] px-3.5 py-2.5 text-[12px] text-accent"
        >
          <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span className="min-w-0 flex-1 break-words">{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            aria-label={t('admin.nutrition.noticeClose')}
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg text-accent transition-opacity hover:opacity-70"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <ReviewQueueView
        reviews={reviews}
        counts={counts}
        total={total}
        kind={kind}
        loading={loading}
        error={error}
        onKindChange={(next) => {
          setKind(next)
          setPage(0)
        }}
        onDecide={openDecision}
        onOpenContext={(review) => {
          void openContext(review)
        }}
      />

      {total > REVIEW_PAGE_SIZE && (
        <div className="mt-3 flex items-center justify-between gap-2 text-[11.5px] text-ink-muted">
          <button
            type="button"
            onClick={() => setPage((previous) => Math.max(0, previous - 1))}
            disabled={page === 0 || loading}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-line px-2.5 text-ink-soft transition-colors hover:bg-hover disabled:opacity-40"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            {t('admin.nutrition.previous')}
          </button>
          <span>
            {t('admin.nutrition.page', {
              page: page + 1,
              total: pageCount,
            })}
          </span>
          <button
            type="button"
            onClick={() =>
              setPage((previous) =>
                reviewHasNext(total, previous) ? previous + 1 : previous,
              )
            }
            disabled={!reviewHasNext(total, page) || loading}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-line px-2.5 text-ink-soft transition-colors hover:bg-hover disabled:opacity-40"
          >
            {t('admin.nutrition.next')}
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {contextTarget && (
        <ReviewContextModal
          review={contextTarget}
          context={context}
          loading={contextLoading}
          error={contextError}
          onClose={closeContext}
        />
      )}

      {target && (
        <ReviewDecisionDialog
          target={target}
          comment={comment}
          actionLoading={actionLoading}
          actionError={actionError}
          onCommentChange={setComment}
          onClose={closeDecision}
          onSubmit={() => {
            void submitDecision()
          }}
        />
      )}
    </div>
  )
}
