/* oxlint-disable react/only-export-components */
import { CheckCircle2, Clock, MessageCircle, Pencil, RotateCcw } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { NutritionReview, Recipe, RecipeStatus } from './types'

export interface RecipeReviewStatusProps {
  recipe: Recipe
  reviews?: NutritionReview[]
  submitting?: boolean
  onEdit?: () => void
  onResubmit?: () => void
}

/** Ключ перевода статуса домашнего рациона. */
export function recipeStatusKey(status: RecipeStatus): string {
  return `nutrition.recipes.status.${status}`
}

const STATUS_CLASS: Record<RecipeStatus, string> = {
  draft: 'border-amber-500/25 bg-amber-500/10 text-warn',
  submitted: 'border-sky-500/25 bg-sky-500/10 text-sky-text',
  approved: 'border-emerald-500/25 bg-emerald-500/10 text-accent',
  changes_requested: 'border-amber-500/25 bg-amber-500/10 text-warn',
  rejected: 'border-rose-500/25 bg-rose-500/10 text-danger',
  archived: 'border-line bg-tint text-ink-muted',
}

/** Статус ревью и комментарий нутрициолога (NUTRITION_UX_SPEC §6.4 п. 7). */
export function RecipeReviewStatus({
  recipe,
  reviews = [],
  submitting = false,
  onEdit,
  onResubmit,
}: RecipeReviewStatusProps) {
  const { t } = useTranslation()
  const latestComment =
    recipe.review_comment?.trim() ||
    [...reviews]
      .reverse()
      .find((review) => review.comment?.trim())
      ?.comment?.trim() ||
    null
  const canEdit =
    recipe.status === 'draft' || recipe.status === 'changes_requested'
  const canResubmit =
    recipe.status === 'changes_requested' || recipe.status === 'rejected'

  return (
    <section
      aria-label={t('nutrition.recipes.review.title')}
      className="rounded-2xl border border-line bg-panel/70 px-3.5 py-3"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {recipe.status === 'approved' ? (
            <CheckCircle2 className="h-4 w-4 text-accent" />
          ) : (
            <Clock className="h-4 w-4 text-ink-muted" />
          )}
          <h3 className="text-[12.5px] font-semibold text-ink-strong">
            {t('nutrition.recipes.review.title')}
          </h3>
        </div>
        <span
          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${STATUS_CLASS[recipe.status]}`}
        >
          {t(recipeStatusKey(recipe.status))}
        </span>
      </header>

      {recipe.status === 'submitted' && (
        <p className="mt-1.5 text-[11.5px] leading-4 text-ink-muted">
          {t('nutrition.recipes.review.pendingHint')}
        </p>
      )}

      {latestComment ? (
        <div className="mt-2 rounded-xl border border-line-soft bg-tint px-3 py-2">
          <p className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-ink-muted">
            <MessageCircle className="h-3.5 w-3.5" />
            {t('nutrition.recipes.review.comment')}
          </p>
          <p className="mt-1 whitespace-pre-wrap text-[11.5px] leading-4 text-ink-soft">
            {latestComment}
          </p>
        </div>
      ) : (
        <p className="mt-1.5 text-[11.5px] leading-4 text-ink-muted">
          {t('nutrition.recipes.review.noComment')}
        </p>
      )}

      {(onEdit || onResubmit) && (
        <div className="mt-2.5 flex flex-wrap gap-2">
          {onEdit && canEdit && (
            <button
              type="button"
              onClick={onEdit}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl border border-line bg-tint px-3 text-[11.5px] font-medium text-ink-soft transition-colors hover:bg-hover hover:text-ink"
            >
              <Pencil className="h-3.5 w-3.5" />
              {t('nutrition.recipes.review.edit')}
            </button>
          )}
          {onResubmit && canResubmit && (
            <button
              type="button"
              onClick={onResubmit}
              disabled={submitting}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3 text-[11.5px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              {t('nutrition.recipes.review.resubmit')}
            </button>
          )}
        </div>
      )}
    </section>
  )
}
