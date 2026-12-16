/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import { PawPrint, Target } from 'lucide-react'
import type { Patient } from '../../types'
import type {
  ActivityLevel,
  DietType,
  Food,
} from './types'
import { BcsScale } from './BcsScale'
import { formatNutritionNumber } from './PlanCard'
import type { WizardForm } from './PlanWizard'

export const ACTIVITY_LEVELS: ActivityLevel[] = [
  'low',
  'moderate',
  'high',
  'working',
]

export const GOALS = ['maintain', 'lose', 'gain'] as const
export type Goal = (typeof GOALS)[number]

export const DIET_TYPES: DietType[] = [
  'commercial',
  'mixed',
  'home_cooked',
  'raw',
  'unknown',
]

export interface PlanStepProfileProps {
  patient: Patient
  form: WizardForm
  foods: Food[]
  errors: string[]
  onChange: (patch: Partial<WizardForm>) => void
}

const INPUT_CLASS =
  'mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[13px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40 focus:bg-tint-2'
const LABEL_CLASS =
  'text-[11px] font-medium uppercase tracking-wide text-ink-muted'

function Segment<T extends string>({
  options,
  value,
  onChange,
  labelKey,
  ariaLabel,
}: {
  options: readonly T[]
  value: T
  onChange: (value: T) => void
  labelKey: (value: T) => string
  ariaLabel: string
}) {
  const { t } = useTranslation()
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className="mt-1.5 grid grid-cols-2 gap-2 sm:grid-cols-4"
    >
      {options.map((option) => {
        const selected = value === option
        return (
          <button
            key={option}
            type="button"
            aria-pressed={selected}
            onClick={() => onChange(option)}
            className={`min-h-11 rounded-xl border px-2 text-[12px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500 ${
              selected
                ? 'border-emerald-500/50 bg-emerald-500/15 text-accent-strong'
                : 'border-line bg-tint text-ink-soft hover:bg-hover'
            }`}
          >
            {t(labelKey(option))}
          </button>
        )
      })}
    </div>
  )
}

/**
 * Шаг 1 мастера: профиль, вес, BCS, цель и текущий корм
 * (NUTRITION_UX_SPEC §3).
 */
export function PlanStepProfile({
  patient,
  form,
  foods,
  errors,
  onChange,
}: PlanStepProfileProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const speciesFoods = foods.filter(
    (food) => food.species === 'both' || food.species === patient.species,
  )
  const targetRequired = form.goal !== 'maintain'
  const patientAge =
    patient.age_years !== null ? patient.age_years : null
  const errorsId = 'nutrition-step-profile-errors'
  const weightError =
    errors.includes('nutrition.errors.patientWeightRequired') ||
    errors.includes('nutrition.stepProfile.errors.weight')
  const targetError = errors.some((key) =>
    key.startsWith('nutrition.stepProfile.errors.target'),
  )

  return (
    <section aria-labelledby="nutrition-step-profile-title">
      <div className="mb-4 flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-accent">
          <PawPrint className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h2
            id="nutrition-step-profile-title"
            className="text-[15px] font-semibold text-ink-strong"
          >
            {t('nutrition.stepProfile.title')}
          </h2>
          <p className="mt-0.5 text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.stepProfile.subtitle')}
          </p>
        </div>
      </div>

      <div className="mb-4 flex flex-wrap gap-1.5">
        <span className="rounded-full border border-line bg-tint px-2.5 py-1 text-[10.5px] text-ink-soft">
          {patient.name}
        </span>
        <span className="rounded-full border border-line bg-tint px-2.5 py-1 text-[10.5px] text-ink-soft">
          {t(`patient.${patient.species}`)}
        </span>
        {patient.breed && (
          <span className="rounded-full border border-line bg-tint px-2.5 py-1 text-[10.5px] text-ink-soft">
            {patient.breed}
          </span>
        )}
        {patientAge !== null && (
          <span className="rounded-full border border-line bg-tint px-2.5 py-1 text-[10.5px] text-ink-soft">
            {t('nutrition.profile.ageValue', { years: patientAge })}
          </span>
        )}
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <label htmlFor="nutrition-profile-weight" className="block">
          <span className={LABEL_CLASS}>
            {t('nutrition.stepProfile.weight')}
          </span>
          <input
            id="nutrition-profile-weight"
            type="number"
            inputMode="decimal"
            min="0.1"
            max="199.9"
            step="0.1"
            value={form.weight}
            aria-invalid={weightError}
            aria-describedby={errors.length > 0 ? errorsId : undefined}
            onChange={(event) => onChange({ weight: event.target.value })}
            className={INPUT_CLASS}
            placeholder="0.0"
          />
        </label>

        <div>
          <span className={LABEL_CLASS}>
            {t('nutrition.stepProfile.activity')}
          </span>
          <Segment
            options={ACTIVITY_LEVELS}
            value={form.activity}
            onChange={(activity) => onChange({ activity })}
            labelKey={(level) => `nutrition.activityLevels.${level}`}
            ariaLabel={t('nutrition.stepProfile.activity')}
          />
        </div>
      </div>

      <div className="mt-4">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
          {t('nutrition.bcs.title')}
        </h3>
        <div className="mt-1.5">
          <BcsScale
            value={form.bcs}
            onChange={(bcs) => onChange({ bcs })}
            species={patient.species}
          />
        </div>
      </div>

      <div className="mt-4">
        <span className={LABEL_CLASS}>{t('nutrition.stepProfile.goal')}</span>
        <div
          role="group"
          aria-label={t('nutrition.stepProfile.goal')}
          className="mt-1.5 grid grid-cols-3 gap-2"
        >
          {GOALS.map((goal) => {
            const selected = form.goal === goal
            return (
              <button
                key={goal}
                type="button"
                aria-pressed={selected}
                onClick={() => onChange({ goal })}
                className={`min-h-11 rounded-xl border px-2 text-[12px] font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500 ${
                  selected
                    ? 'border-emerald-500/50 bg-emerald-500/15 text-accent-strong'
                    : 'border-line bg-tint text-ink-soft hover:bg-hover'
                }`}
              >
                {t(`nutrition.goals.${goal}`)}
              </button>
            )
          })}
        </div>
      </div>

      {targetRequired && (
        <label htmlFor="nutrition-profile-target-weight" className="mt-4 block">
          <span className={LABEL_CLASS}>
            {t('nutrition.stepProfile.targetWeight')}
          </span>
          <input
            id="nutrition-profile-target-weight"
            type="number"
            inputMode="decimal"
            min="0.1"
            max="199.9"
            step="0.1"
            value={form.targetWeight}
            aria-invalid={targetError}
            aria-describedby={targetError ? errorsId : undefined}
            onChange={(event) =>
              onChange({ targetWeight: event.target.value })
            }
            className={INPUT_CLASS}
            placeholder="0.0"
          />
          <span className="mt-1 flex items-center gap-1.5 text-[10.5px] text-ink-muted">
            <Target className="h-3 w-3" />
            {t('nutrition.stepProfile.targetHint')}
          </span>
        </label>
      )}

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <label htmlFor="nutrition-profile-food" className="block">
          <span className={LABEL_CLASS}>
            {t('nutrition.stepProfile.currentFood')}
          </span>
          <select
            id="nutrition-profile-food"
            value={form.foodId ?? ''}
            onChange={(event) =>
              onChange({
                foodId: event.target.value
                  ? Number(event.target.value)
                  : null,
              })
            }
            className={INPUT_CLASS}
          >
            <option value="">{t('nutrition.stepProfile.noFood')}</option>
            {speciesFoods.map((food) => (
              <option key={food.id} value={food.id}>
                {[food.brand, food.product_name].filter(Boolean).join(' · ')}
              </option>
            ))}
          </select>
          {form.foodId !== null && (
            <span className="mt-1 block text-[10.5px] text-ink-muted">
              {(() => {
                const food = speciesFoods.find(
                  (item) => item.id === form.foodId,
                )
                if (!food) {
                  return null
                }
                return food.kcal_me_per_kg
                  ? t('nutrition.stepResult.foodCalories', {
                      kcal: formatNutritionNumber(
                        food.kcal_me_per_kg,
                        language,
                      ),
                    })
                  : t('nutrition.stepResult.noCalories')
              })()}
            </span>
          )}
        </label>

        <label htmlFor="nutrition-profile-diet-type" className="block">
          <span className={LABEL_CLASS}>
            {t('nutrition.stepProfile.dietType')}
          </span>
          <select
            id="nutrition-profile-diet-type"
            value={form.dietType}
            onChange={(event) =>
              onChange({ dietType: event.target.value as DietType })
            }
            className={INPUT_CLASS}
          >
            {DIET_TYPES.map((dietType) => (
              <option key={dietType} value={dietType}>
                {t(`nutrition.dietTypes.${dietType}`)}
              </option>
            ))}
          </select>
        </label>
      </div>

      <label
        htmlFor="nutrition-profile-neutered"
        className="mt-4 flex min-h-11 cursor-pointer items-center gap-2.5 rounded-xl border border-line bg-tint px-3 py-2 text-[12.5px] text-ink"
      >
        <input
          id="nutrition-profile-neutered"
          type="checkbox"
          checked={form.neutered}
          onChange={(event) =>
            onChange({ neutered: event.target.checked })
          }
          className="h-4 w-4 accent-emerald-500"
        />
        {t('nutrition.stepProfile.neutered')}
      </label>

      {errors.length > 0 && (
        <ul
          id={errorsId}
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
