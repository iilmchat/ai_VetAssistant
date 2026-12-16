/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import {
  CheckCircle2,
  Download,
  Loader2,
  MessageCircle,
  Play,
  Utensils,
} from 'lucide-react'
import type { Food, FeedingPlan, PlanStatus } from './types'

/** Функция перевода, совместимая с `i18next`. */
export type Translate = (
  key: string,
  options?: Record<string, unknown>,
) => string

export interface PlanCardProps {
  plan: FeedingPlan
  foods?: Food[]
  onActivate?: () => void
  activating?: boolean
  canActivate?: boolean
  activateHint?: string
  onAskChat?: () => void
  /** Показывать кнопки активации/скачивания. */
  showActions?: boolean
}

const STATUS_CLASS: Record<PlanStatus, string> = {
  draft: 'border-amber-500/25 bg-amber-500/10 text-warn',
  active: 'border-emerald-500/25 bg-emerald-500/10 text-accent',
  archived: 'border-line bg-tint text-ink-muted',
}

function localeFor(language: string): string {
  return language.startsWith('en') ? 'en-US' : 'ru-RU'
}

/** Число в локали интерфейса (Intl.NumberFormat). */
export function formatNutritionNumber(
  value: number,
  language: string,
  digits = 0,
): string {
  return new Intl.NumberFormat(localeFor(language), {
    maximumFractionDigits: digits,
    minimumFractionDigits: 0,
  }).format(value)
}

/** Диапазон «min–max» с единицей измерения. */
export function formatNutritionRange(
  min: number,
  max: number,
  language: string,
  digits = 0,
): string {
  const left = formatNutritionNumber(min, language, digits)
  const right = formatNutritionNumber(max, language, digits)
  return left === right ? left : `${left}–${right}`
}

export function planStatusKey(status: PlanStatus): string {
  if (status === 'active') {
    return 'nutrition.plan.statusActive'
  }
  if (status === 'archived') {
    return 'nutrition.plan.statusArchived'
  }
  return 'nutrition.plan.statusDraft'
}

/** Название корма или запасной «Корм #id». */
export function planFoodLabel(
  foodId: number,
  foods: Food[] | undefined,
  fallbackPrefix = '#',
): string {
  const food = foods?.find((item) => item.id === foodId)
  if (!food) {
    return `${fallbackPrefix}${foodId}`
  }
  return [food.brand, food.product_name].filter(Boolean).join(' · ')
}

/**
 * Диапазон суточной порции в граммах.
 *
 * API хранит одну порцию в `grams_per_day`, но целевые ккал заданы диапазоном.
 * Пересчитываем граммы пропорционально ккал/день позиции.
 */
export function planGramsRange(
  plan: FeedingPlan,
): [number, number] | null {
  const item = plan.items[0]
  if (!item || item.kcal_per_day <= 0 || item.grams_per_day <= 0) {
    return null
  }
  const gramsPerKcal = item.grams_per_day / item.kcal_per_day
  return [plan.kcal_target_min * gramsPerKcal, plan.kcal_target_max * gramsPerKcal]
}

/** Собрать Markdown-отчёт по плану для скачивания врачом. */
export function buildPlanMarkdown(
  plan: FeedingPlan,
  t: Translate,
  language: string,
  foods?: Food[],
): string {
  const lines: string[] = [`# ${t('nutrition.plan.title')}`, '']
  lines.push(
    `- ${t('nutrition.plan.status')}: ${t(planStatusKey(plan.status))}`,
    `- ${t('nutrition.plan.versionValue', { version: plan.version })}`,
    `- ${t('nutrition.plan.rer')}: ${formatNutritionNumber(plan.rer_kcal, language)} ${t('nutrition.units.kcal')}`,
    `- ${t('nutrition.plan.mer')}: ${formatNutritionRange(plan.kcal_target_min, plan.kcal_target_max, language)} ${t('nutrition.plan.kcalPerDay')}`,
    `- ${t('nutrition.plan.water')}: ${formatNutritionRange(plan.water_ml_min, plan.water_ml_max, language)} ${t('nutrition.units.ml')}/${t('nutrition.units.perDay')}`,
  )

  const grams = planGramsRange(plan)
  if (grams) {
    lines.push(
      `- ${t('nutrition.plan.portion')}: ${formatNutritionRange(grams[0], grams[1], language)} ${t('nutrition.units.gram')}/${t('nutrition.units.perDay')}`,
    )
  }

  lines.push('', `## ${t('nutrition.plan.foodLabel')}`, '')
  for (const item of plan.items) {
    lines.push(
      `- ${planFoodLabel(item.food_id, foods)} — ${formatNutritionNumber(item.grams_per_day, language)} ${t('nutrition.units.gram')}, ${item.meals_per_day} × ${t('nutrition.units.perDay')}`,
    )
    if (item.schedule.length > 0) {
      lines.push(`  - ${item.schedule.join(' · ')}`)
    }
  }

  if (plan.safety_flags.length > 0) {
    lines.push('', `## ${t('nutrition.plan.flags')}`, '')
    for (const flag of plan.safety_flags) {
      lines.push(
        `- ${t(`nutrition.warnings.${flag}`, { defaultValue: flag })}`,
      )
    }
  }

  if (plan.sources.length > 0) {
    lines.push('', `## ${t('nutrition.plan.sources')}`, '')
    for (const source of plan.sources) {
      lines.push(`- ${source}`)
    }
  }

  lines.push('', `> ${t('nutrition.disclaimer')}`)
  return `${lines.join('\n')}\n`
}

/** Скачать план как Markdown (вне браузера — no-op). */
export function downloadPlanMarkdown(
  plan: FeedingPlan,
  t: Translate,
  language: string,
  foods?: Food[],
): void {
  if (typeof document === 'undefined') {
    return
  }
  const content = buildPlanMarkdown(plan, t, language, foods)
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `vetassistant-nutrition-plan-${plan.id}.md`
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

/**
 * Карточка плана кормления (NUTRITION_UX_SPEC §2.1, §3).
 *
 * Показывает RER/MER, воду, корм, граммы, график, статус, флаги, источники и
 * несворачиваемый дисклеймер. Кнопка активации недоступна для плана, который
 * требует клинического ревью.
 */
export function PlanCard({
  plan,
  foods,
  onActivate,
  activating = false,
  canActivate,
  activateHint,
  onAskChat,
  showActions = true,
}: PlanCardProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const grams = planGramsRange(plan)
  const totalGrams = Math.max(
    plan.items.reduce((sum, current) => sum + current.grams_per_day, 0),
    1,
  )
  const activatable =
    canActivate ?? (plan.status === 'draft' && !plan.vet_review_required)

  return (
    <article
      aria-label={t('nutrition.plan.title')}
      className="rounded-2xl border border-line bg-panel/70 p-4 sm:p-5"
    >
      <header className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-[14px] font-semibold text-ink-strong">
            {t('nutrition.plan.title')}
          </h3>
          <p className="mt-0.5 text-[10.5px] text-ink-muted">
            {t('nutrition.plan.versionValue', { version: plan.version })}
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          {plan.vet_review_required && (
            <span className="rounded-full border border-rose-500/25 bg-rose-500/10 px-2 py-0.5 text-[9.5px] font-semibold text-danger">
              {t('nutrition.vetReview.short')}
            </span>
          )}
          <span
            className={`rounded-full border px-2 py-0.5 text-[9.5px] font-semibold ${STATUS_CLASS[plan.status]}`}
          >
            {t(planStatusKey(plan.status))}
          </span>
        </div>
      </header>

      <dl className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <div className="rounded-xl border border-line-soft bg-tint px-3 py-2">
          <dt className="text-[10px] uppercase tracking-wide text-ink-muted">
            {t('nutrition.plan.rer')}
          </dt>
          <dd className="mt-0.5 text-[14px] font-semibold text-ink-strong">
            {formatNutritionNumber(plan.rer_kcal, language)}{' '}
            <span className="text-[10.5px] font-normal text-ink-muted">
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
              plan.kcal_target_min,
              plan.kcal_target_max,
              language,
            )}{' '}
            <span className="text-[10.5px] font-normal text-ink-muted">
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
              plan.water_ml_min,
              plan.water_ml_max,
              language,
            )}{' '}
            <span className="text-[10.5px] font-normal text-ink-muted">
              {t('nutrition.units.ml')}/{t('nutrition.units.perDay')}
            </span>
          </dd>
        </div>
      </dl>

      {plan.items.length > 0 ? (
        <div className="mt-4 space-y-2">
          {plan.items.map((item) => {
            const share = item.grams_per_day / totalGrams
            const itemGrams = grams
              ? formatNutritionRange(
                  grams[0] * share,
                  grams[1] * share,
                  language,
                )
              : formatNutritionNumber(item.grams_per_day, language)
            return (
              <div
                key={item.id}
                className="rounded-xl border border-line-soft bg-tint px-3 py-2.5"
              >
                <div className="flex items-start gap-2">
                  <Utensils className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent-icon" />
                  <div className="min-w-0 flex-1">
                    <p className="break-words text-[12.5px] font-medium text-ink">
                      {planFoodLabel(item.food_id, foods)}
                    </p>
                    <p className="mt-0.5 text-[11px] text-ink-soft">
                      {itemGrams} {t('nutrition.units.gram')}/
                      {t('nutrition.units.perDay')} ·{' '}
                      {t('nutrition.plan.mealsValue', {
                        count: item.meals_per_day,
                      })}
                    </p>
                    {item.schedule.length > 0 && (
                      <p className="mt-1 font-mono text-[10.5px] text-ink-muted">
                        {item.schedule.join(' · ')}
                      </p>
                    )}
                    {item.notes && (
                      <p className="mt-1 text-[10.5px] leading-4 text-ink-muted">
                        {item.notes}
                      </p>
                    )}
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      ) : (
        <p className="mt-4 text-[11.5px] text-ink-muted">
          {t('nutrition.plan.noItems')}
        </p>
      )}

      {plan.safety_flags.length > 0 && (
        <section className="mt-4">
          <h4 className="text-[10px] font-semibold uppercase tracking-wide text-ink-muted">
            {t('nutrition.plan.flags')}
          </h4>
          <ul className="mt-1.5 space-y-1">
            {plan.safety_flags.map((flag) => (
              <li
                key={flag}
                className="flex items-start gap-1.5 text-[11px] leading-4 text-warn"
              >
                <span aria-hidden="true">⚠</span>
                <span className="min-w-0">
                  {t(`nutrition.warnings.${flag}`, { defaultValue: flag })}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {plan.sources.length > 0 && (
        <section className="mt-4">
          <h4 className="text-[10px] font-semibold uppercase tracking-wide text-ink-muted">
            {t('nutrition.plan.sources')}
          </h4>
          <ul className="mt-1 list-inside list-disc text-[10.5px] leading-4 text-ink-muted">
            {plan.sources.map((source) => (
              <li key={source}>{source}</li>
            ))}
          </ul>
        </section>
      )}

      <p className="mt-3 text-[11px] leading-4 text-ink-soft">
        {plan.explanation}
      </p>

      {showActions && (
        <div className="mt-4 flex flex-wrap gap-2">
          {onActivate && (
            <button
              type="button"
              onClick={onActivate}
              disabled={!activatable || activating}
              title={!activatable ? activateHint : undefined}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {activating ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5" />
              )}
              {activating
                ? t('nutrition.overview.activating')
                : t('nutrition.plan.activate')}
            </button>
          )}

          <button
            type="button"
            onClick={() =>
              downloadPlanMarkdown(plan, t as unknown as Translate, language, foods)
            }
            className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
          >
            <Download className="h-3.5 w-3.5" />
            {t('nutrition.plan.download')}
          </button>

          {onAskChat && (
            <button
              type="button"
              onClick={onAskChat}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <MessageCircle className="h-3.5 w-3.5" />
              {t('nutrition.overview.askChat')}
            </button>
          )}

          {plan.status === 'active' && (
            <span className="inline-flex min-h-11 items-center gap-1.5 text-[11.5px] font-medium text-accent">
              <CheckCircle2 className="h-4 w-4" />
              {t('nutrition.overview.activated')}
            </span>
          )}
        </div>
      )}
    </article>
  )
}
