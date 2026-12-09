import { useState } from 'react'
/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import {
  AlertTriangle,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Scale,
  Sparkles,
} from 'lucide-react'
import type { Patient } from '../../types'
import { activatePlan, submitPlanReview } from '../../lib/nutrition'
import { errorMessage } from '../../lib/utils'
import type { FeedingPlan, Food, NutritionProfile } from './types'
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
 * Экран «Обзор» (NUTRITION_UX_SPEC §2): профиль, текущий план, предупреждения
 * и несворачиваемый дисклеймер. Состояния loading/empty/error/offline явные.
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
}: OverviewProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const [activating, setActivating] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)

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

  const canActivate =
    plan !== null &&
    plan.status === 'draft' &&
    !plan.vet_review_required &&
    online

  async function handleActivate() {
    if (!plan || activating) {
      return
    }
    setActivating(true)
    setNotice(null)
    try {
      const updated = await activatePlan(plan.id)
      onPlanUpdated(updated)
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
        void submitPlanReview(plan.id).catch(() => undefined)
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
          <section className="rounded-2xl border border-line bg-panel/70 p-4 sm:p-5">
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

          <section>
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
                      : t('nutrition.vetReview.title')
                  }
                  onAskChat={
                    onAskChat
                      ? () => onAskChat(t('nutrition.wizard.askChatPrompt'))
                      : undefined
                  }
                />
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
        </>
      )}

      {loading && <Loader2 className="mx-auto h-4 w-4 animate-spin text-ink-muted" />}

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
