/* oxlint-disable react/only-export-components */
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FileText, Plus, RefreshCw } from 'lucide-react'
import type { Patient } from '../../types'
import { listRecipes } from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import type { Recipe, RecipeStatus } from './types'
import { RecipeBuilder } from './RecipeBuilder'
import { recipeStatusKey } from './RecipeReviewStatus'
import { formatNutritionNumber } from './PlanCard'
import { WarningBanner } from './WarningBanner'

export interface RecipeListProps {
  patient: Patient
  online: boolean
  /** Готовый список (например, в тестах); иначе компонент загружает сам. */
  recipes?: Recipe[]
  loading?: boolean
  error?: string | null
  onRetry?: () => void
}

/** Дата рецепта в локали интерфейса. */
export function formatRecipeDate(iso: string, language: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return '—'
  }
  return date.toLocaleDateString(
    language.startsWith('en') ? 'en-US' : 'ru-RU',
  )
}

const STATUS_CLASS: Record<RecipeStatus, string> = {
  draft: 'border-amber-500/25 bg-amber-500/10 text-warn',
  submitted: 'border-sky-500/25 bg-sky-500/10 text-sky-text',
  approved: 'border-emerald-500/25 bg-emerald-500/10 text-accent',
  changes_requested: 'border-amber-500/25 bg-amber-500/10 text-warn',
  rejected: 'border-rose-500/25 bg-rose-500/10 text-danger',
  archived: 'border-line bg-tint text-ink-muted',
}

interface BuilderTarget {
  mode: 'new' | 'edit'
  recipe: Recipe | null
}

/**
 * Список домашних рационов питомца (NUTRITION_UX_SPEC §6.4 п. 1).
 *
 * Загружает рецепты сам, но принимает готовый список пропсом для статических
 * тестов. «Новый рецепт» и выбор строки открывают конструктор.
 */
export function RecipeList({
  patient,
  online,
  recipes,
  loading,
  error,
  onRetry,
}: RecipeListProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language

  const [loadedRecipes, setLoadedRecipes] = useState<Recipe[]>([])
  const [internalLoading, setInternalLoading] = useState(
    recipes === undefined,
  )
  const [internalError, setInternalError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [target, setTarget] = useState<BuilderTarget | null>(null)

  useEffect(() => {
    if (recipes !== undefined) {
      return
    }
    const controller = new AbortController()
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalLoading(true)
    // oxlint-disable-next-line react/set-state-in-effect
    setInternalError(null)
    listRecipes(patient.id, { limit: 50, signal: controller.signal })
      .then((page) => setLoadedRecipes(page.items))
      .catch((cause: unknown) => {
        if (!isAbortError(cause)) {
          setInternalError(errorMessage(cause))
        }
      })
      .finally(() => setInternalLoading(false))
    return () => controller.abort()
  }, [patient.id, recipes, reloadKey])

  const items = recipes ?? loadedRecipes
  const isLoading = loading ?? (recipes === undefined ? internalLoading : false)
  const errorText = error !== undefined ? error : internalError

  function handleSaved(saved: Recipe) {
    setLoadedRecipes((previous) => [
      saved,
      ...previous
        .filter((recipe) => recipe.id !== saved.id)
        .map((recipe) =>
          saved.is_active && recipe.is_active
            ? { ...recipe, is_active: false, status: 'archived' as const }
            : recipe,
        ),
    ])
  }

  if (target !== null) {
    return (
      <RecipeBuilder
        key={target.recipe?.id ?? 'new'}
        patient={patient}
        recipe={target.recipe}
        online={online}
        onBack={() => setTarget(null)}
        onSaved={handleSaved}
      />
    )
  }

  return (
    <div className="space-y-3.5" aria-busy={isLoading}>
      <header className="flex flex-wrap items-end justify-between gap-2">
        <div className="min-w-0">
          <h2 className="flex items-center gap-1.5 text-[14px] font-semibold text-ink-strong">
            <FileText className="h-4 w-4 text-accent-icon" />
            {t('nutrition.recipes.title')}
          </h2>
          <p className="mt-0.5 text-[11px] leading-4 text-ink-muted">
            {t('nutrition.recipes.subtitle')}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setTarget({ mode: 'new', recipe: null })}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
        >
          <Plus className="h-4 w-4" />
          {t('nutrition.recipes.new')}
        </button>
      </header>

      {!online && (
        <WarningBanner
          variant="info"
          title={t('nutrition.offline.title')}
          text={t('nutrition.offline.body')}
        />
      )}

      {errorText && (
        <WarningBanner
          variant="warning"
          title={t('nutrition.recipes.loadError')}
          text={errorText}
          action={{
            label: t('nutrition.retry'),
            onClick:
              onRetry ??
              (() => setReloadKey((previous) => previous + 1)),
          }}
        />
      )}

      {isLoading ? (
        <div className="space-y-2" aria-hidden="true">
          {[0, 1, 2].map((index) => (
            <div
              key={index}
              className="animate-pulse rounded-2xl border border-line bg-panel/60 px-3.5 py-3"
            >
              <div className="h-3 w-40 rounded bg-tint-3" />
              <div className="mt-2 h-2.5 w-24 rounded bg-tint-2" />
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-line px-4 py-8 text-center">
          <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
            <FileText className="h-5 w-5" />
          </div>
          <h3 className="mt-2.5 text-[13.5px] font-semibold text-ink-strong">
            {t('nutrition.recipes.emptyTitle')}
          </h3>
          <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
            {t('nutrition.recipes.emptyBody')}
          </p>
          <button
            type="button"
            onClick={() => setTarget({ mode: 'new', recipe: null })}
            className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
          >
            <Plus className="h-4 w-4" />
            {t('nutrition.recipes.new')}
          </button>
        </div>
      ) : (
        <ul className="space-y-1.5">
          {items.map((recipe) => {
            const kcal = recipe.kcal_per_day ?? recipe.total_kcal
            return (
              <li key={recipe.id}>
                <button
                  type="button"
                  onClick={() => setTarget({ mode: 'edit', recipe })}
                  className="flex min-h-11 w-full flex-wrap items-center gap-2 rounded-2xl border border-line bg-panel/70 px-3.5 py-3 text-left transition-colors hover:bg-hover"
                >
                  <span className="block min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-1.5 text-[12.5px] font-semibold text-ink">
                      <span className="truncate">{recipe.name}</span>
                      {recipe.is_active && (
                        <span className="rounded-full border border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-accent">
                          {t('nutrition.recipes.active')}
                        </span>
                      )}
                    </span>
                    <span className="mt-0.5 block text-[10.5px] text-ink-muted">
                      {t('nutrition.recipes.created', {
                        date: formatRecipeDate(recipe.created_at, language),
                      })}
                    </span>
                  </span>

                  <span className="text-[11.5px] font-semibold text-ink-soft">
                    {formatNutritionNumber(kcal, language, 0)}{' '}
                    {t('nutrition.units.kcal')}
                  </span>

                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${STATUS_CLASS[recipe.status]}`}
                  >
                    {t(recipeStatusKey(recipe.status))}
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      )}

      <div className="flex justify-center">
        <button
          type="button"
          onClick={
            onRetry ?? (() => setReloadKey((previous) => previous + 1))
          }
          disabled={isLoading}
          className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3.5 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`} />
          {t('nutrition.retry')}
        </button>
      </div>
    </div>
  )
}
