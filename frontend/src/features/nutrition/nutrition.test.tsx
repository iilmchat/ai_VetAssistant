import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import en from '../../locales/en.json'
import ru from '../../locales/ru.json'
import type { Patient } from '../../types'
import { ApiError, submitPlanReview } from '../../lib/nutrition'
import type {
  FeedingPlan,
  Food,
  NutritionProfile,
  NutritionReview,
  Recipe,
} from './types'
import {
  ActiveRecipeCard,
  Overview,
  PlanReviewSection,
  canActivatePlan,
  canSubmitPlanReview,
  latestPlanReview,
  openRecipesTab,
  overviewWarningCodes,
  planReviewErrorKey,
  planReviewStatusKey,
  submitPlanForReview,
} from './Overview'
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
    listPlanReviews: vi.fn(),
    listRecipes: vi.fn(),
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

const PENDING_REVIEW: NutritionReview = {
  id: 11,
  plan_id: 7,
  recipe_id: null,
  patient_id: 1,
  status: 'pending',
  comment: null,
  reviewer_id: null,
  rules_version: '2026.12',
  created_at: '2026-12-09T10:00:00Z',
  resolved_at: null,
}

const APPROVED_REVIEW: NutritionReview = {
  ...PENDING_REVIEW,
  id: 12,
  status: 'approved',
  comment: 'План одобрен, следите за весом.',
  reviewer_id: 5,
  created_at: '2026-12-10T10:00:00Z',
  resolved_at: '2026-12-10T12:00:00Z',
}

const ACTIVE_RECIPE: Recipe = {
  id: 4,
  patient_id: 1,
  name: 'Курица с рисом',
  status: 'approved',
  is_active: true,
  total_kcal: 480,
  total_grams: 200,
  nutrients: { kcal: 480 },
  adequacy: {
    findings: [],
    nutrient_data_incomplete: false,
    activation_allowed: true,
    vet_review_required: true,
  },
  kcal_per_day: 590,
  grams_per_day: 245,
  meals_per_day: 2,
  cooking_loss: 0,
  rules_version: '2026.12',
  reviewer_id: 5,
  reviewed_at: '2026-12-10T12:00:00Z',
  review_comment: null,
  created_at: '2026-12-01T10:00:00Z',
  updated_at: '2026-12-01T10:00:00Z',
  items: [],
}

function render(element: ReactElement): string {
  return renderToStaticMarkup(element)
}

function translationKeys(value: unknown, prefix = ''): string[] {
  if (typeof value !== 'object' || value === null) {
    return [prefix]
  }
  return Object.entries(value)
    .flatMap(([key, child]) =>
      translationKeys(child, prefix ? `${prefix}.${key}` : key),
    )
    .sort()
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

describe('U-04 клиническое ревью плана', () => {
  it('отправка на ревью вызывает submitPlanReview и возвращает ревью', async () => {
    const submitMock = vi.mocked(submitPlanReview)
    submitMock.mockClear()
    submitMock.mockResolvedValueOnce(PENDING_REVIEW)

    const result = await submitPlanForReview(PLAN.id)

    expect(submitMock).toHaveBeenCalledWith(PLAN.id)
    expect(result).toEqual({ ok: true, review: PENDING_REVIEW })
  })

  it('показывает статус pending, комментарий и дату ревью', () => {
    const html = render(
      createElement(PlanReviewSection, {
        plan: { ...PLAN, vet_review_required: true },
        review: { ...PENDING_REVIEW, comment: 'Проверьте количество кальция.' },
        online: true,
        onSubmit: vi.fn(),
      }),
    )

    expect(html).toContain('Клиническое ревью')
    expect(html).toContain('На ревью')
    expect(html).toContain('Проверьте количество кальция.')
    expect(html).toContain('09.12.2026')
    expect(html).not.toContain('Отправить на ревью')
    expect(planReviewStatusKey('changes_requested')).toBe(
      'nutrition.review.changesRequested',
    )
    expect(planReviewStatusKey('rejected')).toBe('nutrition.review.rejected')
  })

  it('approved разрешает активацию ветфлагового черновика', () => {
    const flagged: FeedingPlan = { ...PLAN, vet_review_required: true }

    expect(canActivatePlan(flagged, null, true)).toBe(false)
    expect(canActivatePlan(flagged, PENDING_REVIEW, true)).toBe(false)
    expect(canActivatePlan(flagged, APPROVED_REVIEW, true)).toBe(true)
    expect(canActivatePlan(flagged, APPROVED_REVIEW, false)).toBe(false)
    expect(
      canActivatePlan({ ...PLAN, vet_review_required: false }, null, true),
    ).toBe(true)

    const html = render(
      createElement(Overview, {
        patient: PATIENT,
        profile: PROFILE,
        plan: flagged,
        foods: [FOOD],
        loading: false,
        error: null,
        online: true,
        onRetry: vi.fn(),
        onEditProfile: vi.fn(),
        onCreatePlan: vi.fn(),
        onPlanUpdated: vi.fn(),
        reviews: [PENDING_REVIEW, APPROVED_REVIEW],
      }),
    )

    expect(html).toContain('Одобрен')
    expect(html).toContain('План одобрен, следите за весом.')
    expect(html).toContain('10.12.2026')
  })

  it('ветфлаговый черновик без approve: отправка доступна, активация disabled', () => {
    const flagged: FeedingPlan = { ...PLAN, vet_review_required: true }

    expect(canSubmitPlanReview(flagged, null, true)).toBe(true)
    expect(canSubmitPlanReview(flagged, PENDING_REVIEW, true)).toBe(false)
    expect(canSubmitPlanReview(flagged, APPROVED_REVIEW, true)).toBe(false)
    expect(canSubmitPlanReview(flagged, null, false)).toBe(false)
    expect(
      canSubmitPlanReview({ ...flagged, status: 'active' }, null, true),
    ).toBe(false)

    const reviewHtml = render(
      createElement(PlanReviewSection, {
        plan: flagged,
        review: null,
        online: true,
        onSubmit: vi.fn(),
      }),
    )
    expect(reviewHtml).toContain('Не отправлен')
    expect(reviewHtml).toContain('Отправить на ревью')

    const cardHtml = render(
      createElement(PlanCard, {
        plan: flagged,
        foods: [FOOD],
        onActivate: vi.fn(),
        canActivate: canActivatePlan(flagged, null, true),
        activateHint: 'Активация недоступна до одобрения клинического ревью.',
      }),
    )
    expect(cardHtml).toContain('disabled')
    expect(cardHtml).toContain(
      'Активация недоступна до одобрения клинического ревью.',
    )
  })

  it('ошибки 403/409/404 понятны и не бросают исключение', async () => {
    expect(planReviewErrorKey(new ApiError(403, 'forbidden'))).toBe(
      'nutrition.review.errors.forbidden',
    )
    expect(planReviewErrorKey(new ApiError(409, 'conflict'))).toBe(
      'nutrition.review.errors.conflict',
    )
    expect(planReviewErrorKey(new ApiError(404, 'not_found'))).toBe(
      'nutrition.review.errors.notFound',
    )
    expect(planReviewErrorKey(new Error('boom'))).toBe(
      'nutrition.review.errors.generic',
    )

    const submitMock = vi.mocked(submitPlanReview)
    submitMock.mockClear()
    submitMock.mockRejectedValueOnce(new ApiError(409, 'conflict'))

    const result = await submitPlanForReview(PLAN.id)

    expect(result).toEqual({
      ok: false,
      errorKey: 'nutrition.review.errors.conflict',
    })
  })

  it('выбирает последнее ревью по created_at и id', () => {
    const older = { ...PENDING_REVIEW, id: 20, created_at: '2026-12-01T10:00:00Z' }
    const newer = { ...APPROVED_REVIEW, id: 19, created_at: '2026-12-02T10:00:00Z' }
    const sameTimeLower = {
      ...PENDING_REVIEW,
      id: 21,
      created_at: newer.created_at,
    }
    const foreign = {
      ...PENDING_REVIEW,
      id: 99,
      plan_id: 123,
      created_at: '2026-12-05T10:00:00Z',
    }

    expect(latestPlanReview([older, newer, sameTimeLower, foreign], 7)).toEqual(
      sameTimeLower,
    )
    expect(latestPlanReview([], 7)).toBeNull()
  })
})

describe('U-05 активный домашний рацион', () => {
  it('показывает активный рецепт отдельно от плана и открывает рецепты', () => {
    const onOpenRecipes = vi.fn()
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
        onOpenRecipes,
        reviews: [],
        activeRecipe: ACTIVE_RECIPE,
      }),
    )

    expect(html).toContain('Текущий план')
    expect(html).toContain('Активный домашний рацион')
    expect(html).toContain('Курица с рисом')
    expect(html).toContain('590')
    expect(html).toContain('245')
    expect(html).toContain('Одобрен')
    expect(html).toContain('Активация разрешена')
    expect(html).toContain('Открыть рецепты')
    expect(html).toContain('показаны отдельно')

    openRecipesTab(onOpenRecipes)
    expect(onOpenRecipes).toHaveBeenCalledTimes(1)
  })

  it('показывает предупреждение adequacy, если активация запрещена', () => {
    const html = render(
      createElement(ActiveRecipeCard, {
        recipe: {
          ...ACTIVE_RECIPE,
          adequacy: {
            ...ACTIVE_RECIPE.adequacy,
            activation_allowed: false,
            nutrient_data_incomplete: true,
          },
        },
        onOpenRecipes: vi.fn(),
      }),
    )

    expect(html).toContain('Активация недоступна')
    expect(html).toContain('Данные об ингредиентах неполные')
  })

  it('без активного рецепта блок не показывается', () => {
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
        activeRecipe: null,
        reviews: [],
      }),
    )

    expect(html).not.toContain('Активный домашний рацион')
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
  it('наборы ключей review, activeRecipe и overview совпадают в ru и en', () => {
    expect(translationKeys(ru.nutrition.review)).toEqual(
      translationKeys(en.nutrition.review),
    )
    expect(translationKeys(ru.nutrition.activeRecipe)).toEqual(
      translationKeys(en.nutrition.activeRecipe),
    )
    expect(translationKeys(ru.nutrition.overview)).toEqual(
      translationKeys(en.nutrition.overview),
    )
    expect(translationKeys(ru.nutrition.review)).toContain(
      'errors.conflict',
    )
    expect(translationKeys(ru.nutrition.activeRecipe)).toContain(
      'openRecipes',
    )
  })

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
