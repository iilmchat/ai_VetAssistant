import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import type { Patient } from '../../types'
import type {
  FeedingPlan,
  Food,
  NutritionProfile,
} from './types'
import { Overview, overviewWarningCodes } from './Overview'
import { PlanCard } from './PlanCard'
import { BcsScale, bcsZone } from './BcsScale'
import { WarningBanner } from './WarningBanner'
import { NutritionPage } from './NutritionPage'
import {
  activationNoticeKey,
  PlanStepResult,
  planErrorKey,
} from './PlanStepResult'
import {
  buildWizardForm,
  healthStepErrors,
  nextWizardStep,
  profileStepErrors,
} from './PlanWizard'

vi.mock('../../lib/nutrition', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../lib/nutrition')>()
  return {
    ...actual,
    activatePlan: vi.fn(),
    submitPlanReview: vi.fn(),
    getProfile: vi.fn(),
    listPlans: vi.fn(),
    listFoods: vi.fn(),
  }
})

const PATIENT: Patient = {
  id: 1,
  name: 'Бобик',
  species: 'dog',
  breed: 'Лабрадор',
  birth_date: '2020-01-01',
  weight: 24.5,
  known_allergies: null,
  chronic_conditions: null,
  age_years: 6,
  created_at: '2026-01-01T10:00:00Z',
  updated_at: '2026-01-01T10:00:00Z',
}

const PROFILE: NutritionProfile = {
  id: 1,
  patient_id: 1,
  neutered: true,
  activity_level: 'moderate',
  bcs: 5,
  mcs: null,
  target_weight_kg: 22,
  current_food_id: 10,
  diet_type: 'commercial',
  food_allergies: null,
  medical_conditions: [],
  notes: null,
  created_at: '2026-01-01T10:00:00Z',
  updated_at: '2026-01-01T10:00:00Z',
}

const FOOD: Food = {
  id: 10,
  brand: 'Acana',
  product_name: 'Adult Dog',
  species: 'dog',
  life_stage: 'adult',
  form: 'dry',
  is_complete: false,
  guaranteed_analysis: { protein: 27 },
  kcal_me_per_kg: 4000,
  ingredients: null,
  aafco_statement: null,
  source: 'manual',
  source_id: null,
  source_url: null,
  license: null,
  last_verified_at: null,
  confidence: null,
  created_at: '2026-01-01T10:00:00Z',
}

const PLAN: FeedingPlan = {
  id: 7,
  patient_id: 1,
  version: 2,
  status: 'draft',
  rer_kcal: 394,
  mer_kcal: 590,
  mer_factor: 1.4,
  kcal_target_min: 590,
  kcal_target_max: 670,
  water_ml_min: 500,
  water_ml_max: 600,
  bcs: 5,
  target_weight_kg: 22,
  vet_review_required: false,
  safety_flags: ['not_complete_food'],
  explanation: 'Ориентировочная потребность рассчитана по массе.',
  sources: ['WSAVA Global Nutrition Guidelines'],
  created_at: '2026-12-01T10:00:00Z',
  valid_until: null,
  items: [
    {
      id: 1,
      food_id: 10,
      role: 'main',
      grams_per_day: 90,
      kcal_per_day: 630,
      meals_per_day: 2,
      schedule: ['08:00', '20:00'],
      notes: null,
    },
  ],
}

function render(element: ReactElement): string {
  return renderToStaticMarkup(element)
}

beforeAll(async () => {
  await i18n.changeLanguage('ru')
})

describe('Overview', () => {
  it('рендерит профиль, текущий план, флаги и дисклеймер', () => {
    const html = render(
      createElement(Overview, {
        patient: PATIENT,
        profile: PROFILE,
        plan: PLAN,
        foods: [FOOD],
        loading: false,
        error: null,
        online: true,
        onRetry: vi.fn(),
        onEditProfile: vi.fn(),
        onCreatePlan: vi.fn(),
        onPlanUpdated: vi.fn(),
      }),
    )

    expect(html).toContain('Профиль питомца')
    expect(html).toContain('Бобик')
    expect(html).toContain('Текущий план')
    expect(html).toContain('Acana · Adult Dog')
    expect(html).toContain('неполнорационный')
    expect(html).toContain('WSAVA Global Nutrition Guidelines')
    expect(html).toContain('Не является ветеринарным назначением')
    expect(html).toContain('Активировать')
    expect(html).toContain('Скачать')
  })

  it('показывает пустое состояние без плана', () => {
    const html = render(
      createElement(Overview, {
        patient: PATIENT,
        profile: PROFILE,
        plan: null,
        foods: [],
        loading: false,
        error: null,
        online: true,
        onRetry: vi.fn(),
        onEditProfile: vi.fn(),
        onCreatePlan: vi.fn(),
        onPlanUpdated: vi.fn(),
      }),
    )

    expect(html).toContain('Плана пока нет')
    expect(html).toContain('Составить план')
  })

  it('показывает skeleton при загрузке и offline-баннер без сети', () => {
    const html = render(
      createElement(Overview, {
        patient: PATIENT,
        profile: null,
        plan: null,
        foods: [],
        loading: true,
        error: null,
        online: false,
        onRetry: vi.fn(),
        onEditProfile: vi.fn(),
        onCreatePlan: vi.fn(),
        onPlanUpdated: vi.fn(),
      }),
    )

    expect(html).toContain('animate-pulse')
    expect(html).toContain('Нет сети')
  })

  it('выводит review_required для черновика с ветфлагом', () => {
    const codes = overviewWarningCodes({
      ...PLAN,
      vet_review_required: true,
    })

    expect(codes).toContain('vet_review_required')
    expect(codes).toContain('review_required')
    expect(codes).toContain('not_complete_food')
  })
})

describe('NutritionPage', () => {
  it('без питомца показывает empty state с CTA создать карточку', () => {
    const html = render(
      createElement(NutritionPage, {
        patients: [],
        activePatientId: null,
        onSelectPatient: vi.fn(),
        onCreatePatient: vi.fn(),
      }),
    )

    expect(html).toContain('Сначала выберите питомца')
    expect(html).toContain('Создать карточку')
  })

  it('показывает доступные табы без заглушки «Скоро»', () => {
    const html = render(
      createElement(NutritionPage, {
        patients: [PATIENT],
        activePatientId: 1,
        onSelectPatient: vi.fn(),
        onCreatePatient: vi.fn(),
      }),
    )

    expect(html).toContain('role="tablist"')
    expect(html).toContain('aria-selected="true"')
    expect(html).toContain('Каталог')
    expect(html).toContain('aria-disabled="false"')
    expect(html).not.toContain('Скоро')
  })
})

describe('мастер плана', () => {
  it('проходит шаги 1 → 2 → 3 с валидацией', () => {
    const empty = buildWizardForm(PATIENT, null)
    expect(profileStepErrors(empty)).toContain(
      'nutrition.stepProfile.errors.bcs',
    )
    expect(nextWizardStep(1, empty)).toBe(1)

    const filled = { ...empty, bcs: 5 }
    expect(profileStepErrors(filled)).toEqual([])
    expect(nextWizardStep(1, filled)).toBe(2)
    expect(nextWizardStep(2, filled)).toBe(3)

    const withCondition = {
      ...filled,
      conditions: ['ckd'],
      acknowledge: false,
    }
    expect(healthStepErrors(withCondition)).toEqual([
      'nutrition.stepHealth.ackRequired',
    ])
    expect(nextWizardStep(2, withCondition)).toBe(2)
    expect(
      nextWizardStep(2, { ...withCondition, acknowledge: true }),
    ).toBe(3)
  })

  it('требует целевой вес меньше текущего при снижении', () => {
    const form = {
      ...buildWizardForm(PATIENT, null),
      bcs: 6,
      goal: 'lose' as const,
      targetWeight: '25',
    }

    expect(profileStepErrors(form)).toContain(
      'nutrition.stepProfile.errors.targetLose',
    )
  })

  it('показывает понятную ошибку missing_calories', () => {
    expect(planErrorKey({ code: 'missing_calories' })).toBe(
      'nutrition.stepResult.missingCalories',
    )

    const html = render(
      createElement(PlanStepResult, {
        patient: PATIENT,
        form: { ...buildWizardForm(PATIENT, PROFILE), foodId: 10 },
        foods: [FOOD],
        preview: null,
        previewLoading: false,
        previewError: null,
        creating: false,
        createError:
          'Не удалось определить калорийность корма. Укажите ккал/кг.',
        createErrorCode: 'missing_calories',
        result: null,
        online: true,
        onFoodChange: vi.fn(),
        onCreate: vi.fn(),
        onResultUpdated: vi.fn(),
      }),
    )

    expect(html).toContain('Не хватает калорийности корма')
    expect(html).toContain('Укажите ккал/кг')
  })

  it('понимает 409 review_required и блокирует активацию черновика', () => {
    expect(activationNoticeKey({ code: 'review_required' })).toBe(
      'nutrition.stepResult.reviewRequired',
    )

    const html = render(
      createElement(PlanCard, {
        plan: {
          ...PLAN,
          vet_review_required: true,
          status: 'draft',
        },
        foods: [FOOD],
        onActivate: vi.fn(),
        canActivate: false,
        activateHint: 'Нужно согласовать с ветеринаром',
      }),
    )

    expect(html).toContain('Нужно ревью')
    expect(html).toContain('disabled')
  })
})

describe('BcsScale', () => {
  it('подсвечивает выбранное значение и использует aria-pressed', () => {
    const html = render(
      createElement(BcsScale, { value: 4, onChange: vi.fn() }),
    )

    expect(html).toContain('aria-pressed="true"')
    expect(html).toContain('Выбрано: 4 из 9.')
    expect(html).toContain('min-h-11')
    expect(html).toContain('role="group"')
  })

  it('переключает подсветку на другое значение', () => {
    const html = render(
      createElement(BcsScale, { value: 7, onChange: vi.fn() }),
    )

    expect(html).toContain('Выбрано: 7 из 9.')
    expect(html).toContain('aria-label="BCS 7 из 9"')
    const pressed = html.match(/aria-pressed="true"/g) ?? []
    expect(pressed).toHaveLength(1)
  })

  it('раскладывает BCS по текстовым зонам', () => {
    expect(bcsZone(2)).toBe('underweight')
    expect(bcsZone(4)).toBe('ideal')
    expect(bcsZone(6)).toBe('overweight')
    expect(bcsZone(9)).toBe('obese')
    expect(bcsZone(null)).toBeNull()
  })
})

describe('WarningBanner', () => {
  it('критичный вариант имеет role alert и несворачиваемый текст', () => {
    const html = render(
      createElement(WarningBanner, {
        variant: 'critical',
        title: 'Нужно согласовать с ветеринаром',
        text: 'План является ориентиром.',
      }),
    )

    expect(html).toContain('role="alert"')
    expect(html).toContain('План является ориентиром.')
  })
})

describe('переводы питания', () => {
  it('интерполируют счётчики приёмов и состояний', () => {
    expect(i18n.t('nutrition.plan.mealsValue', { count: 2 })).toContain('2')
    expect(
      i18n.t('nutrition.stepHealth.selectedCount', { count: 3 }),
    ).toContain('3')
    expect(i18n.t('nutrition.wizard.stepOf', { current: 1, total: 3 })).toBe(
      'Шаг 1 из 3',
    )
  })
})
