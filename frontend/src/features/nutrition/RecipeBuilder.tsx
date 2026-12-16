/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowLeft,
  CheckCircle2,
  Loader2,
  Plus,
  Save,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import type { Patient } from '../../types'
import {
  activateRecipe,
  createRecipe,
  listIngredients,
  searchIngredients,
  submitRecipe,
  updateRecipe,
} from '../../lib/nutrition'
import { errorMessage, isAbortError, uid } from '../../lib/utils'
import type {
  Ingredient,
  NutritionReview,
  Recipe,
  RecipeCreate,
  RecipeItemInput,
  RecipeItemState,
  RecipePatch,
} from './types'
import { RecipeItemRow, isValidRecipeGrams } from './RecipeItemRow'
import type { RecipeItemDraft } from './RecipeItemRow'
import { RecipeAdequacy } from './RecipeAdequacy'
import { RecipeReviewStatus } from './RecipeReviewStatus'
import { formatNutritionNumber } from './PlanCard'
import { WarningBanner } from './WarningBanner'
import type { WarningVariant } from './WarningBanner'

/** Строка рецепта в состоянии конструктора (граммы ещё не число). */
export interface RecipeBuilderItem {
  key: string
  ingredient_id: number
  grams: string
  state: RecipeItemState
}

/** Минимальные данные для детерминированного расчёта итогов. */
export interface RecipeComputationItem {
  ingredient_id: number
  grams: number
  state: RecipeItemState
}

/** Итоги рецепта, которые показывает конструктор. */
export interface RecipeDraftTotals {
  kcal: number
  grams: number
  dmPercent: number | null
  proteinPercentDm: number | null
  fatPercentDm: number | null
  caP: number | null
  taurine: number | null
  arachidonic: number | null
  water: number | null
  incomplete: boolean
}

export interface RecipeBuilderProps {
  patient: Patient
  recipe?: Recipe | null
  online: boolean
  /** Предзагруженный каталог (например, в тестах). */
  ingredients?: Ingredient[]
  onBack: () => void
  onSaved?: (recipe: Recipe) => void
}

/** Код ошибки API питания (duck-typing: работает и с `ApiError`). */
export function recipeErrorCode(error: unknown): string | null {
  if (
    typeof error === 'object' &&
    error !== null &&
    'code' in error &&
    typeof (error as { code?: unknown }).code === 'string'
  ) {
    return (error as { code: string }).code
  }
  return null
}

/** Понятный ключ перевода для ошибок рецепта, включая 409-коды. */
export function recipeErrorKey(error: unknown): string {
  const code = recipeErrorCode(error)
  switch (code) {
    case 'review_required':
      return 'nutrition.recipes.errors.reviewRequired'
    case 'nutrient_data_incomplete':
      return 'nutrition.recipes.errors.nutrientDataIncomplete'
    case 'recipe_approved_immutable':
      return 'nutrition.recipes.errors.approvedImmutable'
    case 'recipe_not_editable':
      return 'nutrition.recipes.errors.notEditable'
    case 'recipe_not_submittable':
      return 'nutrition.recipes.errors.notSubmittable'
    case 'duplicate_ingredient':
      return 'nutrition.recipes.errors.duplicateIngredient'
    case 'ingredient_not_found':
      return 'nutrition.recipes.errors.ingredientNotFound'
    case 'patient_weight_required':
      return 'nutrition.errors.patientWeightRequired'
    case 'network_error':
      return 'nutrition.errors.network'
    case 'forbidden':
      return 'nutrition.errors.forbidden'
    case 'unauthorized':
      return 'nutrition.errors.unauthorized'
    case 'not_found':
      return 'nutrition.errors.notFound'
    case 'validation_error':
      return 'nutrition.errors.validationError'
    case 'server_error':
      return 'nutrition.errors.serverError'
    default:
      return 'nutrition.recipes.errors.generic'
  }
}

function nutrientValue(value: number | null | undefined): number | null {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return null
  }
  return value >= 0 ? value : null
}

function knownTotal(
  items: RecipeComputationItem[],
  byId: Map<number, Ingredient>,
  field: keyof Ingredient['nutrients'],
): number | null {
  let total = 0
  for (const item of items) {
    const ingredient = byId.get(item.ingredient_id)
    const value = nutrientValue(ingredient?.nutrients[field])
    if (value === null) {
      return null
    }
    total += (item.grams * value) / 100
  }
  return total
}

function partialTotal(
  items: RecipeComputationItem[],
  byId: Map<number, Ingredient>,
  field: keyof Ingredient['nutrients'],
): number {
  let total = 0
  for (const item of items) {
    const ingredient = byId.get(item.ingredient_id)
    const value = nutrientValue(ingredient?.nutrients[field])
    if (value !== null) {
      total += (item.grams * value) / 100
    }
  }
  return total
}

/**
 * Итоги рецепта для панели конструктора (NUTRITION_UX_SPEC §6.4 п. 3).
 *
 * Неполные данные не подменяются нулём: поле остаётся `null`, а `incomplete`
 * сигнализирует, что активация и ревью требуют уточнения.
 */
export function computeRecipeTotals(
  items: RecipeComputationItem[],
  ingredients: Ingredient[],
  cookingLoss = 0,
): RecipeDraftTotals {
  const byId = new Map(ingredients.map((item) => [item.id, item]))
  const valid = items.filter(
    (item) => Number.isFinite(item.grams) && item.grams > 0,
  )
  const grams = valid.reduce((sum, item) => sum + item.grams, 0)
  const incomplete =
    valid.some((item) => !byId.has(item.ingredient_id)) ||
    valid.some((item) => {
      const ingredient = byId.get(item.ingredient_id)
      return (
        ingredient !== undefined &&
        (nutrientValue(ingredient.nutrients.kcal) === null ||
          nutrientValue(ingredient.nutrients.protein) === null ||
          nutrientValue(ingredient.nutrients.fat) === null)
      )
    })

  const lossFactor = 1 - Math.min(Math.max(cookingLoss, 0), 0.5)
  const protein = knownTotal(valid, byId, 'protein')
  const fat = knownTotal(valid, byId, 'fat')
  const water = knownTotal(valid, byId, 'water')
  const calcium = knownTotal(valid, byId, 'calcium')
  const phosphorus = knownTotal(valid, byId, 'phosphorus')
  const dryMatter =
    water !== null && grams > 0 ? Math.max(grams - water, 0) : null

  return {
    kcal: partialTotal(valid, byId, 'kcal'),
    grams,
    dmPercent: dryMatter !== null && grams > 0 ? (dryMatter / grams) * 100 : null,
    proteinPercentDm:
      protein !== null && dryMatter !== null && dryMatter > 0
        ? ((protein * lossFactor) / dryMatter) * 100
        : null,
    fatPercentDm:
      fat !== null && dryMatter !== null && dryMatter > 0
        ? ((fat * lossFactor) / dryMatter) * 100
        : null,
    caP:
      calcium !== null && phosphorus !== null && phosphorus > 0
        ? calcium / phosphorus
        : null,
    taurine: knownTotal(valid, byId, 'taurine'),
    arachidonic: knownTotal(valid, byId, 'arachidonic_acid'),
    water,
    incomplete,
  }
}

/** Добавить ингредиент, не допуская дубликата (контракт API). */
export function addRecipeItem(
  items: RecipeBuilderItem[],
  ingredient: Ingredient,
  state: RecipeItemState = 'raw',
  grams = '100',
): RecipeBuilderItem[] {
  if (items.some((item) => item.ingredient_id === ingredient.id)) {
    return items
  }
  return [
    ...items,
    {
      key: uid(),
      ingredient_id: ingredient.id,
      grams,
      state,
    },
  ]
}

/** Название ингредиента на языке интерфейса. */
export function ingredientLabel(
  ingredient: Ingredient,
  language: string,
): string {
  if (language.startsWith('en')) {
    return ingredient.name_en || ingredient.name_ru
  }
  return ingredient.name_ru || ingredient.name_en
}

interface Notice {
  variant: WarningVariant
  title: string
  text: string
}

function mergeIngredients(
  previous: Ingredient[],
  next: Ingredient[],
): Ingredient[] {
  if (next.length === 0) {
    return previous
  }
  const byId = new Map(previous.map((item) => [item.id, item]))
  for (const ingredient of next) {
    byId.set(ingredient.id, ingredient)
  }
  return [...byId.values()]
}

function toBuilderItem(item: RecipeItemInput, index: number): RecipeBuilderItem {
  return {
    key: `saved-${index}-${item.ingredient_id}`,
    ingredient_id: item.ingredient_id,
    grams: String(item.grams),
    state: item.state ?? 'raw',
  }
}

/** Активация разрешена только для одобренного и полного рецепта. */
export function canActivateRecipe(
  recipe: Recipe | null,
  online: boolean,
): boolean {
  return (
    recipe !== null &&
    recipe.status === 'approved' &&
    recipe.adequacy.activation_allowed &&
    online &&
    !recipe.is_active
  )
}

/**
 * Конструктор домашнего рациона (NUTRITION_UX_SPEC §6.4, Design v2 §4.8).
 *
 * Черновик сохраняется через `POST/PATCH`, порции и adequacy считает backend.
 * Активация доступна только для `approved` и при `activation_allowed`.
 */
export function RecipeBuilder({
  patient,
  recipe = null,
  online,
  ingredients,
  onBack,
  onSaved,
}: RecipeBuilderProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [current, setCurrent] = useState<Recipe | null>(recipe)
  const [name, setName] = useState(recipe?.name ?? '')
  const [meals, setMeals] = useState(String(recipe?.meals_per_day ?? 2))
  const [cookingLoss, setCookingLoss] = useState(
    String(recipe?.cooking_loss ?? 0),
  )
  const [method, setMethod] = useState<RecipeItemState>(
    recipe?.items.some((item) => item.state === 'cooked') ? 'cooked' : 'raw',
  )
  const [items, setItems] = useState<RecipeBuilderItem[]>(() =>
    (recipe?.items ?? []).map((item, index) =>
      toBuilderItem(
        {
          ingredient_id: item.ingredient_id,
          grams: item.grams,
          state: item.state,
          note: item.note,
        },
        index,
      ),
    ),
  )

  const [catalog, setCatalog] = useState<Ingredient[]>(ingredients ?? [])
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<Ingredient[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)

  const [reviews, setReviews] = useState<NutritionReview[]>([])
  const [saving, setSaving] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [activating, setActivating] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)

  useEffect(() => {
    if (ingredients !== undefined) {
      return
    }
    const controller = new AbortController()
    listIngredients({ limit: 200, signal: controller.signal })
      .then((page) => setCatalog((previous) => mergeIngredients(previous, page.items)))
      .catch(() => undefined)
    return () => controller.abort()
  }, [ingredients])

  useEffect(() => {
    const trimmed = query.trim()
    if (!online || trimmed.length < 2) {
      // oxlint-disable-next-line react/set-state-in-effect
      setResults([])
      // oxlint-disable-next-line react/set-state-in-effect
      setSearching(false)
      return
    }
    const controller = new AbortController()
    const timer = setTimeout(() => {
      setSearching(true)
      setSearchError(null)
      searchIngredients(trimmed, 10, controller.signal)
        .then((page) => {
          setResults(page.items)
          setCatalog((previous) => mergeIngredients(previous, page.items))
        })
        .catch((cause: unknown) => {
          if (!isAbortError(cause)) {
            setSearchError(errorMessage(cause))
          }
        })
        .finally(() => setSearching(false))
    }, 250)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query, online])

  const ingredientById = new Map(catalog.map((item) => [item.id, item]))
  const editable =
    current === null ||
    current.status === 'draft' ||
    current.status === 'changes_requested'
  const approved = current?.status === 'approved'
  const lockedHint = approved
    ? t('nutrition.recipes.builder.immutableHint')
    : t('nutrition.recipes.builder.lockedHint')

  const computationItems: RecipeComputationItem[] = items
    .map((item) => ({
      ingredient_id: item.ingredient_id,
      grams: Number(item.grams),
      state: item.state,
    }))
    .filter((item) => Number.isFinite(item.grams) && item.grams > 0)
  const totals = computeRecipeTotals(
    computationItems,
    catalog,
    Number(cookingLoss.replace(',', '.')) || 0,
  )

  const displayItems: RecipeItemDraft[] = items.map((item) => {
    const ingredient = ingredientById.get(item.ingredient_id)
    return {
      ...item,
      name: ingredient
        ? ingredientLabel(ingredient, language)
        : t('nutrition.recipes.item.ingredientFallback', {
            id: item.ingredient_id,
          }),
    }
  })

  const canActivate = canActivateRecipe(current, online)
  const kcalPerDay = current?.kcal_per_day ?? null
  const gramsPerDay = current?.grams_per_day ?? null
  const activationHint = !online
    ? t('nutrition.offline.body')
    : current?.is_active
      ? t('nutrition.recipes.builder.alreadyActive')
      : current?.status !== 'approved'
        ? t('nutrition.recipes.builder.activateApprovedHint')
        : !current.adequacy.activation_allowed
          ? t('nutrition.recipes.builder.activateIncompleteHint')
          : null

  function handleMethodChange(next: RecipeItemState) {
    setMethod(next)
    setCookingLoss(next === 'cooked' ? '0.2' : '0')
    setItems((previous) =>
      previous.map((item) => ({ ...item, state: next })),
    )
  }

  function handleAdd(ingredient: Ingredient) {
    if (!editable) {
      return
    }
    if (items.some((item) => item.ingredient_id === ingredient.id)) {
      setFormError(t('nutrition.recipes.errors.duplicateIngredient'))
      return
    }
    setCatalog((previous) => mergeIngredients(previous, [ingredient]))
    setItems((previous) => addRecipeItem(previous, ingredient, method))
    setQuery('')
    setResults([])
    setFormError(null)
  }

  function handleRemove(key: string) {
    setItems((previous) => previous.filter((item) => item.key !== key))
  }

  function buildPayload(): RecipeCreate | null {
    const trimmed = name.trim()
    const mealsNumber = Number(meals)
    const lossNumber = Number(cookingLoss.replace(',', '.'))
    if (!trimmed) {
      setFormError(t('nutrition.recipes.errors.nameRequired'))
      return null
    }
    if (items.length === 0) {
      setFormError(t('nutrition.recipes.errors.itemsRequired'))
      return null
    }
    if (!Number.isInteger(mealsNumber) || mealsNumber < 1 || mealsNumber > 6) {
      setFormError(t('nutrition.recipes.errors.mealsRange'))
      return null
    }
    if (!Number.isFinite(lossNumber) || lossNumber < 0 || lossNumber > 0.5) {
      setFormError(t('nutrition.recipes.errors.cookingLossRange'))
      return null
    }
    const payloadItems: RecipeItemInput[] = []
    for (const item of items) {
      if (!isValidRecipeGrams(item.grams)) {
        setFormError(t('nutrition.recipes.errors.gramsRequired'))
        return null
      }
      payloadItems.push({
        ingredient_id: item.ingredient_id,
        grams: Number(item.grams),
        state: item.state,
      })
    }
    return {
      patient_id: patient.id,
      name: trimmed,
      items: payloadItems,
      meals_per_day: mealsNumber,
      cooking_loss: lossNumber,
    }
  }

  async function saveCurrent(): Promise<Recipe | null> {
    if (!editable || saving) {
      return null
    }
    const payload = buildPayload()
    if (!payload) {
      return null
    }
    setSaving(true)
    setActionError(null)
    setNotice(null)
    try {
      let saved: Recipe
      if (current !== null) {
        const patch: RecipePatch = {
          name: payload.name,
          items: payload.items,
          meals_per_day: payload.meals_per_day,
          cooking_loss: payload.cooking_loss,
        }
        saved = await updateRecipe(current.id, patch)
      } else {
        saved = await createRecipe(payload)
      }
      setCurrent(saved)
      setItems(
        saved.items.map((item, index) =>
          toBuilderItem(
            {
              ingredient_id: item.ingredient_id,
              grams: item.grams,
              state: item.state,
              note: item.note,
            },
            index,
          ),
        ),
      )
      setFormError(null)
      setNotice({
        variant: 'info',
        title: t('nutrition.recipes.builder.savedTitle'),
        text: t('nutrition.recipes.builder.savedBody'),
      })
      onSaved?.(saved)
      return saved
    } catch (cause) {
      setActionError(t(recipeErrorKey(cause)))
      return null
    } finally {
      setSaving(false)
    }
  }

  async function handleSubmit() {
    if (submitting || !editable) {
      return
    }
    setSubmitting(true)
    try {
      const saved = await saveCurrent()
      if (saved === null) {
        return
      }
      const review = await submitRecipe(saved.id)
      setReviews((previous) => [review, ...previous])
      const nextRecipe: Recipe = { ...saved, status: 'submitted' }
      setCurrent(nextRecipe)
      onSaved?.(nextRecipe)
      setNotice({
        variant: 'info',
        title: t('nutrition.recipes.builder.submittedTitle'),
        text: t('nutrition.recipes.builder.submittedBody'),
      })
    } catch (cause) {
      setActionError(t(recipeErrorKey(cause)))
    } finally {
      setSubmitting(false)
    }
  }

  async function handleActivate() {
    if (current === null || activating || !canActivate) {
      return
    }
    setActivating(true)
    setActionError(null)
    try {
      const updated = await activateRecipe(current.id)
      setCurrent(updated)
      onSaved?.(updated)
      setNotice({
        variant: 'info',
        title: t('nutrition.recipes.builder.activatedTitle'),
        text: t('nutrition.recipes.builder.activatedBody'),
      })
    } catch (cause) {
      setActionError(t(recipeErrorKey(cause)))
    } finally {
      setActivating(false)
    }
  }

  const metric =
    'rounded-xl border border-line-soft bg-tint px-2.5 py-2'
  const metricLabel =
    'text-[9.5px] uppercase tracking-wide text-ink-muted'
  const metricValue = 'mt-0.5 text-[12.5px] font-semibold text-ink'

  return (
    <div className="space-y-3.5">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={onBack}
            aria-label={t('nutrition.recipes.builder.back')}
            className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-xl border border-line bg-tint text-ink-muted transition-colors hover:bg-hover hover:text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
          </button>
          <div className="min-w-0">
            <h2 className="truncate text-[14px] font-semibold text-ink-strong">
              {current
                ? t('nutrition.recipes.builder.editTitle')
                : t('nutrition.recipes.builder.createTitle')}
            </h2>
            <p className="truncate text-[10.5px] text-ink-muted">
              {patient.name}
            </p>
          </div>
        </div>
        {!editable && (
          <span className="rounded-full border border-line bg-tint px-2 py-0.5 text-[10px] text-ink-muted">
            {lockedHint}
          </span>
        )}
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
          title={t('nutrition.recipes.errors.title')}
          text={actionError}
        />
      )}
      {formError && (
        <div id="recipe-form-error">
          <WarningBanner
            variant="warning"
            title={t('nutrition.recipes.errors.title')}
            text={formError}
          />
        </div>
      )}
      {notice && (
        <WarningBanner
          variant={notice.variant}
          title={notice.title}
          text={notice.text}
        />
      )}

      <section
        aria-label={t('nutrition.recipes.builder.settings')}
        className="rounded-2xl border border-line bg-panel/70 p-3.5 sm:p-4"
      >
        <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
          <Sparkles className="h-4 w-4 text-accent-icon" />
          {t('nutrition.recipes.builder.settings')}
        </h3>
        <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
          <label htmlFor="recipe-name" className="sm:col-span-2">
            <span className={metricLabel}>
              {t('nutrition.recipes.builder.name')}
            </span>
            <input
              id="recipe-name"
              type="text"
              value={name}
              maxLength={200}
              disabled={!editable}
              aria-invalid={formError !== null}
              aria-describedby={formError ? 'recipe-form-error' : undefined}
              placeholder={t('nutrition.recipes.builder.namePlaceholder')}
              onChange={(event) => setName(event.target.value)}
              className="mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40 disabled:opacity-50"
            />
          </label>

          <label htmlFor="recipe-meals">
            <span className={metricLabel}>
              {t('nutrition.recipes.builder.meals')}
            </span>
            <input
              id="recipe-meals"
              type="number"
              inputMode="numeric"
              min={1}
              max={6}
              step={1}
              value={meals}
              disabled={!editable}
              aria-invalid={formError !== null}
              aria-describedby={formError ? 'recipe-form-error' : undefined}
              onChange={(event) => setMeals(event.target.value)}
              className="mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40 disabled:opacity-50"
            />
          </label>

          <label htmlFor="recipe-cooking-loss">
            <span className={metricLabel}>
              {t('nutrition.recipes.builder.cookingLoss')}
            </span>
            <input
              id="recipe-cooking-loss"
              type="number"
              inputMode="decimal"
              min={0}
              max={0.5}
              step={0.05}
              value={cookingLoss}
              disabled={!editable}
              aria-invalid={formError !== null}
              aria-describedby={formError ? 'recipe-form-error' : undefined}
              onChange={(event) => setCookingLoss(event.target.value)}
              className="mt-1 min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40 disabled:opacity-50"
            />
            <span className="mt-0.5 block text-[10px] text-ink-faint">
              {t('nutrition.recipes.builder.cookingLossHint')}
            </span>
          </label>

          <div className="sm:col-span-2">
            <span className={metricLabel}>
              {t('nutrition.recipes.builder.method')}
            </span>
            <div
              role="group"
              aria-label={t('nutrition.recipes.builder.method')}
              className="mt-1 flex gap-1.5"
            >
              <button
                type="button"
                aria-pressed={method === 'raw'}
                disabled={!editable}
                onClick={() => handleMethodChange('raw')}
                className={`inline-flex min-h-11 flex-1 items-center justify-center rounded-xl border text-[11.5px] font-medium transition-colors disabled:opacity-50 ${
                  method === 'raw'
                    ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                    : 'border-line bg-tint text-ink-soft hover:bg-hover'
                }`}
              >
                {t('nutrition.recipes.item.raw')}
              </button>
              <button
                type="button"
                aria-pressed={method === 'cooked'}
                disabled={!editable}
                onClick={() => handleMethodChange('cooked')}
                className={`inline-flex min-h-11 flex-1 items-center justify-center rounded-xl border text-[11.5px] font-medium transition-colors disabled:opacity-50 ${
                  method === 'cooked'
                    ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                    : 'border-line bg-tint text-ink-soft hover:bg-hover'
                }`}
              >
                {t('nutrition.recipes.item.cooked')}
              </button>
            </div>
          </div>
        </div>
      </section>

      <section
        aria-label={t('nutrition.recipes.builder.ingredients')}
        className="rounded-2xl border border-line bg-panel/70 p-3.5 sm:p-4"
      >
        <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
          <Search className="h-4 w-4 text-accent-icon" />
          {t('nutrition.recipes.builder.ingredients')}
        </h3>

        <label htmlFor="recipe-ingredient-search" className="mt-2 block">
          <span className="sr-only">
            {t('nutrition.recipes.builder.searchLabel')}
          </span>
          <input
            id="recipe-ingredient-search"
            type="search"
            value={query}
            disabled={!editable || !online}
            placeholder={t('nutrition.recipes.builder.searchPlaceholder')}
            aria-label={t('nutrition.recipes.builder.searchLabel')}
            onChange={(event) => setQuery(event.target.value)}
            className="min-h-11 w-full rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors placeholder:text-ink-faint focus:border-emerald-500/40 disabled:opacity-50"
          />
        </label>

        {searching && (
          <p
            role="status"
            aria-live="polite"
            className="mt-1.5 flex items-center gap-1.5 text-[11px] text-ink-muted"
          >
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            {t('nutrition.recipes.builder.searching')}
          </p>
        )}
        {searchError && (
          <p role="alert" className="mt-1.5 text-[11px] text-danger">
            {searchError}
          </p>
        )}
        {!searching &&
          !searchError &&
          query.trim().length >= 2 &&
          results.length === 0 && (
            <p className="mt-1.5 text-[11px] text-ink-muted">
              {t('nutrition.recipes.builder.noResults')}
            </p>
          )}

        {results.length > 0 && (
          <ul className="mt-2 max-h-64 space-y-1 overflow-y-auto">
            {results.map((ingredient) => {
              const added = items.some(
                (item) => item.ingredient_id === ingredient.id,
              )
              return (
                <li
                  key={ingredient.id}
                  className="flex flex-wrap items-center gap-2 rounded-lg border border-line-soft bg-tint px-2.5 py-1.5"
                >
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[12px] font-medium text-ink">
                      {ingredientLabel(ingredient, language)}
                    </p>
                    <p className="truncate text-[10px] text-ink-muted">
                      {ingredient.category}
                      {ingredient.is_supplement
                        ? ` · ${t('nutrition.recipes.builder.supplement')}`
                        : ''}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleAdd(ingredient)}
                    disabled={added || !editable}
                    className="inline-flex min-h-11 items-center gap-1 rounded-lg border border-line bg-panel px-2.5 text-[11px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-45"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    {t('nutrition.recipes.builder.add')}
                  </button>
                </li>
              )
            })}
          </ul>
        )}

        <div className="mt-3">
          <div className="flex items-center justify-between gap-2">
            <h4 className="text-[10px] font-semibold uppercase tracking-[0.12em] text-ink-muted">
              {t('nutrition.recipes.builder.composition')}
            </h4>
            <span className="text-[10px] text-ink-faint">
              {t('nutrition.recipes.builder.itemsCount', {
                count: items.length,
              })}
            </span>
          </div>
          {displayItems.length === 0 ? (
            <p className="mt-1.5 rounded-xl border border-dashed border-line px-3 py-3 text-[11.5px] text-ink-muted">
              {t('nutrition.recipes.builder.noItems')}
            </p>
          ) : (
            <ul className="mt-1.5 space-y-1.5">
              {displayItems.map((item) => (
                <RecipeItemRow
                  key={item.key}
                  item={item}
                  disabled={!editable}
                  onGramsChange={(value) =>
                    setItems((previous) =>
                      previous.map((row) =>
                        row.key === item.key ? { ...row, grams: value } : row,
                      ),
                    )
                  }
                  onStateChange={(state) =>
                    setItems((previous) =>
                      previous.map((row) =>
                        row.key === item.key ? { ...row, state } : row,
                      ),
                    )
                  }
                  onRemove={() => handleRemove(item.key)}
                />
              ))}
            </ul>
          )}
        </div>
      </section>

      <section
        aria-label={t('nutrition.recipes.totals.title')}
        className="rounded-2xl border border-line bg-panel/70 p-3.5 sm:p-4"
      >
        <header className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-[12.5px] font-semibold text-ink-strong">
            {t('nutrition.recipes.totals.title')}
          </h3>
          {totals.incomplete && (
            <span className="rounded-full border border-amber-500/25 bg-amber-500/10 px-2 py-0.5 text-[9.5px] font-semibold text-warn">
              {t('nutrition.recipes.totals.incomplete')}
            </span>
          )}
        </header>

        <dl className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
          <div className={metric}>
            <dt className={metricLabel}>{t('nutrition.recipes.totals.kcal')}</dt>
            <dd className={metricValue}>
              {formatNutritionNumber(totals.kcal, language, 0)}{' '}
              {t('nutrition.units.kcal')}
            </dd>
          </div>
          <div className={metric}>
            <dt className={metricLabel}>
              {t('nutrition.recipes.totals.grams')}
            </dt>
            <dd className={metricValue}>
              {formatNutritionNumber(totals.grams, language, 0)}{' '}
              {t('nutrition.units.gram')}
            </dd>
          </div>
          <div className={metric}>
            <dt className={metricLabel}>{t('nutrition.recipes.totals.dm')}</dt>
            <dd className={metricValue}>
              {totals.dmPercent !== null
                ? `${formatNutritionNumber(totals.dmPercent, language, 1)} %`
                : '—'}
            </dd>
          </div>
          <div className={metric}>
            <dt className={metricLabel}>
              {t('nutrition.recipes.totals.protein')}
            </dt>
            <dd className={metricValue}>
              {totals.proteinPercentDm !== null
                ? `${formatNutritionNumber(totals.proteinPercentDm, language, 1)} % DM`
                : '—'}
            </dd>
          </div>
          <div className={metric}>
            <dt className={metricLabel}>
              {t('nutrition.recipes.totals.fat')}
            </dt>
            <dd className={metricValue}>
              {totals.fatPercentDm !== null
                ? `${formatNutritionNumber(totals.fatPercentDm, language, 1)} % DM`
                : '—'}
            </dd>
          </div>
          <div className={metric}>
            <dt className={metricLabel}>{t('nutrition.recipes.totals.caP')}</dt>
            <dd className={metricValue}>
              {totals.caP !== null
                ? formatNutritionNumber(totals.caP, language, 2)
                : '—'}
            </dd>
          </div>
          {patient.species === 'cat' && (
            <>
              <div className={metric}>
                <dt className={metricLabel}>
                  {t('nutrition.recipes.totals.taurine')}
                </dt>
                <dd className={metricValue}>
                  {totals.taurine !== null
                    ? `${formatNutritionNumber(totals.taurine, language, 3)} ${t('nutrition.units.gram')}`
                    : '—'}
                </dd>
              </div>
              <div className={metric}>
                <dt className={metricLabel}>
                  {t('nutrition.recipes.totals.arachidonic')}
                </dt>
                <dd className={metricValue}>
                  {totals.arachidonic !== null
                    ? `${formatNutritionNumber(totals.arachidonic, language, 3)} ${t('nutrition.units.gram')}`
                    : '—'}
                </dd>
              </div>
            </>
          )}
        </dl>

        {kcalPerDay !== null && (
          <p className="mt-2 text-[10.5px] leading-4 text-ink-muted">
            {t('nutrition.recipes.totals.portion', {
              kcal: formatNutritionNumber(kcalPerDay, language, 0),
              grams:
                gramsPerDay !== null
                  ? formatNutritionNumber(gramsPerDay, language, 0)
                  : '—',
            })}
          </p>
        )}
      </section>

      <RecipeAdequacy adequacy={current?.adequacy ?? null} />

      {current && (
        <RecipeReviewStatus
          recipe={current}
          reviews={reviews}
          submitting={submitting}
          onResubmit={
            current.status === 'changes_requested' ||
            current.status === 'rejected'
              ? () => {
                  void handleSubmit()
                }
              : undefined
          }
        />
      )}

      {current && approved && (
        <p className="rounded-xl border border-amber-500/25 bg-amber-500/[0.07] px-3 py-2 text-[11px] leading-4 text-warn">
          {t('nutrition.recipes.builder.immutableHint')}
        </p>
      )}

      <section
        aria-label={t('nutrition.recipes.builder.actions')}
        className="rounded-2xl border border-line bg-panel/70 p-3.5 sm:p-4"
      >
        <h3 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-ink-strong">
          <ShieldCheck className="h-4 w-4 text-accent-icon" />
          {t('nutrition.recipes.builder.actions')}
        </h3>
        <div className="mt-2 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => {
              void saveCurrent()
            }}
            disabled={!editable || saving || submitting || !online}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
          >
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Save className="h-3.5 w-3.5" />
            )}
            {saving
              ? t('nutrition.recipes.builder.saving')
              : t('nutrition.recipes.builder.saveDraft')}
          </button>

          <button
            type="button"
            onClick={() => {
              void handleSubmit()
            }}
            disabled={!editable || saving || submitting || !online}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[11.5px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Send className="h-3.5 w-3.5" />
            )}
            {submitting
              ? t('nutrition.recipes.builder.submitting')
              : t('nutrition.recipes.builder.submit')}
          </button>

          <button
            type="button"
            onClick={() => {
              void handleActivate()
            }}
            disabled={!canActivate || activating}
            title={activationHint ?? undefined}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:cursor-not-allowed disabled:opacity-45"
          >
            {activating ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
            {activating
              ? t('nutrition.recipes.builder.activating')
              : t('nutrition.recipes.builder.activate')}
          </button>
        </div>

        {activationHint && (
          <p className="mt-1.5 text-[10.5px] leading-4 text-ink-muted">
            {activationHint}
          </p>
        )}
      </section>

      <p className="rounded-xl border border-line-soft bg-tint px-3 py-2.5 text-[11px] leading-4 text-ink-muted">
        {t('nutrition.recipes.disclaimer')}
      </p>
    </div>
  )
}
