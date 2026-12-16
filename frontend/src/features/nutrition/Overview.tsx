import { useEffect, useState } from 'react'
/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  FileText,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Scale,
  Send,
  Sparkles,
} from 'lucide-react'
import type { Patient } from '../../types'
import {
  activatePlan,
  listPlanReviews,
  listRecipes,
  submitPlanReview,
} from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import type {
  FeedingPlan,
  Food,
  NutritionProfile,
  NutritionReview,
  Recipe,
  ReviewStatus,
} from './types'
import {
  formatNutritionNumber,
  PlanCard,
} from './PlanCard'
import { WarningBanner } from './WarningBanner'
import type { WarningVariant } from './WarningBanner'
import { activationNoticeKey } from './PlanStepResult'

export interface OverviewProps {
  patient: Patient
  profile: NutritionProfile | null
  plan: FeedingPlan | null
  foods: Food[]
  loading: boolean
  error: string | null
  online: boolean
  onRetry: () => void
  onEditProfile: () => void
  onCreatePlan: () => void
  onPlanUpdated: (plan: FeedingPlan) => void
  onAskChat?: (prompt: string) => void
  /** Переключить таб на «Рецепты» (кнопка в карточке активного рациона). */
  onOpenRecipes?: () => void
  /** Готовый список ревью плана (например, для тестов); иначе грузится сам. */
  reviews?: NutritionReview[]
  /** Готовый активный рецепт (например, для тестов); иначе грузится сам. */
  activeRecipe?: Recipe | null
}

/** Коды, которые показываем отдельными баннерами на обзоре. */
const OVERVIEW_WARNINGS = new Set([
  'vet_review_required',
  'review_required',
  'high_risk_condition',
  'cat_weight_loss_risk',
  'not_complete_food',
  'completeness_unknown',
  'raw_diet_risk',
])

const REVIEW_STATUS_CLASS: Record<ReviewStatus, string> = {
  pending: 'border-sky-500/25 bg-sky-500/10 text-sky-text',
  approved: 'border-emerald-500/25 bg-emerald-500/10 text-accent',
  changes_requested: 'border-amber-500/25 bg-amber-500/10 text-warn',
  rejected: 'border-rose-500/25 bg-rose-500/10 text-danger',
}

/** Возраст из `age_years` или даты рождения. */
export function patientAgeYears(patient: Patient): number | null {
  if (patient.age_years !== null) {
    return patient.age_years
  }
  if (!patient.birth_date) {
    return null
  }
  const birth = new Date(patient.birth_date)
  if (Number.isNaN(birth.getTime())) {
    return null
  }
  const now = new Date()
  let years = now.getFullYear() - birth.getFullYear()
  const beforeBirthday =
    now.getMonth() < birth.getMonth() ||
    (now.getMonth() === birth.getMonth() &&
      now.getDate() < birth.getDate())
  if (beforeBirthday) {
    years -= 1
  }
  return years >= 0 ? years : null
}

/** Уникальные коды предупреждений текущего плана. */
export function overviewWarningCodes(plan: FeedingPlan | null): string[] {
  if (!plan) {
    return []
  }
  const codes: string[] = []
  const push = (code: string) => {
    if (!codes.includes(code) && OVERVIEW_WARNINGS.has(code)) {
      codes.push(code)
    }
  }
  if (plan.vet_review_required) {
    push('vet_review_required')
    if (plan.status === 'draft') {
      push('review_required')
    }
  }
  for (const flag of plan.safety_flags) {
    push(flag)
  }
  return codes
}

/** Последнее ревью плана по `created_at`, при равенстве — по `id`. */
export function latestPlanReview(
  reviews: NutritionReview[],
  planId?: number | null,
): NutritionReview | null {
  let latest: NutritionReview | null = null
  let latestTime = -Infinity
  for (const review of reviews) {
    if (
      planId !== undefined &&
      planId !== null &&
      review.plan_id !== null &&
      review.plan_id !== planId
    ) {
      continue
    }
    const parsed = Date.parse(review.created_at)
    const time = Number.isNaN(parsed) ? 0 : parsed
    if (
      latest === null ||
      time > latestTime ||
      (time === latestTime && review.id > latest.id)
    ) {
      latest = review
      latestTime = time
    }
  }
  return latest
}

/** Ключ перевода статуса клинического ревью. */
export function planReviewStatusKey(status: ReviewStatus): string {
  if (status === 'approved') {
    return 'nutrition.review.approved'
  }
  if (status === 'changes_requested') {
    return 'nutrition.review.changesRequested'
  }
  if (status === 'rejected') {
    return 'nutrition.review.rejected'
  }
  return 'nutrition.review.pending'
}

/** Показывать ли кнопку «Отправить на ревью» (без учёта сети). */
export function planReviewSubmittable(
  plan: FeedingPlan,
  review: NutritionReview | null,
): boolean {
  return (
    plan.status === 'draft' &&
    plan.vet_review_required &&
    review?.status !== 'pending' &&
    review?.status !== 'approved'
  )
}

/** Можно ли отправить ветфлаговый черновик на ревью прямо сейчас. */
export function canSubmitPlanReview(
  plan: FeedingPlan,
  review: NutritionReview | null,
  online: boolean,
): boolean {
  return online && planReviewSubmittable(plan, review)
}

/**
 * Доступна ли активация плана.
 *
 * Ветфлаговый черновик активируется только после `approved` последнего ревью;
 * сервер всё равно повторно проверяет gate.
 */
export function canActivatePlan(
  plan: FeedingPlan | null,
  latestReview: NutritionReview | null,
  online: boolean,
): boolean {
  if (!plan || !online || plan.status !== 'draft') {
    return false
  }
  return (
    !plan.vet_review_required || latestReview?.status === 'approved'
  )
}

/** Понятный ключ ошибки отправки плана на ревью (403/409/404). */
export function planReviewErrorKey(error: unknown): string {
  const record =
    typeof error === 'object' && error !== null
      ? (error as { status?: unknown; code?: unknown; detail?: unknown })
      : null
  const status = typeof record?.status === 'number' ? record.status : null
  const code =
    typeof record?.code === 'string'
      ? record.code
      : typeof record?.detail === 'string'
        ? record.detail
        : null
  if (
    status === 403 ||
    code === 'forbidden' ||
    code === 'self_review_forbidden'
  ) {
    return 'nutrition.review.errors.forbidden'
  }
  if (
    status === 409 ||
    code === 'conflict' ||
    code === 'review_not_pending'
  ) {
    return 'nutrition.review.errors.conflict'
  }
  if (status === 404 || code === 'not_found') {
    return 'nutrition.review.errors.notFound'
  }
  return 'nutrition.review.errors.generic'
}

export type PlanReviewSubmitResult =
  | { ok: true; review: NutritionReview }
  | { ok: false; errorKey: string }

/** Отправить план на клиническое ревью и вернуть результат без исключения. */
export async function submitPlanForReview(
  planId: number,
): Promise<PlanReviewSubmitResult> {
  try {
    const review = await submitPlanReview(planId)
    return { ok: true, review }
  } catch (error) {
    return { ok: false, errorKey: planReviewErrorKey(error) }
  }
}

/** Вызвать переход к табу рецептов (вынесено для тестируемости). */
export function openRecipesTab(onOpenRecipes?: () => void): void {
  onOpenRecipes?.()
}

/** Дата клинического ревью в локали интерфейса. */
export function formatReviewDate(iso: string, language: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return '—'
  }
  return date.toLocaleDateString(
    language.startsWith('en') ? 'en-US' : 'ru-RU',
  )
}

export interface PlanReviewSectionProps {
  plan: FeedingPlan
  review: NutritionReview | null
  online: boolean
  submitting?: boolean
  onSubmit?: () => void
  onRefresh?: () => void
}

/**
 * Блок «Клиническое ревью» (U-04): статус, комментарий и дата последнего ревью,
 * явная отправка ветфлагового черновика.
 */
export function PlanReviewSection({
  plan,
  review,
  online,
  submitting = false,
  onSubmit,
  onRefresh,
}: PlanReviewSectionProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const submittable = planReviewSubmittable(plan, review)
  const canSubmit = canSubmitPlanReview(plan, review, online)
  const statusClass = review
    ? REVIEW_STATUS_CLASS[review.status]
    : 'border-line bg-tint text-ink-muted'
  const comment = review?.comment?.trim() || null
  const reviewDate = review ? (review.resolved_at ?? review.created_at) : null

  return (
    <section
      aria-label={t('nutrition.review.title')}
      className="mt-2 rounded-2xl border border-line bg-panel/70 p-4 sm:p-5"
    >
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          {review?.status === 'approved' ? (
            <CheckCircle2 className="h-4 w-4 shrink-0 text-accent" />
          ) : (
            <Clock className="h-4 w-4 shrink-0 text-ink-muted" />
          )}
          <h3 className="text-[12.5px] font-semibold text-ink-strong">
            {t('nutrition.review.title')}
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span
            className={`rounded-full border px-2 py-0.5 text-[9.5px] font-semibold ${statusClass}`}
          >
            {review
              ? t(planReviewStatusKey(review.status))
              : t('nutrition.review.notSubmitted')}
          </span>
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-2.5 text-[10.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <RefreshCw className="h-3 w-3" />
              {t('nutrition.review.refresh')}
            </button>
          )}
        </div>
      </header>

      {!review && plan.vet_review_required && (
        <p className="mt-1.5 text-[11.5px] leading-4 text-ink-muted">
          {t('nutrition.review.awaitingSubmit')}
        </p>
      )}

      {review && (
        <>
          {reviewDate && (
            <p className="mt-1.5 text-[10.5px] text-ink-muted">
              {t('nutrition.review.date', {
                date: formatReviewDate(reviewDate, language),
              })}
            </p>
          )}
          <div className="mt-2 rounded-xl border border-line-soft bg-tint px-3 py-2">
            <p className="text-[10px] uppercase tracking-wide text-ink-muted">
              {t('nutrition.review.comment')}
            </p>
            <p className="mt-1 whitespace-pre-wrap text-[11.5px] leading-4 text-ink-soft">
              {comment ?? t('nutrition.review.noComment')}
            </p>
          </div>
        </>
      )}

      {submittable && onSubmit && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onSubmit}
            disabled={!canSubmit || submitting}
            title={!online ? t('nutrition.offline.body') : undefined}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[11.5px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Send className="h-3.5 w-3.5" />
            )}
            {submitting
              ? t('nutrition.review.submitting')
              : t('nutrition.review.submit')}
          </button>
        </div>
      )}
    </section>
  )
}

export interface ActiveRecipeCardProps {
  recipe: Recipe
  onOpenRecipes?: () => void
}

/**
 * Карточка активного домашнего рациона (U-05).
 *
 * Показывается отдельно от промышленного плана и не смешивается с ним.
 */
export function ActiveRecipeCard({
  recipe,
  onOpenRecipes,
}: ActiveRecipeCardProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const adequacy = recipe.adequacy
  const activationAllowed = adequacy.activation_allowed
  const kcalPerDay =
    recipe.kcal_per_day !== null
      ? formatNutritionNumber(recipe.kcal_per_day, language)
      : t('nutrition.profile.notSet')
  const gramsPerDay =
    recipe.grams_per_day !== null
      ? formatNutritionNumber(recipe.grams_per_day, language)
      : t('nutrition.profile.notSet')

  return (
    <article
      aria-label={t('nutrition.activeRecipe.title')}
      className="rounded-2xl border border-line bg-panel/70 p-4 sm:p-5"
    >
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
            <FileText className="h-4.5 w-4.5" />
          </div>
          <div className="min-w-0">
            <h3 className="text-[14px] font-semibold text-ink-strong">
              {t('nutrition.activeRecipe.title')}
            </h3>
            <p className="break-words text-[11px] text-ink-muted">
              {recipe.name}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded-full border border-line bg-tint px-2 py-0.5 text-[9.5px] font-semibold text-ink-muted">
            {t('nutrition.activeRecipe.kind')}
          </span>
          <span className="rounded-full border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[9.5px] font-semibold text-accent">
            {t(`nutrition.recipes.status.${recipe.status}`)}
          </span>
        </div>
      </header>

      <dl className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <div className="rounded-xl border border-line-soft bg-tint px-3 py-2">
          <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
            {t('nutrition.activeRecipe.kcalPerDay')}
          </dt>
          <dd className="mt-0.5 text-[13px] font-semibold text-ink-strong">
            {kcalPerDay}
          </dd>
        </div>
        <div className="rounded-xl border border-line-soft bg-tint px-3 py-2">
          <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
            {t('nutrition.activeRecipe.gramsPerDay')}
          </dt>
          <dd className="mt-0.5 text-[13px] font-semibold text-ink-strong">
            {gramsPerDay}
          </dd>
        </div>
        <div className="rounded-xl border border-line-soft bg-tint px-3 py-2">
          <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
            {t('nutrition.activeRecipe.mealsPerDay')}
          </dt>
          <dd className="mt-0.5 text-[13px] font-semibold text-ink-strong">
            {recipe.meals_per_day}
          </dd>
        </div>
      </dl>

      <div
        className={`mt-3 rounded-xl border px-3 py-2 text-[11px] leading-4 ${
          activationAllowed
            ? 'border-emerald-500/25 bg-emerald-500/10 text-accent'
            : 'border-amber-500/25 bg-amber-500/10 text-warn'
        }`}
      >
        <p className="flex items-center gap-1.5 font-medium">
          {activationAllowed ? (
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
          ) : (
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          )}
          {activationAllowed
            ? t('nutrition.activeRecipe.activationAllowed')
            : t('nutrition.activeRecipe.activationBlocked')}
        </p>
        {adequacy.nutrient_data_incomplete && (
          <p className="mt-1 text-[10.5px] leading-4 text-warn">
            {t('nutrition.recipes.adequacy.nutrientDataIncomplete')}
          </p>
        )}
      </div>

      {onOpenRecipes && (
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => openRecipesTab(onOpenRecipes)}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
          >
            <FileText className="h-3.5 w-3.5" />
            {t('nutrition.activeRecipe.openRecipes')}
          </button>
        </div>
      )}
    </article>
  )
}

interface Notice {
  variant: WarningVariant
  title: string
  text: string
}

function OverviewSkeleton() {
  return (
    <div className="space-y-4" aria-hidden="true">
      {[0, 1].map((index) => (
        <div
          key={index}
          className="animate-pulse rounded-2xl border border-line bg-panel/60 p-4 sm:p-5"
        >
          <div className="h-3 w-32 rounded bg-tint-3" />
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[0, 1, 2, 3].map((cell) => (
              <div key={cell} className="h-12 rounded-xl bg-tint-2" />
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

/**
 * Экран «Обзор» (NUTRITION_UX_SPEC §2): профиль, текущий план, клиническое
 * ревью, активный домашний рацион, предупреждения и несворачиваемый
 * дисклеймер. Состояния loading/empty/error/offline явные.
 */
export function Overview({
  patient,
  profile,
  plan,
  foods,
  loading,
  error,
  online,
  onRetry,
  onEditProfile,
  onCreatePlan,
  onPlanUpdated,
  onAskChat,
  onOpenRecipes,
  reviews,
  activeRecipe,
}: OverviewProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const [activating, setActivating] = useState(false)
  const [submittingReview, setSubmittingReview] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [loadedReviews, setLoadedReviews] = useState<NutritionReview[]>([])
  const [loadedActiveRecipe, setLoadedActiveRecipe] = useState<Recipe | null>(
    null,
  )
  const [reviewsReloadKey, setReviewsReloadKey] = useState(0)
  const [recipesReloadKey, setRecipesReloadKey] = useState(0)
  const planId = plan?.id ?? null

  useEffect(() => {
    if (reviews !== undefined) {
      return
    }
    if (planId === null) {
      // oxlint-disable-next-line react/set-state-in-effect
      setLoadedReviews([])
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setLoadedReviews([])
    listPlanReviews(planId, controller.signal)
      .then((page) => {
        if (!controller.signal.aborted) {
          setLoadedReviews(page.items ?? [])
        }
      })
      .catch((cause: unknown) => {
        if (!isAbortError(cause) && !controller.signal.aborted) {
          setLoadedReviews([])
        }
      })
    return () => controller.abort()
  }, [planId, reviews, reviewsReloadKey])

  useEffect(() => {
    if (activeRecipe !== undefined) {
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setLoadedActiveRecipe(null)
    listRecipes(patient.id, {
      limit: 50,
      signal: controller.signal,
    })
      .then((page) => {
        if (!controller.signal.aborted) {
          setLoadedActiveRecipe(
            (page.items ?? []).find((recipe) => recipe.is_active) ?? null,
          )
        }
      })
      .catch((cause: unknown) => {
        if (!isAbortError(cause) && !controller.signal.aborted) {
          setLoadedActiveRecipe(null)
        }
      })
    return () => controller.abort()
  }, [patient.id, activeRecipe, recipesReloadKey])

  const effectiveReviews = reviews ?? loadedReviews
  const latestReview = latestPlanReview(effectiveReviews, plan?.id)
  const activeRecipeValue =
    activeRecipe !== undefined ? activeRecipe : loadedActiveRecipe

  const age = patientAgeYears(patient)
  const warnings = overviewWarningCodes(plan)
  const bcs =
    profile?.bcs !== null && profile?.bcs !== undefined
      ? `${profile.bcs} / 9`
      : t('nutrition.profile.notSet')
  const targetWeight =
    profile?.target_weight_kg !== null &&
    profile?.target_weight_kg !== undefined
      ? `${formatNutritionNumber(profile.target_weight_kg, language, 1)} ${t('nutrition.units.kg')}`
      : t('nutrition.profile.notSet')
  const currentFood = foods.find(
    (food) => food.id === profile?.current_food_id,
  )
  const currentFoodLabel = currentFood
    ? [currentFood.brand, currentFood.product_name]
        .filter(Boolean)
        .join(' · ')
    : t('nutrition.profile.currentFoodNone')

  const canActivate = canActivatePlan(plan, latestReview, online)

  function refreshPlanData() {
    setReviewsReloadKey((key) => key + 1)
    setRecipesReloadKey((key) => key + 1)
  }

  async function handleActivate() {
    if (!plan || activating) {
      return
    }
    setActivating(true)
    setNotice(null)
    try {
      const updated = await activatePlan(plan.id)
      onPlanUpdated(updated)
      refreshPlanData()
      setNotice({
        variant: 'info',
        title: t('nutrition.stepResult.activatedTitle'),
        text: t('nutrition.stepResult.activated'),
      })
    } catch (activateError) {
      const key = activationNoticeKey(activateError)
      if (key) {
        setNotice({
          variant: 'warning',
          title: t('nutrition.vetReview.short'),
          text: t(key),
        })
        setReviewsReloadKey((current) => current + 1)
      } else {
        setNotice({
          variant: 'critical',
          title: t('nutrition.stepResult.activationErrorTitle'),
          text: errorMessage(activateError),
        })
      }
    } finally {
      setActivating(false)
    }
  }

  async function handleSubmitReview() {
    if (!plan || submittingReview) {
      return
    }
    setSubmittingReview(true)
    setNotice(null)
    const result = await submitPlanForReview(plan.id)
    setSubmittingReview(false)
    if (result.ok) {
      setLoadedReviews((previous) => [
        result.review,
        ...previous.filter((review) => review.id !== result.review.id),
      ])
      setNotice({
        variant: 'info',
        title: t('nutrition.review.submittedTitle'),
        text: t('nutrition.review.submittedBody'),
      })
    } else {
      setNotice({
        variant: 'warning',
        title: t('nutrition.review.errorTitle'),
        text: t(result.errorKey),
      })
    }
  }

  const fieldClass =
    'rounded-xl border border-line-soft bg-tint px-3 py-2'
  const labelClass =
    'text-[10px] uppercase tracking-wide text-ink-muted'
  const valueClass = 'mt-0.5 text-[13px] font-medium text-ink'

  return (
    <div className="space-y-4">
      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}

      {error && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.errorTitle')}
          text={error}
          action={{ label: t('nutrition.retry'), onClick: onRetry }}
        />
      )}

      {notice && (
        <WarningBanner
          variant={notice.variant}
          title={notice.title}
          text={notice.text}
        />
      )}

      {loading && !profile && !plan ? (
        <OverviewSkeleton />
      ) : (
        <>
          <section
            aria-label={t('nutrition.overview.profileTitle')}
            className="rounded-2xl border border-line bg-panel/70 p-4 sm:p-5"
          >
            <header className="flex flex-wrap items-start justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2.5">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
                  <Scale className="h-4.5 w-4.5" />
                </div>
                <div className="min-w-0">
                  <h2 className="truncate text-[14px] font-semibold text-ink-strong">
                    {t('nutrition.overview.profileTitle')}
                  </h2>
                  <p className="truncate text-[10.5px] text-ink-muted">
                    {patient.name}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onEditProfile}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
              >
                <Pencil className="h-3.5 w-3.5" />
                {t('nutrition.overview.editProfile')}
              </button>
            </header>

            <dl className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
              <div className={fieldClass}>
                <dt className={labelClass}>
                  {t('nutrition.profile.species')}
                </dt>
                <dd className={valueClass}>
                  {t(`patient.${patient.species}`)}
                </dd>
              </div>
              <div className={fieldClass}>
                <dt className={labelClass}>
                  {t('nutrition.profile.breed')}
                </dt>
                <dd className={`${valueClass} break-words`}>
                  {patient.breed || t('nutrition.profile.notSet')}
                </dd>
              </div>
              <div className={fieldClass}>
                <dt className={labelClass}>
                  {t('nutrition.profile.age')}
                </dt>
                <dd className={valueClass}>
                  {age !== null
                    ? t('nutrition.profile.ageValue', { years: age })
                    : t('nutrition.profile.notSet')}
                </dd>
              </div>
              <div className={fieldClass}>
                <dt className={labelClass}>
                  {t('nutrition.profile.weight')}
                </dt>
                <dd className={valueClass}>
                  {patient.weight !== null
                    ? `${formatNutritionNumber(patient.weight, language, 1)} ${t('nutrition.units.kg')}`
                    : t('nutrition.profile.notSet')}
                </dd>
              </div>
              <div className={fieldClass}>
                <dt className={labelClass}>{t('nutrition.profile.bcs')}</dt>
                <dd className={valueClass}>{bcs}</dd>
              </div>
              <div className={fieldClass}>
                <dt className={labelClass}>
                  {t('nutrition.profile.targetWeight')}
                </dt>
                <dd className={valueClass}>{targetWeight}</dd>
              </div>
              <div className={`${fieldClass} col-span-2 sm:col-span-3`}>
                <dt className={labelClass}>
                  {t('nutrition.profile.currentFood')}
                </dt>
                <dd className={`${valueClass} break-words`}>
                  {currentFoodLabel}
                </dd>
              </div>
            </dl>

            {!profile && (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed border-line px-3 py-2.5">
                <p className="min-w-0 text-[11px] leading-4 text-ink-muted">
                  {t('nutrition.overview.noProfile')}
                </p>
                <button
                  type="button"
                  onClick={onEditProfile}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3 text-[11.5px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {t('nutrition.overview.fillProfile')}
                </button>
              </div>
            )}
          </section>

          {warnings.length > 0 && (
            <section aria-label={t('nutrition.overview.warningsTitle')} className="space-y-2">
              {warnings.map((code) => (
                <WarningBanner
                  key={code}
                  variant={
                    code === 'vet_review_required' ||
                    code === 'review_required' ||
                    code === 'high_risk_condition'
                      ? 'critical'
                      : 'warning'
                  }
                  title={t(`nutrition.warnings.${code}`, {
                    defaultValue: code,
                  })}
                  text={t('nutrition.overview.warningHint')}
                  action={
                    onAskChat && code === 'vet_review_required'
                      ? {
                          label: t('nutrition.vetReview.cta'),
                          onClick: () =>
                            onAskChat(t('nutrition.vetReview.body')),
                        }
                      : undefined
                  }
                />
              ))}
            </section>
          )}

          <section aria-label={t('nutrition.overview.currentPlan')}>
            <div className="mb-2 flex items-center justify-between gap-2">
              <h2 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-ink-muted">
                {t('nutrition.overview.currentPlan')}
              </h2>
              {plan && (
                <span className="text-[10px] text-ink-faint">
                  {t('nutrition.overview.created', {
                    date: new Date(plan.created_at).toLocaleDateString(
                      language.startsWith('en') ? 'en-US' : 'ru-RU',
                    ),
                  })}
                </span>
              )}
            </div>

            {plan ? (
              <>
                <PlanCard
                  plan={plan}
                  foods={foods}
                  onActivate={() => {
                    void handleActivate()
                  }}
                  activating={activating}
                  canActivate={canActivate}
                  activateHint={
                    !online
                      ? t('nutrition.offline.body')
                      : plan.vet_review_required &&
                          latestReview?.status !== 'approved'
                        ? t('nutrition.review.activationBlockedHint')
                        : t('nutrition.vetReview.title')
                  }
                  onAskChat={
                    onAskChat
                      ? () => onAskChat(t('nutrition.wizard.askChatPrompt'))
                      : undefined
                  }
                />
                {(plan.vet_review_required || latestReview) && (
                  <PlanReviewSection
                    plan={plan}
                    review={latestReview}
                    online={online}
                    submitting={submittingReview}
                    onSubmit={() => {
                      void handleSubmitReview()
                    }}
                    onRefresh={refreshPlanData}
                  />
                )}
                <button
                  type="button"
                  onClick={onCreatePlan}
                  className="mt-2 inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                >
                  <Plus className="h-3.5 w-3.5" />
                  {t('nutrition.overview.createPlan')}
                </button>
              </>
            ) : (
              <div className="rounded-2xl border border-dashed border-line px-4 py-6 text-center">
                <div className="mx-auto flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/10 text-accent">
                  <AlertTriangle className="h-5 w-5" />
                </div>
                <h3 className="mt-2 text-[13px] font-semibold text-ink">
                  {t('nutrition.overview.noPlanTitle')}
                </h3>
                <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
                  {t('nutrition.overview.noPlanBody')}
                </p>
                <button
                  type="button"
                  onClick={onCreatePlan}
                  className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
                >
                  <Plus className="h-4 w-4" />
                  {t('nutrition.overview.createPlan')}
                </button>
              </div>
            )}
          </section>

          {activeRecipeValue && (
            <section aria-label={t('nutrition.activeRecipe.title')}>
              {plan && (
                <p className="mb-2 text-[10.5px] leading-4 text-ink-muted">
                  {t('nutrition.overview.bothDiets')}
                </p>
              )}
              <ActiveRecipeCard
                recipe={activeRecipeValue}
                onOpenRecipes={onOpenRecipes}
              />
            </section>
          )}
        </>
      )}

      {loading && (
        <div role="status" aria-live="polite" className="flex justify-center">
          <Loader2 className="h-4 w-4 animate-spin text-ink-muted" />
          <span className="sr-only">{t('nutrition.loading')}</span>
        </div>
      )}

      <p className="flex items-start gap-2 rounded-xl border border-line-soft bg-tint px-3 py-2.5 text-[11px] leading-4 text-ink-muted">
        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn-icon" />
        <span>{t('nutrition.disclaimer')}</span>
      </p>

      <div className="flex justify-center">
        <button
          type="button"
          onClick={onRetry}
          disabled={loading}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
          {t('nutrition.retry')}
        </button>
      </div>
    </div>
  )
}
