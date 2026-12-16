/* oxlint-disable react/only-export-components */
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Loader2, MessageCircle, Save, Sparkles, Utensils } from 'lucide-react'
import type { Patient } from '../../types'
import { activatePlan, submitPlanReview } from '../../lib/nutrition'
import { errorMessage } from '../../lib/utils'
import type {
  EnergyPreview,
  FeedingPlan,
  Food,
} from './types'
import {
  formatNutritionNumber,
  formatNutritionRange,
  PlanCard,
} from './PlanCard'
import { WarningBanner } from './WarningBanner'
import type { WarningVariant } from './WarningBanner'
import type { WizardForm } from './PlanWizard'

export interface PlanStepResultProps {
  patient: Patient
  form: WizardForm
  foods: Food[]
  preview: EnergyPreview | null
  previewLoading: boolean
  previewError: string | null
  creating: boolean
  createError: string | null
  createErrorCode: string | null
  result: FeedingPlan | null
  online: boolean
  onFoodChange: (foodId: number | null) => void
  onCreate: () => void
  onResultUpdated: (plan: FeedingPlan) => void
  onAskChat?: (prompt: string) => void
}

/** Машиночитаемый код ошибки API питания (duck-typing для тестов). */
export function nutritionErrorCode(error: unknown): string | null {
  if (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof (error as { code?: unknown }).code === 'string'
  ) {
    return (error as { code: string }).code
  }
  return null
}

/** Ключ перевода для ошибки создания плана. */
export function planErrorKey(error: unknown): string {
  const code = nutritionErrorCode(error)
  if (code === 'missing_calories') {
    return 'nutrition.stepResult.missingCalories'
  }
  if (code === 'patient_weight_required') {
    return 'nutrition.errors.patientWeightRequired'
  }
  if (code === 'species_mismatch') {
    return 'nutrition.warnings.species_mismatch'
  }
  if (code === 'network_error') {
    return 'nutrition.errors.network'
  }
  if (code === 'not_found') {
    return 'nutrition.errors.notFound'
  }
  return 'nutrition.wizard.createError'
}

/**
 * Ключ сообщения после неудачной активации.
 *
 * `409 review_required` — не ошибка ввода: план нужно отправить на ревью.
 */
export function activationNoticeKey(error: unknown): string | null {
  const code = nutritionErrorCode(error)
  if (code === 'review_required') {
    return 'nutrition.stepResult.reviewRequired'
  }
  return null
}

interface Notice {
  variant: WarningVariant
  title: string
  text: string
}

/** Шаг 3 мастера: расчёт энергии, выбор корма и готовый план. */
export function PlanStepResult({
  patient,
  form,
  foods,
  preview,
  previewLoading,
  previewError,
  creating,
  createError,
  createErrorCode,
  result,
  online,
  onFoodChange,
  onCreate,
  onResultUpdated,
  onAskChat,
}: PlanStepResultProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const [activating, setActivating] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)

  const speciesFoods = foods.filter(
    (food) => food.species === 'both' || food.species === patient.species,
  )
  const selectedFood = speciesFoods.find((food) => food.id === form.foodId)

  async function handleActivate() {
    if (!result || activating || !online) {
      return
    }
    setActivating(true)
    setNotice(null)
    try {
      const updated = await activatePlan(result.id)
      onResultUpdated(updated)
      setNotice({
        variant: 'info',
        title: t('nutrition.stepResult.activatedTitle'),
        text: t('nutrition.stepResult.activated'),
      })
    } catch (error) {
      const key = activationNoticeKey(error)
      if (key) {
        setNotice({
          variant: 'warning',
          title: t('nutrition.vetReview.short'),
          text: t(key),
        })
        // План требует ревью — отправляем заявку, повторная отправка идемпотентна.
        void submitPlanReview(result.id).catch(() => undefined)
      } else {
        setNotice({
          variant: 'critical',
          title: t('nutrition.stepResult.activationErrorTitle'),
          text: t('nutrition.wizard.createError', {
            error: errorMessage(error),
          }),
        })
      }
    } finally {
      setActivating(false)
    }
  }

  return (
    <section aria-labelledby="nutrition-step-result-title">
      <div className="mb-4 flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
          <Sparkles className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h2
            id="nutrition-step-result-title"
            className="text-[15px] font-semibold text-ink-strong"
          >
            {t('nutrition.stepResult.title')}
          </h2>
          <p className="mt-0.5 text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.stepResult.subtitle')}
          </p>
        </div>
      </div>

      {notice && (
        <div className="mb-4">
          <WarningBanner
            variant={notice.variant}
            title={notice.title}
            text={notice.text}
          />
        </div>
      )}

      {result ? (
        <>
          <PlanCard
            plan={result}
            foods={foods}
            onActivate={() => {
              void handleActivate()
            }}
            activating={activating}
            canActivate={
              result.status === 'draft' &&
              !result.vet_review_required &&
              online
            }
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

          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              disabled
              title={t('nutrition.wizard.savedHint')}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 opacity-60"
            >
              <Save className="h-3.5 w-3.5" />
              {t('nutrition.wizard.save')}
            </button>
            <span className="inline-flex min-h-11 items-center text-[10.5px] text-ink-muted">
              {t('nutrition.wizard.savedHint')}
            </span>
          </div>
        </>
      ) : (
        <>
          <div className="rounded-2xl border border-line bg-panel/70 p-4 sm:p-5">
            <h3 className="text-[13px] font-semibold text-ink-strong">
              {t('nutrition.stepResult.previewTitle')}
            </h3>

            {previewLoading ? (
              <div
                role="status"
                aria-live="polite"
                className="mt-3 flex items-center gap-2 text-[11.5px] text-ink-muted"
              >
                <Loader2 className="h-4 w-4 animate-spin" />
                {t('nutrition.wizard.previewing')}
              </div>
            ) : previewError ? (
              <p
                role="alert"
                className="mt-3 rounded-xl border border-rose-500/20 bg-rose-500/[0.07] px-3 py-2 text-[11.5px] leading-4 text-danger"
              >
                {previewError}
              </p>
            ) : preview ? (
              <dl className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
                <div className="rounded-xl border border-line-soft bg-tint px-3 py-2">
                  <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
                    {t('nutrition.plan.rer')}
                  </dt>
                  <dd className="mt-0.5 text-[14px] font-semibold text-ink-strong">
                    {formatNutritionNumber(preview.rer_kcal, language)}{' '}
                    <span className="text-[10px] font-normal text-ink-muted">
                      {t('nutrition.units.kcal')}
                    </span>
                  </dd>
                </div>
                <div className="rounded-xl border border-line-soft bg-tint px-3 py-2">
                  <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
                    {t('nutrition.plan.mer')}
                  </dt>
                  <dd className="mt-0.5 text-[14px] font-semibold text-ink-strong">
                    {formatNutritionRange(
                      preview.kcal_min,
                      preview.kcal_max,
                      language,
                    )}{' '}
                    <span className="text-[10px] font-normal text-ink-muted">
                      {t('nutrition.plan.kcalPerDay')}
                    </span>
                  </dd>
                </div>
                <div className="col-span-2 rounded-xl border border-line-soft bg-tint px-3 py-2 sm:col-span-1">
                  <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
                    {t('nutrition.plan.water')}
                  </dt>
                  <dd className="mt-0.5 text-[14px] font-semibold text-ink-strong">
                    {formatNutritionRange(
                      preview.water_ml_min,
                      preview.water_ml_max,
                      language,
                    )}{' '}
                    <span className="text-[10px] font-normal text-ink-muted">
                      {t('nutrition.units.ml')}/{t('nutrition.units.perDay')}
                    </span>
                  </dd>
                </div>
              </dl>
            ) : null}
          </div>

          <div className="mt-4 rounded-2xl border border-line bg-panel/70 p-4 sm:p-5">
            <h3 className="text-[13px] font-semibold text-ink-strong">
              {t('nutrition.stepResult.chooseFood')}
            </h3>
            <p className="mt-0.5 text-[10.5px] leading-4 text-ink-muted">
              {t('nutrition.stepResult.chooseFoodHint')}
            </p>

            {speciesFoods.length === 0 ? (
              <p className="mt-3 rounded-xl border border-dashed border-line px-3 py-3 text-[11.5px] leading-4 text-ink-muted">
                {t('nutrition.stepResult.noFoods')}
              </p>
            ) : (
              <label htmlFor="nutrition-result-food" className="mt-3 block">
                <span className="text-[11px] font-medium uppercase tracking-wide text-ink-muted">
                  {t('nutrition.plan.foodLabel')}
                </span>
                <select
                  id="nutrition-result-food"
                  value={form.foodId ?? ''}
                  onChange={(event) =>
                    onFoodChange(
                      event.target.value ? Number(event.target.value) : null,
                    )
                  }
                  className="mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[13px] text-ink outline-none transition-colors focus:border-emerald-500/40 focus:bg-tint-2"
                >
                  <option value="">
                    {t('nutrition.stepResult.chooseFoodPlaceholder')}
                  </option>
                  {speciesFoods.map((food) => (
                    <option key={food.id} value={food.id}>
                      {[food.brand, food.product_name]
                        .filter(Boolean)
                        .join(' · ')}
                      {food.kcal_me_per_kg
                        ? ` — ${formatNutritionNumber(food.kcal_me_per_kg, language)} ${t('nutrition.units.kcal')}/${t('nutrition.units.kg')}`
                        : ` — ${t('nutrition.stepResult.noCalories')}`}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {selectedFood && !selectedFood.kcal_me_per_kg && (
              <p className="mt-2 rounded-lg border border-amber-500/20 bg-amber-500/[0.06] px-3 py-2 text-[10.5px] leading-4 text-warn">
                {t('nutrition.stepResult.noCaloriesHint')}
              </p>
            )}

            {createError && (
              <div className="mt-3">
                <WarningBanner
                  variant="critical"
                  title={
                    createErrorCode === 'missing_calories'
                      ? t('nutrition.stepResult.missingCaloriesTitle')
                      : t('nutrition.wizard.createErrorTitle')
                  }
                  text={createError}
                />
              </div>
            )}

            <div className="mt-4 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={onCreate}
                disabled={
                  creating || form.foodId === null || !online
                }
                className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {creating ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Utensils className="h-3.5 w-3.5" />
                )}
                {creating
                  ? t('nutrition.stepResult.creating')
                  : t('nutrition.stepResult.create')}
              </button>

              {onAskChat && (
                <button
                  type="button"
                  onClick={() =>
                    onAskChat(t('nutrition.wizard.askChatPrompt'))
                  }
                  className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
                >
                  <MessageCircle className="h-3.5 w-3.5" />
                  {t('nutrition.overview.askChat')}
                </button>
              )}
            </div>
          </div>
        </>
      )}

      <p className="mt-4 text-[11px] leading-4 text-ink-muted">
        {t('nutrition.disclaimer')}
      </p>
    </section>
  )
}
