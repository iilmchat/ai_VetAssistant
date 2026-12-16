/* oxlint-disable react/only-export-components */
import { Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { RecipeItemState } from './types'

/** Строка конструктора рецепта до сохранения (граммы — строка из input). */
export interface RecipeItemDraft {
  key: string
  ingredient_id: number
  name: string
  grams: string
  state: RecipeItemState
}

export interface RecipeItemRowProps {
  item: RecipeItemDraft
  disabled?: boolean
  onGramsChange: (value: string) => void
  onStateChange: (state: RecipeItemState) => void
  onRemove: () => void
}

/** Граммы должны быть положительным конечным числом (контракт API). */
export function isValidRecipeGrams(value: string): boolean {
  const number = Number(value)
  return Number.isFinite(number) && number > 0
}

/**
 * Строка ингредиента в конструкторе домашнего рациона
 * (NUTRITION_UX_SPEC §6.4): масса, сырое/варёное состояние и удаление.
 */
export function RecipeItemRow({
  item,
  disabled = false,
  onGramsChange,
  onStateChange,
  onRemove,
}: RecipeItemRowProps) {
  const { t } = useTranslation()
  const invalid = !isValidRecipeGrams(item.grams)

  return (
    <li className="rounded-xl border border-line-soft bg-tint px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <p className="min-w-0 flex-1 text-[12.5px] font-medium text-ink">
          {item.name}
        </p>

        <label
          htmlFor={`recipe-item-grams-${item.key}`}
          className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-ink-muted"
        >
          <span className="sr-only">
            {t('nutrition.recipes.item.gramsAria', { name: item.name })}
          </span>
          <input
            id={`recipe-item-grams-${item.key}`}
            type="number"
            inputMode="decimal"
            min={0}
            step={1}
            value={item.grams}
            disabled={disabled}
            aria-label={t('nutrition.recipes.item.gramsAria', {
              name: item.name,
            })}
            aria-invalid={invalid}
            aria-describedby={
              invalid ? `recipe-item-error-${item.key}` : undefined
            }
            onChange={(event) => onGramsChange(event.target.value)}
            className={`min-h-11 w-20 rounded-lg border bg-panel px-2 text-right text-[12px] text-ink outline-none transition-colors focus:border-emerald-500/40 disabled:opacity-50 ${
              invalid ? 'border-rose-500/50' : 'border-line'
            }`}
          />
          <span aria-hidden="true">{t('nutrition.units.gram')}</span>
        </label>

        <label
          htmlFor={`recipe-item-state-${item.key}`}
          className="flex items-center gap-1.5 text-[10px] uppercase tracking-wide text-ink-muted"
        >
          <span className="sr-only">
            {t('nutrition.recipes.item.stateAria', { name: item.name })}
          </span>
          <select
            id={`recipe-item-state-${item.key}`}
            value={item.state}
            disabled={disabled}
            aria-label={t('nutrition.recipes.item.stateAria', {
              name: item.name,
            })}
            onChange={(event) =>
              onStateChange(event.target.value === 'cooked' ? 'cooked' : 'raw')
            }
            className="min-h-11 rounded-lg border border-line bg-panel px-2 text-[12px] text-ink outline-none transition-colors focus:border-emerald-500/40 disabled:opacity-50"
          >
            <option value="raw">{t('nutrition.recipes.item.raw')}</option>
            <option value="cooked">{t('nutrition.recipes.item.cooked')}</option>
          </select>
        </label>

        <button
          type="button"
          onClick={onRemove}
          disabled={disabled}
          aria-label={t('nutrition.recipes.item.removeAria', {
            name: item.name,
          })}
          className="inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg border border-line bg-tint text-ink-muted transition-colors hover:bg-hover hover:text-danger disabled:cursor-not-allowed disabled:opacity-45"
        >
          <Trash2 className="h-4 w-4" />
        </button>
      </div>

      {invalid && (
        <p
          id={`recipe-item-error-${item.key}`}
          role="alert"
          className="mt-1 text-[10.5px] text-danger"
        >
          {t('nutrition.recipes.item.gramsInvalid')}
        </p>
      )}
    </li>
  )
}
