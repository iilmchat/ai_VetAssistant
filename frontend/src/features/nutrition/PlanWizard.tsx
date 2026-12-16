/* oxlint-disable react/only-export-components */
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Loader2,
  X,
} from 'lucide-react'
import type { Patient } from '../../types'
import { updatePatient } from '../../lib/api'
import {
  createPlan,
  previewEnergy,
  upsertProfile,
} from '../../lib/nutrition'
import { errorMessage, isAbortError, isRecord } from '../../lib/utils'
import type {
  ActivityLevel,
  DietType,
  EnergyPreview,
  FeedingPlan,
  Food,
  NutritionProfile,
} from './types'
import {
  PlanStepProfile,
  ACTIVITY_LEVELS,
  DIET_TYPES,
  GOALS,
} from './PlanStepProfile'
import type { Goal } from './PlanStepProfile'
import {
  PlanStepHealth,
  CONDITION_CODES,
} from './PlanStepHealth'
import {
  PlanStepResult,
  nutritionErrorCode,
  planErrorKey,
} from './PlanStepResult'

export type WizardStep = 1 | 2 | 3

export interface WizardForm {
  weight: string
  bcs: number | null
  neutered: boolean
  activity: ActivityLevel
  goal: Goal
  targetWeight: string
  foodId: number | null
  dietType: DietType
  conditions: string[]
  allergies: string
  notes: string
  acknowledge: boolean
}

export interface PlanWizardProps {
  patient: Patient
  profile: NutritionProfile | null
  foods: Food[]
  online: boolean
  /** Предвыбранный корм (например, из каталога или карточки корма). */
  initialFoodId?: number | null
  onCancel: () => void
  onProfileSaved: (profile: NutritionProfile) => void
  onPlanCreated: (plan: FeedingPlan) => void
  onAskChat?: (prompt: string) => void
}

const STEP_LABELS = [
  'nutrition.wizard.steps.profile',
  'nutrition.wizard.steps.health',
  'nutrition.wizard.steps.result',
] as const

const DRAFT_PREFIX = 'vetassistant.nutritionDraft'

/** Ключ sessionStorage для черновика мастера конкретного питомца. */
export function wizardDraftStorageKey(patientId: number): string {
  return `${DRAFT_PREFIX}.${patientId}`
}

function deriveGoal(
  weight: number | null,
  targetWeight: number | null,
): Goal {
  if (weight === null || targetWeight === null) {
    return 'maintain'
  }
  if (targetWeight < weight) {
    return 'lose'
  }
  if (targetWeight > weight) {
    return 'gain'
  }
  return 'maintain'
}

/** Форма мастера по карточке питомца и сохранённому профилю питания. */
export function buildWizardForm(
  patient: Patient,
  profile: NutritionProfile | null,
): WizardForm {
  const weight = patient.weight
  return {
    weight: weight !== null ? String(weight) : '',
    bcs: profile?.bcs ?? null,
    neutered: profile?.neutered ?? false,
    activity: profile?.activity_level ?? 'moderate',
    goal: deriveGoal(weight, profile?.target_weight_kg ?? null),
    targetWeight:
      profile?.target_weight_kg !== null &&
      profile?.target_weight_kg !== undefined
        ? String(profile.target_weight_kg)
        : '',
    foodId: profile?.current_food_id ?? null,
    dietType: profile?.diet_type ?? 'commercial',
    conditions: profile?.medical_conditions ?? [],
    allergies: profile?.food_allergies ?? patient.known_allergies ?? '',
    notes: profile?.notes ?? '',
    acknowledge: false,
  }
}

/** Прочитать черновик мастера; битые данные игнорируются. */
export function readWizardDraft(patientId: number): WizardForm | null {
  if (typeof window === 'undefined') {
    return null
  }
  try {
    const raw = window.sessionStorage.getItem(wizardDraftStorageKey(patientId))
    if (!raw) {
      return null
    }
    const value: unknown = JSON.parse(raw)
    if (!isRecord(value)) {
      return null
    }
    const conditions = Array.isArray(value.conditions)
      ? value.conditions.filter(
          (item): item is string =>
            typeof item === 'string' &&
            (CONDITION_CODES as readonly string[]).includes(item),
        )
      : []
    return {
      weight: typeof value.weight === 'string' ? value.weight : '',
      bcs:
        typeof value.bcs === 'number' && value.bcs >= 1 && value.bcs <= 9
          ? value.bcs
          : null,
      neutered: typeof value.neutered === 'boolean' ? value.neutered : false,
      activity: (ACTIVITY_LEVELS as readonly string[]).includes(
        value.activity as string,
      )
        ? (value.activity as ActivityLevel)
        : 'moderate',
      goal: (GOALS as readonly string[]).includes(value.goal as string)
        ? (value.goal as Goal)
        : 'maintain',
      targetWeight:
        typeof value.targetWeight === 'string' ? value.targetWeight : '',
      foodId:
        typeof value.foodId === 'number' && Number.isFinite(value.foodId)
          ? value.foodId
          : null,
      dietType: (DIET_TYPES as readonly string[]).includes(
        value.dietType as string,
      )
        ? (value.dietType as DietType)
        : 'commercial',
      conditions,
      allergies: typeof value.allergies === 'string' ? value.allergies : '',
      notes: typeof value.notes === 'string' ? value.notes : '',
      acknowledge:
        typeof value.acknowledge === 'boolean' ? value.acknowledge : false,
    }
  } catch {
    return null
  }
}

/** Сохранить черновик (sessionStorage может быть недоступен). */
export function writeWizardDraft(
  patientId: number,
  form: WizardForm,
): void {
  if (typeof window === 'undefined') {
    return
  }
  try {
    window.sessionStorage.setItem(
      wizardDraftStorageKey(patientId),
      JSON.stringify(form),
    )
  } catch {
    // Приватный режим — черновик проживёт только в состоянии компонента.
  }
}

/** Удалить черновик после успешного создания плана. */
export function clearWizardDraft(patientId: number): void {
  if (typeof window === 'undefined') {
    return
  }
  try {
    window.sessionStorage.removeItem(wizardDraftStorageKey(patientId))
  } catch {
    // Ничего страшного: старый черновик просто останется до закрытия вкладки.
  }
}

/** Ошибки шага 1 (ключи переводов). */
export function profileStepErrors(form: WizardForm): string[] {
  const errors: string[] = []
  const weight = Number(form.weight)

  if (!form.weight.trim()) {
    errors.push('nutrition.errors.patientWeightRequired')
  } else if (
    !Number.isFinite(weight) ||
    weight <= 0 ||
    weight >= 200
  ) {
    errors.push('nutrition.stepProfile.errors.weight')
  }

  if (form.bcs === null || form.bcs < 1 || form.bcs > 9) {
    errors.push('nutrition.stepProfile.errors.bcs')
  }

  if (form.goal !== 'maintain') {
    const target = Number(form.targetWeight)
    if (!form.targetWeight.trim() || !Number.isFinite(target) || target <= 0) {
      errors.push('nutrition.stepProfile.errors.target')
    } else if (form.goal === 'lose' && Number.isFinite(weight) && target >= weight) {
      errors.push('nutrition.stepProfile.errors.targetLose')
    } else if (form.goal === 'gain' && Number.isFinite(weight) && target <= weight) {
      errors.push('nutrition.stepProfile.errors.targetGain')
    }
  }

  return errors
}

/** Ошибки шага 2 (ключи переводов). */
export function healthStepErrors(form: WizardForm): string[] {
  if (form.conditions.length > 0 && !form.acknowledge) {
    return ['nutrition.stepHealth.ackRequired']
  }
  return []
}

/** Следующий шаг с учётом валидации текущего. */
export function nextWizardStep(
  step: WizardStep,
  form: WizardForm,
): WizardStep {
  if (step === 1) {
    return profileStepErrors(form).length === 0 ? 2 : 1
  }
  if (step === 2) {
    return healthStepErrors(form).length === 0 ? 3 : 2
  }
  return 3
}

/** Предпросмотр энергии по форме мастера. */
function previewRequest(patient: Patient, form: WizardForm) {
  const target = Number(form.targetWeight)
  return {
    patient_id: patient.id,
    species: patient.species,
    weight_kg: Number(form.weight),
    birth_date: patient.birth_date,
    neutered: form.neutered,
    activity_level: form.activity,
    bcs: form.bcs,
    target_weight_kg:
      form.goal !== 'maintain' && Number.isFinite(target) && target > 0
        ? target
        : null,
    conditions: form.conditions,
    pregnant: form.conditions.includes('pregnancy'),
    lactating: form.conditions.includes('lactation'),
  }
}

/**
 * Трёхшаговый мастер плана (NUTRITION_UX_SPEC §3).
 *
 * Черновик автоматически сохраняется в `sessionStorage`; при смене питомца
 * компонент пересоздаётся по `key` и поднимает свой черновик.
 */
export function PlanWizard({
  patient,
  profile,
  foods,
  online,
  initialFoodId = null,
  onCancel,
  onProfileSaved,
  onPlanCreated,
  onAskChat,
}: PlanWizardProps) {
  const { t } = useTranslation()
  const [step, setStep] = useState<WizardStep>(1)
  const [form, setForm] = useState<WizardForm>(() => {
    const base = readWizardDraft(patient.id) ?? buildWizardForm(patient, profile)
    // Корм, выбранный в каталоге/библиотеке, важнее сохранённого черновика.
    return initialFoodId !== null ? { ...base, foodId: initialFoodId } : base
  })
  const [stepErrors, setStepErrors] = useState<string[]>([])
  const [preview, setPreview] = useState<EnergyPreview | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [createErrorCode, setCreateErrorCode] = useState<string | null>(null)
  const [result, setResult] = useState<FeedingPlan | null>(null)
  const headingRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    writeWizardDraft(patient.id, form)
  }, [form, patient.id])

  // U-12: при переходе между шагами переводим фокус на заголовок мастера.
  useEffect(() => {
    headingRef.current?.focus()
  }, [step])

  useEffect(() => {
    if (step !== 3 || result !== null) {
      return
    }
    if (profileStepErrors(form).length > 0) {
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setPreviewLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setPreviewError(null)
    // oxlint-disable-next-line react/set-state-in-effect
    setPreview(null)

    void previewEnergy(previewRequest(patient, form), controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) {
          setPreview(next)
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && !isAbortError(error)) {
          setPreviewError(
            t('nutrition.wizard.previewError', {
              error: errorMessage(error),
            }),
          )
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setPreviewLoading(false)
        }
      })

    return () => controller.abort()
    // Форма на шаге 3 меняется только выбором корма — расчёт не зависит от него.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [step, result, patient, t])

  function handleChange(patch: Partial<WizardForm>) {
    setForm((previous) => ({ ...previous, ...patch }))
    setStepErrors([])
  }

  function handleNext() {
    const errors =
      step === 1 ? profileStepErrors(form) : healthStepErrors(form)
    if (errors.length > 0) {
      setStepErrors(errors)
      return
    }
    setStepErrors([])
    setStep(nextWizardStep(step, form))
  }

  function handleBack() {
    setStepErrors([])
    setStep((previous) => (previous > 1 ? ((previous - 1) as WizardStep) : 1))
  }

  async function handleCreate() {
    if (form.foodId === null) {
      setCreateErrorCode(null)
      setCreateError(t('nutrition.stepResult.chooseFoodFirst'))
      return
    }
    if (!online) {
      setCreateErrorCode('network_error')
      setCreateError(t('nutrition.offline.body'))
      return
    }
    const weight = Number(form.weight)
    if (!Number.isFinite(weight) || weight <= 0) {
      setCreateErrorCode('patient_weight_required')
      setCreateError(t('nutrition.errors.patientWeightRequired'))
      return
    }

    setCreating(true)
    setCreateError(null)
    setCreateErrorCode(null)
    try {
      // План считает энергию по весу из карточки — синхронизируем его первым.
      if (patient.weight !== weight) {
        await updatePatient(patient.id, { weight })
      }

      const target = Number(form.targetWeight)
      const savedProfile = await upsertProfile(patient.id, {
        neutered: form.neutered,
        activity_level: form.activity,
        bcs: form.bcs,
        target_weight_kg:
          form.goal !== 'maintain' && Number.isFinite(target) && target > 0
            ? target
            : null,
        current_food_id: form.foodId,
        diet_type: form.dietType,
        food_allergies: form.allergies.trim() || null,
        medical_conditions: form.conditions,
        notes: form.notes.trim() || null,
      })
      onProfileSaved(savedProfile)

      const plan = await createPlan({
        patient_id: patient.id,
        food_id: form.foodId,
        meals_per_day: 2,
      })
      setResult(plan)
      onPlanCreated(plan)
      clearWizardDraft(patient.id)
    } catch (error) {
      const code = nutritionErrorCode(error)
      setCreateErrorCode(code)
      setCreateError(
        t(planErrorKey(error), { error: errorMessage(error) }),
      )
    } finally {
      setCreating(false)
    }
  }

  return (
    <section className="rounded-2xl border border-line bg-panel/40 p-4 sm:p-5">
      <header className="mb-4 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2
            ref={headingRef}
            tabIndex={-1}
            className="text-[16px] font-semibold text-ink-strong outline-none"
          >
            {t('nutrition.wizard.title')}
          </h2>
          <p className="mt-0.5 text-[11px] text-ink-muted">
            {t('nutrition.wizard.stepOf', {
              current: step,
              total: STEP_LABELS.length,
            })}
          </p>
        </div>
        <button
          type="button"
          onClick={onCancel}
          aria-label={t('nutrition.wizard.cancel')}
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-line bg-tint text-ink-muted transition-colors hover:bg-hover hover:text-ink"
        >
          <X className="h-4 w-4" />
        </button>
      </header>

      <ol className="mb-5 flex items-center gap-1.5" aria-label={t('nutrition.wizard.title')}>
        {STEP_LABELS.map((label, index) => {
          const value = (index + 1) as WizardStep
          const done = value < step
          const current = value === step
          return (
            <li key={label} className="flex min-w-0 flex-1 items-center gap-1.5">
              <span
                aria-current={current ? 'step' : undefined}
                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold ${
                  current
                    ? 'border-emerald-500/50 bg-emerald-500/15 text-accent-strong'
                    : done
                      ? 'border-emerald-500/30 bg-emerald-500/10 text-accent'
                      : 'border-line bg-tint text-ink-muted'
                }`}
              >
                {done ? <Check className="h-3.5 w-3.5" /> : value}
              </span>
              <span
                className={`truncate text-[10.5px] ${
                  current ? 'font-semibold text-ink' : 'text-ink-muted'
                }`}
              >
                {t(label)}
              </span>
              {index < STEP_LABELS.length - 1 && (
                <span className="ml-auto h-px min-w-2 flex-1 bg-line" />
              )}
            </li>
          )
        })}
      </ol>

      {step === 1 && (
        <PlanStepProfile
          patient={patient}
          form={form}
          foods={foods}
          errors={stepErrors}
          onChange={handleChange}
        />
      )}
      {step === 2 && (
        <PlanStepHealth
          form={form}
          errors={stepErrors}
          onChange={handleChange}
        />
      )}
      {step === 3 && (
        <PlanStepResult
          patient={patient}
          form={form}
          foods={foods}
          preview={preview}
          previewLoading={previewLoading}
          previewError={previewError}
          creating={creating}
          createError={createError}
          createErrorCode={createErrorCode}
          result={result}
          online={online}
          onFoodChange={(foodId) => handleChange({ foodId })}
          onCreate={() => {
            void handleCreate()
          }}
          onResultUpdated={(updated) => {
            setResult(updated)
            onPlanCreated(updated)
          }}
          onAskChat={onAskChat}
        />
      )}

      <footer className="mt-5 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-4">
        <div className="flex gap-2">
          {step > 1 && (
            <button
              type="button"
              onClick={handleBack}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              {t('nutrition.wizard.back')}
            </button>
          )}
          <button
            type="button"
            onClick={onCancel}
            className="inline-flex min-h-11 items-center rounded-xl border border-line bg-tint px-3.5 text-[12px] font-medium text-ink-muted transition-colors hover:bg-hover hover:text-ink"
          >
            {t('nutrition.wizard.cancel')}
          </button>
        </div>

        <div className="flex items-center gap-2">
          <span className="hidden text-[10px] text-ink-faint sm:inline">
            {t('nutrition.wizard.draftAuto')}
          </span>
          {step < 3 && (
            <button
              type="button"
              onClick={handleNext}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
            >
              {t('nutrition.wizard.next')}
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
          {step === 3 && result && (
            <button
              type="button"
              onClick={onCancel}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
            >
              <Check className="h-3.5 w-3.5" />
              {t('nutrition.wizard.done')}
            </button>
          )}
          {creating && (
            <Loader2 className="h-4 w-4 animate-spin text-ink-muted" />
          )}
        </div>
      </footer>
    </section>
  )
}
