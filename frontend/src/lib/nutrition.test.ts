import { afterEach, describe, expect, it, vi } from 'vitest'
import type {
  FeedingPlan,
  Food,
  NutritionProfile,
  NutritionReview,
} from '../features/nutrition/types'
import { setAuthToken } from './api'
import {
  activatePlan,
  ApiError,
  buildQuery,
  createFood,
  createPlan,
  decideReview,
  deleteFood,
  getFood,
  getPlan,
  getProfile,
  listFoods,
  listPlanReviews,
  listPlans,
  listReviewQueue,
  patchProfile,
  previewEnergy,
  submitPlanReview,
  updateFood,
  upsertProfile,
} from './nutrition'

const BASE = 'http://127.0.0.1:8000'

const profile: NutritionProfile = {
  id: 1,
  patient_id: 7,
  neutered: true,
  activity_level: 'moderate',
  bcs: 5,
  mcs: null,
  target_weight_kg: null,
  current_food_id: null,
  diet_type: 'commercial',
  food_allergies: null,
  medical_conditions: [],
  notes: null,
  created_at: '2026-12-09T10:00:00Z',
  updated_at: '2026-12-09T10:00:00Z',
}

const food: Food = {
  id: 3,
  brand: 'Royal',
  product_name: 'Canin Adult',
  species: 'dog',
  life_stage: 'adult',
  form: 'dry',
  is_complete: true,
  guaranteed_analysis: { protein: 25, fat: 12, moisture: 8 },
  kcal_me_per_kg: 3500,
  ingredients: null,
  aafco_statement: null,
  source: 'manual',
  source_id: null,
  source_url: null,
  license: null,
  last_verified_at: null,
  confidence: null,
  created_at: '2026-12-09T10:00:00Z',
}

const plan: FeedingPlan = {
  id: 9,
  patient_id: 7,
  version: 1,
  status: 'draft',
  rer_kcal: 394,
  mer_kcal: 590,
  mer_factor: 1.5,
  kcal_target_min: 590,
  kcal_target_max: 670,
  water_ml_min: 500,
  water_ml_max: 600,
  bcs: 5,
  target_weight_kg: null,
  vet_review_required: false,
  safety_flags: [],
  explanation: 'Ориентировочный план',
  sources: ['WSAVA'],
  created_at: '2026-12-09T10:00:00Z',
  valid_until: null,
  items: [
    {
      id: 1,
      food_id: 3,
      role: 'main',
      grams_per_day: 90,
      kcal_per_day: 630,
      meals_per_day: 2,
      schedule: ['08:00', '20:00'],
      notes: null,
    },
  ],
}

const review: NutritionReview = {
  id: 4,
  plan_id: 9,
  recipe_id: null,
  patient_id: 7,
  status: 'pending',
  comment: null,
  reviewer_id: null,
  rules_version: '2026.12',
  created_at: '2026-12-09T10:00:00Z',
  resolved_at: null,
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function stubFetch(payload: unknown, status = 200) {
  const fetchMock = vi.fn().mockResolvedValue(jsonResponse(payload, status))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
  setAuthToken(null)
})

describe('buildQuery', () => {
  it('пропускает undefined и null, сохраняет 0 и false', () => {
    expect(
      buildQuery({
        query: 'royal',
        missing: undefined,
        empty: null,
        zero: 0,
        active: false,
      }),
    ).toBe('?query=royal&zero=0&active=false')
  })

  it('кодирует ключи и значения через encodeURIComponent', () => {
    expect(buildQuery({ 'query text': 'корм для кошек' })).toBe(
      '?query%20text=%D0%BA%D0%BE%D1%80%D0%BC%20%D0%B4%D0%BB%D1%8F%20%D0%BA%D0%BE%D1%88%D0%B5%D0%BA',
    )
  })

  it('возвращает пустую строку без значений', () => {
    expect(buildQuery({ a: undefined, b: null })).toBe('')
    expect(buildQuery({})).toBe('')
  })
})

describe('nutritionFetch', () => {
  it('GET передаёт Bearer-токен и Accept-заголовок', async () => {
    const fetchMock = stubFetch(profile)
    setAuthToken('jwt-token')

    await expect(getProfile(7)).resolves.toEqual(profile)

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe(`${BASE}/v1/nutrition/profiles/7`)
    expect((init as RequestInit).method).toBeUndefined()
    const headers = new Headers((init as RequestInit).headers)
    expect(headers.get('Authorization')).toBe('Bearer jwt-token')
    expect(headers.get('Accept')).toBe('application/json')
  })

  it('POST сериализует тело в JSON и ставит Content-Type', async () => {
    const fetchMock = stubFetch(food, 201)
    const payload = {
      brand: 'Royal',
      product_name: 'Canin Adult',
      species: 'dog' as const,
      life_stage: 'adult' as const,
      form: 'dry' as const,
    }

    await createFood(payload)

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe(`${BASE}/v1/nutrition/foods`)
    expect((init as RequestInit).method).toBe('POST')
    expect(new Headers((init as RequestInit).headers).get('Content-Type')).toBe(
      'application/json',
    )
    expect(JSON.parse(String((init as RequestInit).body))).toEqual(payload)
  })

  it('PATCH отправляет только изменённые поля', async () => {
    const fetchMock = stubFetch(profile)

    await patchProfile(7, { bcs: 6 })

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe(`${BASE}/v1/nutrition/profiles/7`)
    expect((init as RequestInit).method).toBe('PATCH')
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ bcs: 6 })
  })

  it('DELETE на 204 возвращает undefined', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteFood(3)).resolves.toBeUndefined()

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe(`${BASE}/v1/nutrition/foods/3`)
    expect((init as RequestInit).method).toBe('DELETE')
    expect((init as RequestInit).body).toBeUndefined()
  })

  it('204 на любом эндпоинте не пытается читать JSON', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteFood(42)).resolves.toBeUndefined()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('ошибки API', () => {
  it.each([
    [401, 'unauthorized'],
    [403, 'reviewer_required'],
    [404, 'not_found'],
    [409, 'review_required'],
    [422, 'missing_calories'],
  ])('статус %i с кодом %s превращается в ApiError', async (status, code) => {
    stubFetch({ detail: code }, status)

    const error = await getProfile(7).catch((reason: unknown) => reason)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status, code, detail: code })
  })

  it('422 с массивом ошибок валидации получает code validation_error', async () => {
    stubFetch(
      { detail: [{ loc: ['body', 'bcs'], msg: 'must be between 1 and 9' }] },
      422,
    )

    const error = await getProfile(7).catch((reason: unknown) => reason)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({
      status: 422,
      code: 'validation_error',
      detail: 'must be between 1 and 9',
    })
  })

  it('без detail подставляет код по статусу', async () => {
    stubFetch({}, 404)

    const error = await getProfile(7).catch((reason: unknown) => reason)

    expect(error).toMatchObject({ status: 404, code: 'not_found' })
    expect((error as ApiError).detail.length).toBeGreaterThan(0)
  })

  it('сетевой сбой превращается в ApiError status 0 / network_error', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockRejectedValue(new TypeError('Failed to fetch')),
    )

    const error = await getProfile(7).catch((reason: unknown) => reason)

    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 0, code: 'network_error' })
  })

  it('AbortError пробрасывается без обёртки', async () => {
    const abort = new Error('aborted')
    abort.name = 'AbortError'
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(abort))

    await expect(getProfile(7)).rejects.toBe(abort)
  })
})

describe('все эндпоинты используют правильные path и method', () => {
  interface EndpointCase {
    name: string
    run: () => Promise<unknown>
    path: string
    method: string
    body?: unknown
  }

  const cases: EndpointCase[] = [
    {
      name: 'getProfile',
      run: () => getProfile(7),
      path: '/v1/nutrition/profiles/7',
      method: 'GET',
    },
    {
      name: 'upsertProfile',
      run: () => upsertProfile(7, { neutered: true }),
      path: '/v1/nutrition/profiles/7',
      method: 'PUT',
      body: { neutered: true },
    },
    {
      name: 'patchProfile',
      run: () => patchProfile(7, { bcs: 5 }),
      path: '/v1/nutrition/profiles/7',
      method: 'PATCH',
      body: { bcs: 5 },
    },
    {
      name: 'previewEnergy',
      run: () => previewEnergy({ species: 'dog', weight_kg: 10 }),
      path: '/v1/nutrition/energy/preview',
      method: 'POST',
      body: { species: 'dog', weight_kg: 10 },
    },
    {
      name: 'listFoods',
      run: () =>
        listFoods({ query: 'royal canin', species: 'dog', limit: 10, offset: 0 }),
      path: '/v1/nutrition/foods?query=royal%20canin&species=dog&limit=10&offset=0',
      method: 'GET',
    },
    {
      name: 'getFood',
      run: () => getFood(3),
      path: '/v1/nutrition/foods/3',
      method: 'GET',
    },
    {
      name: 'createFood',
      run: () =>
        createFood({
          brand: 'Royal',
          product_name: 'Canin Adult',
          species: 'dog',
          life_stage: 'adult',
          form: 'dry',
        }),
      path: '/v1/nutrition/foods',
      method: 'POST',
      body: {
        brand: 'Royal',
        product_name: 'Canin Adult',
        species: 'dog',
        life_stage: 'adult',
        form: 'dry',
      },
    },
    {
      name: 'updateFood',
      run: () => updateFood(3, { kcal_me_per_kg: 3600 }),
      path: '/v1/nutrition/foods/3',
      method: 'PATCH',
      body: { kcal_me_per_kg: 3600 },
    },
    {
      name: 'deleteFood',
      run: () => deleteFood(3),
      path: '/v1/nutrition/foods/3',
      method: 'DELETE',
    },
    {
      name: 'createPlan',
      run: () => createPlan({ patient_id: 7, food_id: 3 }),
      path: '/v1/nutrition/plans',
      method: 'POST',
      body: { patient_id: 7, food_id: 3 },
    },
    {
      name: 'listPlans',
      run: () => listPlans(7, { limit: 5, offset: 10 }),
      path: '/v1/nutrition/plans?patient_id=7&limit=5&offset=10',
      method: 'GET',
    },
    {
      name: 'getPlan',
      run: () => getPlan(9),
      path: '/v1/nutrition/plans/9',
      method: 'GET',
    },
    {
      name: 'activatePlan',
      run: () => activatePlan(9),
      path: '/v1/nutrition/plans/9/activate',
      method: 'POST',
    },
    {
      name: 'submitPlanReview',
      run: () => submitPlanReview(9),
      path: '/v1/nutrition/plans/9/review',
      method: 'POST',
      body: { plan_id: 9 },
    },
    {
      name: 'listPlanReviews',
      run: () => listPlanReviews(9),
      path: '/v1/nutrition/plans/9/reviews',
      method: 'GET',
    },
    {
      name: 'listReviewQueue',
      run: () => listReviewQueue({ limit: 20, offset: 0 }),
      path: '/v1/nutrition/reviews/queue?limit=20&offset=0',
      method: 'GET',
    },
    {
      name: 'decideReview',
      run: () => decideReview(4, { decision: 'approved', comment: 'ok' }),
      path: '/v1/nutrition/reviews/4/decide',
      method: 'POST',
      body: { decision: 'approved', comment: 'ok' },
    },
  ]

  it.each(cases)('$name: $method $path', async ({ run, path, method, body }) => {
    const fetchMock = stubFetch(
      method === 'DELETE' ? undefined : { message: 'ok' },
      method === 'DELETE' ? 204 : 200,
    )

    await run()

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe(`${BASE}${path}`)
    const effectiveMethod =
      method === 'GET' ? (init as RequestInit).method ?? 'GET' : (init as RequestInit).method
    expect(effectiveMethod).toBe(method)
    if (body === undefined) {
      expect((init as RequestInit).body).toBeUndefined()
    } else {
      expect(JSON.parse(String((init as RequestInit).body))).toEqual(body)
    }
  })

  it('listPlans и listFoods разбирают пагинацию', async () => {
    stubFetch({ items: [food], total: 1, limit: 5, offset: 10 })
    const page = await listFoods({ limit: 5, offset: 10 })
    expect(page.items).toHaveLength(1)
    expect(page.total).toBe(1)
    expect(page.limit).toBe(5)
    expect(page.offset).toBe(10)

    stubFetch({ items: [plan], total: 1, limit: 5, offset: 10 })
    const plans = await listPlans(7, { limit: 5, offset: 10 })
    expect(plans.items[0]?.items[0]?.grams_per_day).toBe(90)
  })

  it('списки ревью возвращают историю и очередь', async () => {
    stubFetch({ items: [review], total: 1 })
    const history = await listPlanReviews(9)
    expect(history.items[0]?.status).toBe('pending')

    stubFetch({ items: [review], total: 1 })
    const queue = await listReviewQueue()
    expect(queue.total).toBe(1)
  })
})
