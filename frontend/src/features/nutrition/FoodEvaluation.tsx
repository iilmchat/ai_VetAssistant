/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import { CheckCircle2, Info } from 'lucide-react'
import type { Patient } from '../../types'
import type { Food, LifeStage } from './types'
import { formatNutritionNumber } from './PlanCard'

export interface FoodEvaluationProps {
  food: Food
  patient: Patient
  /** Компактный режим без заголовка (для карточки библиотеки). */
  compact?: boolean
}

/** Возраст питомца из `age_years` или даты рождения. */
function patientAge(patient: Patient): number | null {
  if (patient.age_years !== null && patient.age_years !== undefined) {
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
    (now.getMonth() === birth.getMonth() && now.getDate() < birth.getDate())
  if (beforeBirthday) {
    years -= 1
  }
  return years >= 0 ? years : null
}

/**
 * Ожидаемая стадия жизни питомца по возрасту.
 *
 * Возвращает `null`, если возраст неизвестен: тогда стадию не угадываем и
 * флаг не ставим.
 */
export function patientLifeStage(patient: Patient): LifeStage | null {
  const age = patientAge(patient)
  if (age === null) {
    return null
  }
  if (age < 1) {
    return patient.species === 'cat' ? 'kitten' : 'puppy'
  }
  const seniorFrom = patient.species === 'cat' ? 10 : 7
  return age >= seniorFrom ? 'senior' : 'adult'
}

/** Показатели корма на сухое вещество и отношение Ca:P. */
export interface FoodDryMatter {
  dmPercent: number | null
  proteinDm: number | null
  fatDm: number | null
  caP: number | null
}

/**
 * Пересчёт гарантированного анализа на сухое вещество (Design v2 §7.4).
 *
 * Без влажности DM не посчитать — возвращаем `null`, а не «примерно».
 */
export function foodDryMatter(food: Food): FoodDryMatter {
  const analysis = food.guaranteed_analysis
  const moisture = analysis.moisture
  const dmPercent =
    moisture !== null && moisture !== undefined && moisture >= 0 && moisture < 100
      ? 100 - moisture
      : null

  const onDm = (value: number | null | undefined): number | null => {
    if (
      dmPercent === null ||
      dmPercent <= 0 ||
      value === null ||
      value === undefined
    ) {
      return null
    }
    return (value / dmPercent) * 100
  }

  const calcium = analysis.calcium
  const phosphorus = analysis.phosphorus
  const caP =
    calcium !== null &&
    calcium !== undefined &&
    phosphorus !== null &&
    phosphorus !== undefined &&
    phosphorus > 0
      ? calcium / phosphorus
      : null

  return {
    dmPercent,
    proteinDm: onDm(analysis.protein),
    fatDm: onDm(analysis.fat),
    caP,
  }
}

/**
 * Флаги «подходит ли» по данным корма и карточке питомца.
 *
 * Это не медицинская оценка: только вид, стадия жизни, полнорационность и
 * наличие калорийности.
 */
export function foodEvaluationFlags(food: Food, patient: Patient): string[] {
  const flags: string[] = []
  if (food.species !== 'both' && food.species !== patient.species) {
    flags.push('species_mismatch')
  }
  const stage = patientLifeStage(patient)
  if (stage !== null && food.life_stage !== 'all' && food.life_stage !== stage) {
    flags.push('life_stage_mismatch')
  }
  if (food.is_complete === false) {
    flags.push('not_complete_food')
  } else if (food.is_complete === null) {
    flags.push('completeness_unknown')
  }
  const analysisKcal = food.guaranteed_analysis.kcal_me_per_kg
  if (
    food.kcal_me_per_kg === null &&
    (analysisKcal === null || analysisKcal === undefined)
  ) {
    flags.push('missing_calories')
  }
  return flags
}

/**
 * Краткая карточка «Подходит ли» (NUTRITION_UX_SPEC §4.1 п. 6, §5).
 *
 * Показывает диапазоны/показатели только при наличии данных и всегда —
 * дисклеймер. Не назначает диету и не заменяет консультацию врача.
 */
export function FoodEvaluation({
  food,
  patient,
  compact = false,
}: FoodEvaluationProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const flags = foodEvaluationFlags(food, patient)
  const { dmPercent, proteinDm, fatDm, caP } = foodDryMatter(food)
  const hasDryMatter =
    dmPercent !== null && (proteinDm !== null || fatDm !== null)

  const metricClass = 'rounded-xl border border-line-soft bg-tint px-2.5 py-2'
  const labelClass = 'text-[9.5px] uppercase tracking-wide text-ink-muted'
  const valueClass = 'mt-0.5 text-[12.5px] font-semibold text-ink'

  return (
    <section
      className={`rounded-2xl border border-line bg-panel/70 p-3.5 ${
        compact ? '' : 'sm:p-4'
      }`}
      aria-label={t('nutrition.food.evaluation.title')}
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
            <Info className="h-4 w-4 text-accent-icon" />
            {t('nutrition.food.evaluation.title')}
          </h3>
          <p className="mt-0.5 truncate text-[10.5px] text-ink-muted">
            {food.brand} · {food.product_name} — {patient.name}
          </p>
        </div>
        <span
          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
            flags.length === 0
              ? 'border-emerald-500/25 bg-emerald-500/10 text-accent'
              : 'border-amber-500/25 bg-amber-500/10 text-warn'
          }`}
        >
          {flags.length === 0
            ? t('nutrition.food.evaluation.matches')
            : t('nutrition.food.evaluation.attention')}
        </span>
      </header>

      {hasDryMatter || caP !== null ? (
        <dl className="mt-2.5 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
          <div className={metricClass}>
            <dt className={labelClass}>
              {t('nutrition.food.evaluation.dryMatter')}
            </dt>
            <dd className={valueClass}>
              {dmPercent !== null
                ? `${formatNutritionNumber(dmPercent, language, 0)} %`
                : '—'}
            </dd>
          </div>
          <div className={metricClass}>
            <dt className={labelClass}>
              {t('nutrition.food.ga.protein')}
            </dt>
            <dd className={valueClass}>
              {proteinDm !== null
                ? `${formatNutritionNumber(proteinDm, language, 1)} %`
                : '—'}
            </dd>
          </div>
          <div className={metricClass}>
            <dt className={labelClass}>{t('nutrition.food.ga.fat')}</dt>
            <dd className={valueClass}>
              {fatDm !== null
                ? `${formatNutritionNumber(fatDm, language, 1)} %`
                : '—'}
            </dd>
          </div>
          <div className={metricClass}>
            <dt className={labelClass}>{t('nutrition.food.evaluation.caP')}</dt>
            <dd className={valueClass}>
              {caP !== null
                ? formatNutritionNumber(caP, language, 2)
                : t('nutrition.food.evaluation.noData')}
            </dd>
          </div>
        </dl>
      ) : (
        <p className="mt-2 rounded-xl border border-dashed border-line px-3 py-2 text-[11px] leading-4 text-ink-muted">
          {t('nutrition.food.evaluation.noData')}
        </p>
      )}

      {caP !== null && (
        <p className="mt-1 text-[10px] text-ink-faint">
          {t('nutrition.food.evaluation.caPRange')}
        </p>
      )}

      {flags.length > 0 && (
        <ul className="mt-2 space-y-1">
          {flags.map((code) => (
            <li
              key={code}
              className="flex items-start gap-1.5 text-[11px] leading-4 text-ink-soft"
            >
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn-icon" />
              <span>{t(`nutrition.warnings.${code}`, { defaultValue: code })}</span>
            </li>
          ))}
        </ul>
      )}

      <p className="mt-2 text-[10.5px] leading-4 text-ink-faint">
        {t('nutrition.food.evaluation.disclaimer')}
      </p>
    </section>
  )
}
