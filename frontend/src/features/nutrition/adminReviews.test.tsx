import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import i18n from '../../i18n'
import type { NutritionReview } from './types'
import { AdminDashboard, adminTabsFor } from '../../components/AdminDashboard'
import { AdminI18nProvider } from '../../components/AdminI18nProvider'
import {
  REVIEW_COMMENT_MAX,
  REVIEW_PAGE_SIZE,
  REVIEW_SLA_HOURS,
  ReviewQueueView,
  countReviewKinds,
  decisionCommentError,
  filterReviews,
  reviewAgeHours,
  reviewErrorKey,
  reviewHasNext,
  reviewKind,
  reviewPageCount,
  reviewSlaState,
  submitReviewDecision,
} from '../../components/AdminNutritionReviews'
import { ApiError } from '../../lib/nutrition'

const { decideReviewMock } = vi.hoisted(() => ({
  decideReviewMock: vi.fn(),
}))

vi.mock('../../lib/nutrition', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../lib/nutrition')>()
  return {
    ...actual,
    decideReview: decideReviewMock,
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

function render(element: ReactElement): string {
  return renderToStaticMarkup(element)
}

beforeAll(async () => {
  await i18n.changeLanguage('ru')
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
