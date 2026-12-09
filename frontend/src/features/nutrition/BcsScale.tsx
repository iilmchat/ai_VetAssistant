/* oxlint-disable react/only-export-components */
import { useTranslation } from 'react-i18next'
import type { Species } from './types'

/** Текстовые зоны кондиции тела (BCS 1–9). */
export type BcsZone = 'underweight' | 'ideal' | 'overweight' | 'obese'

export const BCS_VALUES = [1, 2, 3, 4, 5, 6, 7, 8, 9] as const

const ZONES: { zone: BcsZone; min: number; max: number }[] = [
  { zone: 'underweight', min: 1, max: 3 },
  { zone: 'ideal', min: 4, max: 5 },
  { zone: 'overweight', min: 6, max: 7 },
  { zone: 'obese', min: 8, max: 9 },
]

const ZONE_STYLES: Record<BcsZone, string> = {
  underweight:
    'border-sky-500/25 bg-sky-500/[0.06] text-sky-text',
  ideal: 'border-emerald-500/25 bg-emerald-500/[0.07] text-accent',
  overweight: 'border-amber-500/25 bg-amber-500/[0.07] text-warn',
  obese: 'border-rose-500/25 bg-rose-500/[0.07] text-danger',
}

/** Зона BCS по числу 1–9; `null` для неизвестного значения. */
export function bcsZone(bcs: number | null): BcsZone | null {
  if (bcs === null) {
    return null
  }
  const found = ZONES.find(({ min, max }) => bcs >= min && bcs <= max)
  return found ? found.zone : null
}

export interface BcsScaleProps {
  value: number | null
  onChange: (bcs: number) => void
  species?: Species
}

/**
 * Визуальная шкала BCS 1–9 (NUTRITION_UX_SPEC §3, шаг 1).
 *
 * Девять кнопок с текстовыми зонами; выбранная подсвечена и помечена
 * `aria-pressed`, чтобы шкала была доступна с клавиатуры и скринридера.
 */
export function BcsScale({ value, onChange, species }: BcsScaleProps) {
  const { t } = useTranslation()

  return (
    <div>
      <div
        role="group"
        aria-label={t('nutrition.bcs.title')}
        className="grid grid-cols-3 gap-2 sm:grid-cols-9"
      >
        {BCS_VALUES.map((bcs) => {
          const selected = value === bcs
          return (
            <button
              key={bcs}
              type="button"
              aria-pressed={selected}
              aria-label={t('nutrition.bcs.value', { bcs })}
              onClick={() => onChange(bcs)}
              className={`flex min-h-11 flex-col items-center justify-center rounded-xl border px-1 py-2 text-center transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-500 ${
                selected
                  ? 'border-emerald-500/60 bg-emerald-500/15 text-accent-strong'
                  : 'border-line bg-tint text-ink-soft hover:border-emerald-500/25 hover:bg-hover'
              }`}
            >
              <span className="text-[15px] font-semibold leading-5">{bcs}</span>
              <span className="mt-0.5 text-[9.5px] leading-3">
                {t(`nutrition.bcs.zones.${bcsZone(bcs) ?? 'ideal'}`)}
              </span>
            </button>
          )
        })}
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {ZONES.map(({ zone }) => (
          <span
            key={zone}
            className={`rounded-full border px-2 py-1 text-[10px] font-medium ${ZONE_STYLES[zone]}`}
          >
            {t(`nutrition.bcs.zones.${zone}`)}
          </span>
        ))}
      </div>

      <p className="mt-2 text-[11px] leading-4 text-ink-muted">
        {t('nutrition.bcs.hint')}
      </p>
      {value !== null && (
        <p className="mt-1 text-[11px] font-medium text-ink-soft">
          {t('nutrition.bcs.selected', { bcs: value })}
        </p>
      )}
      {species === 'cat' && (
        <p className="mt-1 text-[11px] leading-4 text-ink-muted">
          {t('nutrition.bcs.catHint')}
        </p>
      )}
    </div>
  )
}
