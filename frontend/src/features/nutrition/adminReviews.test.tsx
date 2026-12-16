import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import type { NutritionReview, ReviewContext } from './types'
import { AdminDashboard, adminTabsFor } from '../../components/AdminDashboard'
import { AdminI18nProvider } from '../../components/AdminI18nProvider'
import {
  REVIEW_COMMENT_MAX,
  REVIEW_PAGE_SIZE,
  REVIEW_SLA_HOURS,
  ReviewContextModal,
  ReviewQueueView,
  countReviewKinds,
  decisionCommentError,
  filterReviews,
  loadReviewContext,
  reviewAgeHours,
  reviewContextAgeYears,
  reviewErrorKey,
  reviewHasNext,
  reviewKind,
  reviewPageCount,
  reviewSlaState,
  submitReviewDecision,
} from '../../components/AdminNutritionReviews'
import { ApiError } from '../../lib/nutrition'

const { decideReviewMock, getReviewContextMock } = vi.hoisted(() => ({
  decideReviewMock: vi.fn(),
  getReviewContextMock: vi.fn(),
}))

vi.mock('../../lib/nutrition', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../lib/nutrition')>()
  return {
    ...actual,
    decideReview: decideReviewMock,
    getReviewContext: getReviewContextMock,
    listReviewQueue: vi.fn(),
  }
})

const PLAN_REVIEW: NutritionReview = {
  id: 11,
  plan_id: 7,
  recipe_id: null,
  patient_id: 3,
  status: 'pending',
  comment: null,
  reviewer_id: null,
  rules_version: '2026.12',
  created_at: '2026-12-09T10:00:00Z',
  resolved_at: null,
}

const RECIPE_REVIEW: NutritionReview = {
  id: 12,
  plan_id: null,
  recipe_id: 4,
  patient_id: 5,
  status: 'pending',
  comment: 'Проверить кальций',
  reviewer_id: null,
  rules_version: '2026.12',
  created_at: '2026-12-09T11:00:00Z',
  resolved_at: null,
}

const PLAN_CONTEXT: ReviewContext = {
  review: PLAN_REVIEW,
  history: [
    {
      id: 1,
      status: 'changes_requested',
      comment: 'Уточните вес питомца.',
      reviewer_id: 9,
      created_at: '2026-12-01T10:00:00Z',
      resolved_at: '2026-12-01T12:00:00Z',
    },
    {
      id: 2,
      status: 'pending',
      comment: null,
      reviewer_id: null,
      created_at: '2026-12-09T10:00:00Z',
      resolved_at: null,
    },
  ],
  patient: {
    id: 3,
    name: 'Бобик',
    species: 'dog',
    breed: 'Лабрадор',
    birth_date: '2020-01-01',
    weight: 24.5,
    known_allergies: 'Курица',
    chronic_conditions: 'ХБП',
  },
  profile: {
    neutered: true,
    activity_level: 'moderate',
    bcs: 5,
    mcs: null,
    target_weight_kg: 22,
    diet_type: 'commercial',
    food_allergies: 'Говядина',
    medical_conditions: ['ckd'],
    notes: 'Пьёт мало воды',
    current_food_id: 10,
  },
  plan: {
    id: 7,
    patient_id: 3,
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
    vet_review_required: true,
    safety_flags: ['vet_review_required'],
    explanation: 'План требует согласования.',
    sources: ['fediaf-2021'],
    rules_version: '2026.12',
    created_at: '2026-12-09T09:00:00Z',
    valid_until: null,
    items: [
      {
        food_id: 10,
        food_brand: 'Acana',
        food_name: 'Adult Dog',
        role: 'main',
        grams_per_day: 90,
        kcal_per_day: 315,
        meals_per_day: 2,
        schedule: ['08:00', '20:00'],
        notes: 'Делить на два приёма',
      },
    ],
  },
  recipe: null,
}

const RECIPE_CONTEXT: ReviewContext = {
  ...PLAN_CONTEXT,
  review: RECIPE_REVIEW,
  patient: { ...PLAN_CONTEXT.patient, id: 5, name: 'Мурка', species: 'cat' },
  plan: null,
  recipe: {
    id: 4,
    patient_id: 5,
    name: 'Курица с рисом',
    status: 'submitted',
    is_active: false,
    total_kcal: 480,
    total_grams: 200,
    nutrients: { kcal: 480, protein: 24.5 },
    adequacy: {
      findings: [
        {
          code: 'taurine_gap',
          severity: 'critical',
          nutrient: 'taurine',
          message_ru: 'Таурин ниже нормы для кошек.',
          action_ru: 'Обсудите с ветеринаром-нутрициологом.',
        },
      ],
      nutrient_data_incomplete: true,
      activation_allowed: false,
      vet_review_required: true,
    },
    kcal_per_day: 590,
    grams_per_day: 245,
    meals_per_day: 2,
    cooking_loss: 0.1,
    rules_version: '2026.12',
    reviewer_id: null,
    reviewed_at: null,
    review_comment: null,
    created_at: '2026-12-09T09:00:00Z',
    updated_at: '2026-12-09T09:00:00Z',
    items: [
      {
        ingredient_id: 1,
        ingredient_name_ru: 'Курица',
        ingredient_name_en: 'Chicken',
        grams: 100,
        state: 'raw',
        note: 'Без кожи',
      },
    ],
  },
}

function render(element: ReactElement): string {
  return renderToStaticMarkup(element)
}

beforeAll(async () => {
  await i18n.changeLanguage('ru')
})

beforeEach(() => {
  getReviewContextMock.mockReset()
})

describe('вкладка админки', () => {
  it('видна только ревьюеру', () => {
    const reviewerTabs = adminTabsFor(true).map((tab) => tab.value)
    const regularTabs = adminTabsFor(false).map((tab) => tab.value)

    expect(reviewerTabs).toContain('nutrition')
    expect(regularTabs).not.toContain('nutrition')
    expect(regularTabs).toEqual(['requests', 'users', 'analytics'])
  })

  it('рендерит пункт «Нутрициология» только при флаге ревьюера', () => {
    const reviewerHtml = render(
      createElement(
        AdminI18nProvider,
        null,
        createElement(AdminDashboard, {
          onClose: vi.fn(),
          isNutritionReviewer: true,
        }),
      ),
    )
    expect(reviewerHtml).toContain('Нутрициология')

    const regularHtml = render(
      createElement(
        AdminI18nProvider,
        null,
        createElement(AdminDashboard, {
          onClose: vi.fn(),
          isNutritionReviewer: false,
        }),
      ),
    )
    expect(regularHtml).not.toContain('Нутрициология')
    expect(regularHtml).toContain('Заявки')
  })
})

describe('ReviewQueueView', () => {
  it('показывает планы и рецепты с типом, пациентом и действиями', () => {
    const html = render(
      createElement(ReviewQueueView, {
        reviews: [PLAN_REVIEW, RECIPE_REVIEW],
        counts: { plans: 1, recipes: 1 },
        total: 2,
        kind: 'all',
        loading: false,
        error: null,
      }),
    )

    expect(html).toContain('План кормления')
    expect(html).toContain('План #7')
    expect(html).toContain('Домашний рацион')
    expect(html).toContain('Рецепт #4')
    expect(html).toContain('Питомец #3')
    expect(html).toContain('Проверить кальций')
    expect(html).toContain('Одобрить')
    expect(html).toContain('На правки')
    expect(html).toContain('Отклонить')
    expect(html).toContain('Подробнее')
  })

  it('показывает пустую очередь и ошибку', () => {
    const emptyHtml = render(
      createElement(ReviewQueueView, {
        reviews: [],
        counts: { plans: 0, recipes: 0 },
        total: 0,
        kind: 'all',
        loading: false,
        error: null,
      }),
    )
    expect(emptyHtml).toContain('Очередь пуста')

    const errorHtml = render(
      createElement(ReviewQueueView, {
        reviews: [PLAN_REVIEW],
        counts: { plans: 1, recipes: 0 },
        total: 1,
        kind: 'all',
        loading: false,
        error: 'Нет доступа',
      }),
    )
    expect(errorHtml).toContain('Нет доступа')
  })

  it('фильтрует очередь по типу и считает типы', () => {
    expect(filterReviews([PLAN_REVIEW, RECIPE_REVIEW], 'plan')).toEqual([
      PLAN_REVIEW,
    ])
    expect(filterReviews([PLAN_REVIEW, RECIPE_REVIEW], 'recipe')).toEqual([
      RECIPE_REVIEW,
    ])
    expect(countReviewKinds([PLAN_REVIEW, RECIPE_REVIEW])).toEqual({
      plans: 1,
      recipes: 1,
    })
    expect(reviewPageCount(0)).toBe(1)
    expect(reviewPageCount(REVIEW_PAGE_SIZE)).toBe(1)
    expect(reviewPageCount(REVIEW_PAGE_SIZE + 1)).toBe(2)
    expect(reviewHasNext(REVIEW_PAGE_SIZE + 1, 0)).toBe(true)
    expect(reviewHasNext(REVIEW_PAGE_SIZE, 0)).toBe(false)

    const html = render(
      createElement(ReviewQueueView, {
        reviews: [PLAN_REVIEW, RECIPE_REVIEW],
        counts: { plans: 1, recipes: 1 },
        total: 2,
        kind: 'recipe',
        loading: false,
        error: null,
      }),
    )
    expect(html).toContain('Домашний рацион')
    expect(html).not.toContain('План кормления')
  })
})

describe('контекст ревью (U-06)', () => {
  it('загружает контекст через getReviewContext', async () => {
    getReviewContextMock.mockResolvedValueOnce(PLAN_CONTEXT)

    const result = await loadReviewContext(PLAN_REVIEW.id)

    expect(getReviewContextMock).toHaveBeenCalledWith(PLAN_REVIEW.id)
    expect(result.patient.name).toBe('Бобик')
  })

  it('показывает контекст плана: питомца, профиль, план и историю', () => {
    const html = render(
      createElement(ReviewContextModal, {
        review: PLAN_REVIEW,
        context: PLAN_CONTEXT,
        loading: false,
        error: null,
        onClose: vi.fn(),
      }),
    )

    expect(html).toContain('Контекст ревью')
    expect(html).toContain('Бобик')
    expect(html).toContain('Собака')
    expect(html).toContain('Лабрадор')
    expect(html).toContain('Курица')
    expect(html).toContain('ХБП')
    expect(html).toContain('Профиль питания')
    expect(html).toContain('5/9')
    expect(html).toContain('Средняя')
    expect(html).toContain('Промышленный')
    expect(html).toContain('ХБП')
    expect(html).toContain('Пьёт мало воды')
    expect(html).toContain('План кормления')
    expect(html).toContain('План требует согласования.')
    expect(html).toContain('Acana · Adult Dog')
    expect(html).toContain('08:00, 20:00')
    expect(html).toContain('Делить на два приёма')
    expect(html).toContain('История ревью')
    expect(html).toContain('Уточните вес питомца.')
    expect(html).toContain('Ревьюер #9')
    expect(html).toContain('Закрыть')
    expect(html).not.toMatch(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/)
    expect(reviewContextAgeYears('2020-01-01', new Date(2026, 5, 1))).toBe(6)
  })

  it('показывает контекст рецепта: состав, nutrients и adequacy', () => {
    const html = render(
      createElement(ReviewContextModal, {
        review: RECIPE_REVIEW,
        context: RECIPE_CONTEXT,
        loading: false,
        error: null,
        onClose: vi.fn(),
      }),
    )

    expect(html).toContain('Домашний рацион')
    expect(html).toContain('Курица с рисом')
    expect(html).toContain('На ревью')
    expect(html).toContain('Нутриенты')
    expect(html).toContain('белок')
    expect(html).toContain('Данные об ингредиентах неполные.')
    expect(html).toContain('Таурин ниже нормы для кошек.')
    expect(html).toContain('Курица')
    expect(html).toContain('Сырое')
    expect(html).toContain('Без кожи')
    expect(html).not.toContain('План кормления')
  })

  it('показывает загрузку и ошибку контекста', () => {
    const loadingHtml = render(
      createElement(ReviewContextModal, {
        review: PLAN_REVIEW,
        context: null,
        loading: true,
        error: null,
        onClose: vi.fn(),
      }),
    )
    expect(loadingHtml).toContain('Загружаю контекст ревью…')
    expect(loadingHtml).toContain('animate-spin')

    const errorHtml = render(
      createElement(ReviewContextModal, {
        review: PLAN_REVIEW,
        context: null,
        loading: false,
        error: 'Нет доступа к контексту',
        onClose: vi.fn(),
      }),
    )
    expect(errorHtml).toContain('Нет доступа к контексту')
    expect(errorHtml).toContain('role="alert"')
    expect(errorHtml).toContain('Закрыть')
  })
})

describe('SLA и тип ревью', () => {
  it('определяет тип по plan_id/recipe_id', () => {
    expect(reviewKind(PLAN_REVIEW)).toBe('plan')
    expect(reviewKind(RECIPE_REVIEW)).toBe('recipe')
  })

  it('считает возраст и подсвечивает SLA 48 ч', () => {
    const now = Date.parse('2026-12-10T00:00:00Z')
    expect(reviewAgeHours('2026-12-08T00:00:00Z', now)).toBe(REVIEW_SLA_HOURS)
    expect(reviewSlaState('2026-12-09T22:00:00Z', now)).toBe('ok')
    expect(reviewSlaState('2026-12-08T12:00:00Z', now)).toBe('warning')
    expect(reviewSlaState('2026-12-08T00:00:00Z', now)).toBe('overdue')
    expect(reviewAgeHours('не-дата', now)).toBe(0)
  })
})

describe('решения ревьюера', () => {
  it('требует комментарий для правок и отклонения', () => {
    expect(decisionCommentError('changes_requested', '   ')).toBe('required')
    expect(decisionCommentError('rejected', '')).toBe('required')
    expect(decisionCommentError('approved', '')).toBeNull()
    expect(
      decisionCommentError('rejected', 'x'.repeat(REVIEW_COMMENT_MAX + 1)),
    ).toBe('too_long')
  })

  it('approve вызывает decideReview с очищенным комментарием', async () => {
    decideReviewMock.mockResolvedValueOnce({
      ...PLAN_REVIEW,
      status: 'approved',
    })

    await submitReviewDecision(PLAN_REVIEW.id, 'approved', '  проверено  ')

    expect(decideReviewMock).toHaveBeenCalledWith(PLAN_REVIEW.id, {
      decision: 'approved',
      comment: 'проверено',
    })
  })

  it('не отправляет changes_requested без комментария', async () => {
    decideReviewMock.mockClear()

    await expect(
      submitReviewDecision(PLAN_REVIEW.id, 'changes_requested', '  '),
    ).rejects.toThrow('decision_comment_required')

    expect(decideReviewMock).not.toHaveBeenCalled()
  })

  it('объясняет self-review, конфликт состояния и 404', () => {
    expect(reviewErrorKey(new ApiError(403, 'self_review_forbidden'))).toBe(
      'admin.nutrition.errors.selfReview',
    )
    expect(reviewErrorKey(new ApiError(409, 'review_not_pending'))).toBe(
      'admin.nutrition.errors.invalidState',
    )
    expect(reviewErrorKey(new ApiError(404, 'not_found'))).toBe(
      'admin.nutrition.errors.notFound',
    )
    expect(reviewErrorKey(new ApiError(500, 'server_error'))).toBeNull()
    expect(reviewErrorKey(new Error('network'))).toBeNull()
  })
})
