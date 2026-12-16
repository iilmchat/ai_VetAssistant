/* oxlint-disable react/only-export-components */
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, Loader2, Save } from 'lucide-react'
import {
  createFood,
  updateFood,
} from '../../lib/nutrition'
import { errorMessage } from '../../lib/utils'
import type {
  Food,
  FoodCreate,
  FoodForm,
  FoodPatch,
  FoodSpecies,
  GuaranteedAnalysis,
  LifeStage,
} from './types'
import { WarningBanner } from './WarningBanner'

/** Значение полнорационности в форме: три состояния, включая «неизвестно». */
export type FoodCompleteness = 'unknown' | 'yes' | 'no'

/** Черновик формы корма: числа остаются строками до валидации. */
export interface FoodLabelDraft {
  brand: string
  product_name: string
  species: FoodSpecies
  life_stage: LifeStage
  form: FoodForm
  is_complete: FoodCompleteness
  protein: string
  fat: string
  fiber: string
  ash: string
  moisture: string
  calcium: string
  phosphorus: string
  kcal: string
  ingredients: string
  aafco: string
}

export interface FoodLabelFormProps {
  food?: Food | null
  online: boolean
  onCancel: () => void
  onSaved?: (food: Food) => void
  /** Предзаполнение для тестов и повторного использования. */
  initial?: Partial<FoodLabelDraft>
}

export const FOOD_SPECIES: FoodSpecies[] = ['dog', 'cat', 'both']
export const FOOD_LIFE_STAGES: LifeStage[] = [
  'puppy',
  'kitten',
  'adult',
  'senior',
  'all',
]
export const FOOD_FORMS: FoodForm[] = [
  'dry',
  'wet',
  'semi_moist',
  'treat',
  'complementary',
]

/** Ключи гарантированного анализа в порядке отображения. */
export const FOOD_GA_FIELDS = [
  'protein',
  'fat',
  'fiber',
  'ash',
  'moisture',
  'calcium',
  'phosphorus',
] as const

export type FoodGaField = (typeof FOOD_GA_FIELDS)[number]

function numberText(value: number | null | undefined): string {
  if (value === null || value === undefined) {
    return ''
  }
  return String(value)
}

/** Начальный черновик формы: из корма или пустой. */
export function emptyFoodLabelDraft(
  food?: Food | null,
): FoodLabelDraft {
  const analysis = food?.guaranteed_analysis ?? {}
  return {
    brand: food?.brand ?? '',
    product_name: food?.product_name ?? '',
    species: food?.species ?? 'dog',
    life_stage: food?.life_stage ?? 'adult',
    form: food?.form ?? 'dry',
    is_complete:
      food?.is_complete === true
        ? 'yes'
        : food?.is_complete === false
          ? 'no'
          : 'unknown',
    protein: numberText(analysis.protein),
    fat: numberText(analysis.fat),
    fiber: numberText(analysis.fiber),
    ash: numberText(analysis.ash),
    moisture: numberText(analysis.moisture),
    calcium: numberText(analysis.calcium),
    phosphorus: numberText(analysis.phosphorus),
    kcal: numberText(food?.kcal_me_per_kg),
    ingredients: food?.ingredients ?? '',
    aafco: food?.aafco_statement ?? '',
  }
}

/**
 * Разобрать числовое поле формы.
 *
 * Пустая строка → `null` (значения нет). Некорректная строка тоже `null`, но
 * `foodLabelErrors` отличает её от пустой и просит исправить.
 */
export function parseDraftNumber(value: string): number | null {
  const trimmed = value.trim().replace(',', '.')
  if (!trimmed) {
    return null
  }
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : null
}

function invalidNumber(value: string): boolean {
  return value.trim() !== '' && parseDraftNumber(value) === null
}

/**
 * Ошибки формы корма как ключи переводов.
 *
 * Проверяются обязательные тексты, корректность чисел, диапазон
 * гарантированного анализа 0–100 % и калорийность 1–100000 ккал/кг.
 */
export function foodLabelErrors(draft: FoodLabelDraft): string[] {
  const errors: string[] = []
  const push = (key: string) => {
    if (!errors.includes(key)) {
      errors.push(key)
    }
  }

  if (!draft.brand.trim()) {
    push('nutrition.food.form.errors.brandRequired')
  }
  if (!draft.product_name.trim()) {
    push('nutrition.food.form.errors.productNameRequired')
  }

  for (const field of FOOD_GA_FIELDS) {
    const raw = draft[field]
    if (invalidNumber(raw)) {
      push('nutrition.food.form.errors.numberInvalid')
      continue
    }
    const value = parseDraftNumber(raw)
    if (value !== null && (value < 0 || value > 100)) {
      push('nutrition.food.form.errors.gaRange')
    }
  }

  if (invalidNumber(draft.kcal)) {
    push('nutrition.food.form.errors.numberInvalid')
  } else {
    const kcal = parseDraftNumber(draft.kcal)
    if (kcal !== null && (kcal <= 0 || kcal > 100000)) {
      push('nutrition.food.form.errors.kcalRange')
    }
  }

  return errors
}

function draftAnalysis(draft: FoodLabelDraft): GuaranteedAnalysis {
  const analysis: GuaranteedAnalysis = {}
  for (const field of FOOD_GA_FIELDS) {
    const value = parseDraftNumber(draft[field])
    if (value !== null) {
      analysis[field] = value
    }
  }
  return analysis
}

function completenessValue(draft: FoodLabelDraft): boolean | null {
  if (draft.is_complete === 'yes') {
    return true
  }
  if (draft.is_complete === 'no') {
    return false
  }
  return null
}

/** Собрать тело `POST /v1/nutrition/foods`; `null`, если форма невалидна. */
export function buildFoodLabelPayload(
  draft: FoodLabelDraft,
): FoodCreate | null {
  if (foodLabelErrors(draft).length > 0) {
    return null
  }
  const kcal = parseDraftNumber(draft.kcal)
  return {
    brand: draft.brand.trim(),
    product_name: draft.product_name.trim(),
    species: draft.species,
    life_stage: draft.life_stage,
    form: draft.form,
    is_complete: completenessValue(draft),
    guaranteed_analysis: draftAnalysis(draft),
    kcal_me_per_kg: kcal,
    ingredients: draft.ingredients.trim() || null,
    aafco_statement: draft.aafco.trim() || null,
    source: 'manual',
  }
}

/** Собрать тело `PATCH /v1/nutrition/foods/{id}` (полный набор полей). */
export function buildFoodLabelPatch(draft: FoodLabelDraft): FoodPatch | null {
  const payload = buildFoodLabelPayload(draft)
  if (payload === null) {
    return null
  }
  return {
    brand: payload.brand,
    product_name: payload.product_name,
    species: payload.species,
    life_stage: payload.life_stage,
    form: payload.form,
    is_complete: payload.is_complete,
    guaranteed_analysis: payload.guaranteed_analysis,
    kcal_me_per_kg: payload.kcal_me_per_kg,
    ingredients: payload.ingredients,
    aafco_statement: payload.aafco_statement,
  }
}

/**
 * Форма ручного добавления/редактирования корма (NUTRITION_UX_SPEC §5).
 *
 * Курируемые корма сюда не попадают — библиотека показывает их read-only.
 */
export function FoodLabelForm({
  food = null,
  online,
  onCancel,
  onSaved,
  initial,
}: FoodLabelFormProps) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState<FoodLabelDraft>(() => ({
    ...emptyFoodLabelDraft(food),
    ...initial,
  }))
  const [saving, setSaving] = useState(false)
  const [errors, setErrors] = useState<string[]>([])
  const [actionError, setActionError] = useState<string | null>(null)

  const fieldLabel = 'text-[10px] uppercase tracking-wide text-ink-muted'
  const fieldClass =
    'mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40 disabled:opacity-50'
  const errorsId = 'food-form-errors'
  const describedBy = errors.length > 0 ? errorsId : undefined
  const numberError =
    errors.includes('nutrition.food.form.errors.numberInvalid') ||
    errors.includes('nutrition.food.form.errors.gaRange')
  const kcalError =
    errors.includes('nutrition.food.form.errors.numberInvalid') ||
    errors.includes('nutrition.food.form.errors.kcalRange')

  function update<K extends keyof FoodLabelDraft>(
    key: K,
    value: FoodLabelDraft[K],
  ) {
    setDraft((previous) => ({ ...previous, [key]: value }))
  }

  async function handleSave() {
    if (saving) {
      return
    }
    const validation = foodLabelErrors(draft)
    setErrors(validation)
    setActionError(null)
    if (validation.length > 0) {
      return
    }

    setSaving(true)
    try {
      let saved: Food
      if (food !== null) {
        const patch = buildFoodLabelPatch(draft)
        if (patch === null) {
          return
        }
        saved = await updateFood(food.id, patch)
      } else {
        const payload = buildFoodLabelPayload(draft)
        if (payload === null) {
          return
        }
        saved = await createFood(payload)
      }
      onSaved?.(saved)
    } catch (cause) {
      setActionError(errorMessage(cause))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-3.5">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onCancel}
            aria-label={t('nutrition.food.form.back')}
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-line bg-tint text-ink-muted transition-colors hover:bg-hover hover:text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>
          <h2 className="truncate text-[14px] font-semibold text-ink-strong">
            {food
              ? t('nutrition.food.form.titleEdit')
              : t('nutrition.food.form.titleCreate')}
          </h2>
        </div>
      </header>

      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}
      {actionError && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.food.form.errors.title')}
          text={actionError}
        />
      )}
      {errors.length > 0 && (
        <div id={errorsId}>
          <WarningBanner
            variant="warning"
            title={t('nutrition.food.form.errors.title')}
          >
            <ul className="list-disc space-y-0.5 pl-4">
              {errors.map((key) => (
                <li key={key}>{t(key)}</li>
              ))}
            </ul>
          </WarningBanner>
        </div>
      )}

      <section
        aria-label={t('nutrition.food.form.titleCreate')}
        className="rounded-2xl border border-line bg-panel/70 p-3.5 sm:p-4"
      >
        <div className="grid gap-2 sm:grid-cols-2">
          <label htmlFor="food-form-brand">
            <span className={fieldLabel}>{t('nutrition.food.fields.brand')}</span>
            <input
              id="food-form-brand"
              type="text"
              value={draft.brand}
              maxLength={120}
              aria-label={t('nutrition.food.fields.brand')}
              aria-invalid={!draft.brand.trim() && errors.length > 0}
              aria-describedby={describedBy}
              onChange={(event) => update('brand', event.target.value)}
              className={fieldClass}
            />
          </label>
          <label htmlFor="food-form-product-name">
            <span className={fieldLabel}>
              {t('nutrition.food.fields.productName')}
            </span>
            <input
              id="food-form-product-name"
              type="text"
              value={draft.product_name}
              maxLength={200}
              aria-label={t('nutrition.food.fields.productName')}
              aria-invalid={!draft.product_name.trim() && errors.length > 0}
              aria-describedby={describedBy}
              onChange={(event) => update('product_name', event.target.value)}
              className={fieldClass}
            />
          </label>

          <label htmlFor="food-form-species">
            <span className={fieldLabel}>{t('nutrition.food.fields.species')}</span>
            <select
              id="food-form-species"
              value={draft.species}
              aria-label={t('nutrition.food.fields.species')}
              onChange={(event) =>
                update('species', event.target.value as FoodSpecies)
              }
              className={fieldClass}
            >
              {FOOD_SPECIES.map((value) => (
                <option key={value} value={value}>
                  {t(`nutrition.food.species.${value}`)}
                </option>
              ))}
            </select>
          </label>
          <label htmlFor="food-form-life-stage">
            <span className={fieldLabel}>
              {t('nutrition.food.fields.lifeStage')}
            </span>
            <select
              id="food-form-life-stage"
              value={draft.life_stage}
              aria-label={t('nutrition.food.fields.lifeStage')}
              onChange={(event) =>
                update('life_stage', event.target.value as LifeStage)
              }
              className={fieldClass}
            >
              {FOOD_LIFE_STAGES.map((value) => (
                <option key={value} value={value}>
                  {t(`nutrition.food.lifeStages.${value}`)}
                </option>
              ))}
            </select>
          </label>
          <label htmlFor="food-form-form">
            <span className={fieldLabel}>{t('nutrition.food.fields.form')}</span>
            <select
              id="food-form-form"
              value={draft.form}
              aria-label={t('nutrition.food.fields.form')}
              onChange={(event) =>
                update('form', event.target.value as FoodForm)
              }
              className={fieldClass}
            >
              {FOOD_FORMS.map((value) => (
                <option key={value} value={value}>
                  {t(`nutrition.food.forms.${value}`)}
                </option>
              ))}
            </select>
          </label>
          <label htmlFor="food-form-completeness">
            <span className={fieldLabel}>
              {t('nutrition.food.fields.completeness')}
            </span>
            <select
              id="food-form-completeness"
              value={draft.is_complete}
              aria-label={t('nutrition.food.fields.completeness')}
              onChange={(event) =>
                update(
                  'is_complete',
                  event.target.value as FoodCompleteness,
                )
              }
              className={fieldClass}
            >
              <option value="unknown">{t('nutrition.food.unknown')}</option>
              <option value="yes">{t('nutrition.food.complete')}</option>
              <option value="no">{t('nutrition.food.incomplete')}</option>
            </select>
          </label>
        </div>

        <h3 className="mt-4 text-[12px] font-semibold text-ink-strong">
          {t('nutrition.food.ga.title')}
        </h3>
        <div className="mt-1.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {FOOD_GA_FIELDS.map((field) => (
            <label key={field} htmlFor={`food-form-ga-${field}`}>
              <span className={fieldLabel}>
                {t(`nutrition.food.ga.${field}`)}
              </span>
              <input
                id={`food-form-ga-${field}`}
                type="number"
                inputMode="decimal"
                min={0}
                max={100}
                step={0.1}
                value={draft[field]}
                aria-label={t(`nutrition.food.ga.${field}`)}
                aria-invalid={numberError}
                aria-describedby={numberError ? describedBy : undefined}
                onChange={(event) => update(field, event.target.value)}
                className={fieldClass}
              />
            </label>
          ))}
          <label htmlFor="food-form-kcal">
            <span className={fieldLabel}>{t('nutrition.food.fields.kcal')}</span>
            <input
              id="food-form-kcal"
              type="number"
              inputMode="decimal"
              min={1}
              step={1}
              value={draft.kcal}
              aria-label={t('nutrition.food.fields.kcal')}
              aria-invalid={kcalError}
              aria-describedby={kcalError ? describedBy : undefined}
              onChange={(event) => update('kcal', event.target.value)}
              className={fieldClass}
            />
          </label>
        </div>

        <label htmlFor="food-form-ingredients" className="mt-2 block">
          <span className={fieldLabel}>
            {t('nutrition.food.fields.ingredients')}
          </span>
          <textarea
            id="food-form-ingredients"
            value={draft.ingredients}
            maxLength={4000}
            rows={3}
            aria-label={t('nutrition.food.fields.ingredients')}
            onChange={(event) => update('ingredients', event.target.value)}
            className={`${fieldClass} py-2`}
          />
        </label>
        <label htmlFor="food-form-aafco" className="mt-2 block">
          <span className={fieldLabel}>{t('nutrition.food.fields.aafco')}</span>
          <textarea
            id="food-form-aafco"
            value={draft.aafco}
            maxLength={1000}
            rows={2}
            aria-label={t('nutrition.food.fields.aafco')}
            onChange={(event) => update('aafco', event.target.value)}
            className={`${fieldClass} py-2`}
          />
        </label>
      </section>

      <div className="flex flex-wrap justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="inline-flex min-h-11 items-center rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
        >
          {t('nutrition.food.form.cancel')}
        </button>
        <button
          type="button"
          onClick={() => {
            void handleSave()
          }}
          disabled={saving || !online}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {saving ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Save className="h-4 w-4" />
          )}
          {t('nutrition.food.form.save')}
        </button>
      </div>
    </div>
  )
}
