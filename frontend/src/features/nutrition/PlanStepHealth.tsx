/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import { HeartPulse, ShieldAlert } from 'lucide-react'
import { WarningBanner } from './WarningBanner'
import type { WizardForm } from './PlanWizard'

/** Коды состояний из справочника домена (requirements._CONDITION_CODES). */
export const CONDITION_CODES = [
  'ckd',
  'diabetes',
  'obesity',
  'pancreatitis',
  'food_allergy',
  'gi',
  'urolithiasis',
  'heart',
  'liver',
  'hypothyroidism',
  'epilepsy',
  'pregnancy',
  'lactation',
  'growth',
] as const

export interface PlanStepHealthProps {
  form: WizardForm
  errors: string[]
  onChange: (patch: Partial<WizardForm>) => void
}

const TEXTAREA_CLASS =
  'mt-1 w-full resize-y rounded-xl border border-line bg-tint px-3 py-2 text-[13px] leading-5 text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40 focus:bg-tint-2'
const LABEL_CLASS =
  'text-[11px] font-medium uppercase tracking-wide text-ink-muted'

/** Шаг 2 мастера: состояния здоровья, аллергии и согласие с ветконтролем. */
export function PlanStepHealth({
  form,
  errors,
  onChange,
}: PlanStepHealthProps) {
  const { t } = useTranslation()
  const hasConditions = form.conditions.length > 0

  function toggleCondition(code: string) {
    const next = form.conditions.includes(code)
      ? form.conditions.filter((item) => item !== code)
      : [...form.conditions, code]
    onChange({
      conditions: next,
      ...(next.length === 0 ? { acknowledge: false } : {}),
    })
  }

  return (
    <section aria-labelledby="nutrition-step-health-title">
      <div className="mb-4 flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
          <HeartPulse className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h2
            id="nutrition-step-health-title"
            className="text-[15px] font-semibold text-ink-strong"
          >
            {t('nutrition.stepHealth.title')}
          </h2>
          <p className="mt-0.5 text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.stepHealth.subtitle')}
          </p>
        </div>
      </div>

      <div>
        <span className={LABEL_CLASS}>
          {t('nutrition.conditions.title')}
        </span>
        <div
          role="group"
          aria-label={t('nutrition.conditions.title')}
          className="mt-1.5 flex flex-wrap gap-2"
        >
          {CONDITION_CODES.map((code) => {
            const selected = form.conditions.includes(code)
            return (
              <button
                key={code}
                type="button"
                aria-pressed={selected}
                onClick={() => toggleCondition(code)}
                className={`inline-flex min-h-11 items-center rounded-full border px-3 text-[12px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500 ${
                  selected
                    ? 'border-emerald-500/50 bg-emerald-500/15 text-accent-strong'
                    : 'border-line bg-tint text-ink-soft hover:bg-hover'
                }`}
              >
                {t(`nutrition.conditions.${code}`)}
              </button>
            )
          })}
        </div>
        {hasConditions && (
          <p className="mt-1.5 flex items-center gap-1.5 text-[10.5px] text-warn">
            <ShieldAlert className="h-3 w-3" />
            {t('nutrition.stepHealth.selectedCount', {
              count: form.conditions.length,
            })}
          </p>
        )}
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <label htmlFor="nutrition-health-allergies" className="block">
          <span className={LABEL_CLASS}>
            {t('nutrition.stepHealth.allergies')}
          </span>
          <textarea
            id="nutrition-health-allergies"
            rows={2}
            value={form.allergies}
            onChange={(event) => onChange({ allergies: event.target.value })}
            className={TEXTAREA_CLASS}
            placeholder={t('nutrition.stepHealth.allergiesHint')}
            maxLength={2000}
          />
        </label>
        <label htmlFor="nutrition-health-notes" className="block">
          <span className={LABEL_CLASS}>
            {t('nutrition.stepHealth.notes')}
          </span>
          <textarea
            id="nutrition-health-notes"
            rows={2}
            value={form.notes}
            onChange={(event) => onChange({ notes: event.target.value })}
            className={TEXTAREA_CLASS}
            placeholder={t('nutrition.stepHealth.notesHint')}
            maxLength={2000}
          />
        </label>
      </div>

      <div className="mt-4">
        <WarningBanner
          variant="critical"
          title={t('nutrition.vetReview.title')}
          text={t('nutrition.vetReview.body')}
        />
      </div>

      {hasConditions && (
        <label
          htmlFor="nutrition-health-acknowledge"
          className="mt-3 flex min-h-11 cursor-pointer items-start gap-2.5 rounded-xl border border-amber-500/25 bg-amber-500/[0.07] px-3 py-2.5 text-[11.5px] leading-4 text-ink"
        >
          <input
            id="nutrition-health-acknowledge"
            type="checkbox"
            checked={form.acknowledge}
            aria-invalid={errors.includes('nutrition.stepHealth.ackRequired')}
            aria-describedby={
              errors.length > 0 ? 'nutrition-step-health-errors' : undefined
            }
            onChange={(event) =>
              onChange({ acknowledge: event.target.checked })
            }
            className="mt-0.5 h-4 w-4 shrink-0 accent-amber-500"
          />
          <span>{t('nutrition.stepHealth.ack')}</span>
        </label>
      )}

      {errors.length > 0 && (
        <ul
          id="nutrition-step-health-errors"
          role="alert"
          className="mt-4 space-y-1 rounded-xl border border-rose-500/20 bg-rose-500/[0.07] px-3 py-2 text-[11.5px] leading-4 text-danger"
        >
          {errors.map((key) => (
            <li key={key}>{t(key)}</li>
          ))}
        </ul>
      )}
    </section>
  )
}
