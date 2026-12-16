import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Loader2,
  PawPrint,
  Plus,
  Utensils,
} from 'lucide-react'
import type { Patient } from '../../types'
import {
  ApiError,
  getProfile,
  listFoods,
  listPlans,
} from '../../lib/nutrition'
import { errorMessage, isAbortError } from '../../lib/utils'
import { useOnlineStatus } from '../../lib/offline'
import type {
  FeedingPlan,
  Food,
  NutritionProfile,
} from './types'
import { Overview } from './Overview'
import { PlanWizard } from './PlanWizard'
import { RecipeList } from './RecipeList'
import { FoodLibrary } from './FoodLibrary'
import { FoodScanner } from './FoodScanner'
import { CatalogSearch } from './CatalogSearch'
import { BarcodeScanner } from './BarcodeScanner'
import { Diary } from './Diary'
import { WeightChart } from './WeightChart'
import { VetReport } from './VetReport'

export type NutritionTab =
  | 'overview'
  | 'plan'
  | 'recipes'
  | 'foods'
  | 'diary'
  | 'catalog'

/** Подтабы таба «Дневник» (NUTRITION_UX_SPEC §6). */
type DiaryTab = 'feeding' | 'weight' | 'report'

/** Подтабы каталога: поиск, ручной/камерный штрихкод, сканер этикетки. */
type CatalogTab = 'search' | 'barcode' | 'scanner'

export interface NutritionPageProps {
  patients: Patient[]
  activePatientId: number | null
  patientsLoading?: boolean
  onSelectPatient: (patientId: number | null) => void
  onCreatePatient: () => void
  onAskChat?: (prompt: string) => void
}

const TABS: { value: NutritionTab; labelKey: string; enabled: boolean }[] = [
  { value: 'overview', labelKey: 'nutrition.tabs.overview', enabled: true },
  { value: 'plan', labelKey: 'nutrition.tabs.plan', enabled: true },
  { value: 'recipes', labelKey: 'nutrition.tabs.recipes', enabled: true },
  { value: 'diary', labelKey: 'nutrition.tabs.diary', enabled: true },
  { value: 'foods', labelKey: 'nutrition.tabs.foods', enabled: true },
  { value: 'catalog', labelKey: 'nutrition.tabs.catalog', enabled: true },
]

const DIARY_TABS: { value: DiaryTab; labelKey: string }[] = [
  { value: 'feeding', labelKey: 'nutrition.diary.tabs.feeding' },
  { value: 'weight', labelKey: 'nutrition.diary.tabs.weight' },
  { value: 'report', labelKey: 'nutrition.diary.tabs.report' },
]

const CATALOG_TABS: { value: CatalogTab; labelKey: string }[] = [
  { value: 'search', labelKey: 'nutrition.catalog.tabs.search' },
  { value: 'barcode', labelKey: 'nutrition.catalog.tabs.barcode' },
  { value: 'scanner', labelKey: 'nutrition.catalog.tabs.scanner' },
]

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

/**
 * Раздел «Питание» (NUTRITION_UX_SPEC §1–3, Design v2 §11).
 *
 * Переиспользует выбранного в сайдбаре питомца, грузит профиль, последний план
 * и корма; при смене питомца данные перезапрашиваются.
 */
export function NutritionPage({
  patients,
  activePatientId,
  patientsLoading = false,
  onSelectPatient,
  onCreatePatient,
  onAskChat,
}: NutritionPageProps) {
  const { t } = useTranslation()
  const online = useOnlineStatus()
  const [tab, setTab] = useState<NutritionTab>('overview')
  const [diaryTab, setDiaryTab] = useState<DiaryTab>('feeding')
  const [catalogTab, setCatalogTab] = useState<CatalogTab>('search')
  const [wizardFoodId, setWizardFoodId] = useState<number | null>(null)
  const [profile, setProfile] = useState<NutritionProfile | null>(null)
  const [plans, setPlans] = useState<FeedingPlan[]>([])
  const [foods, setFoods] = useState<Food[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  // Для какого питомца загружены profile/plans/foods. Пока id не совпадает,
  // показываем загрузку, а не данные предыдущего питомца.
  const [loadedPatientId, setLoadedPatientId] = useState<number | null>(null)

  const patient =
    patients.find((item) => item.id === activePatientId) ?? null

  useEffect(() => {
    if (activePatientId === null) {
      // oxlint-disable-next-line react/set-state-in-effect
      setProfile(null)
      setPlans([])
      setFoods([])
      setError(null)
      setLoading(false)
      setLoadedPatientId(null)
      return
    }

    const controller = new AbortController()
    let active = true

    async function load(patientId: number) {
      // oxlint-disable-next-line react/set-state-in-effect
      setLoading(true)
      // oxlint-disable-next-line react/set-state-in-effect
      setError(null)
      try {
        const [profileResult, plansResult, foodsResult] =
          await Promise.allSettled([
            getProfile(patientId, controller.signal),
            listPlans(patientId, { limit: 20, signal: controller.signal }),
            listFoods({
              species: patient?.species,
              limit: 100,
              signal: controller.signal,
            }),
          ])
        if (!active) {
          return
        }

        let nextError: string | null = null

        if (profileResult.status === 'fulfilled') {
          setProfile(profileResult.value)
        } else if (isNotFound(profileResult.reason)) {
          setProfile(null)
        } else if (!isAbortError(profileResult.reason)) {
          nextError = errorMessage(profileResult.reason)
        }

        if (plansResult.status === 'fulfilled') {
          setPlans(plansResult.value.items)
        } else if (
          !isAbortError(plansResult.reason) &&
          nextError === null
        ) {
          nextError = errorMessage(plansResult.reason)
        }

        if (foodsResult.status === 'fulfilled') {
          setFoods(foodsResult.value.items)
        }

        setError(nextError)
      } catch (cause) {
        if (active && !isAbortError(cause)) {
          setError(errorMessage(cause))
        }
      } finally {
        if (active) {
          setLoading(false)
          setLoadedPatientId(patientId)
        }
      }
    }

    void load(activePatientId)

    return () => {
      active = false
      controller.abort()
    }
  }, [activePatientId, patient?.species, reloadKey])

  const currentPlan =
    plans.find((plan) => plan.status === 'active') ?? plans[0] ?? null
  const dataReady = patient !== null && loadedPatientId === patient.id
  const readyProfile = dataReady ? profile : null
  const readyPlan = dataReady ? currentPlan : null
  const readyFoods = dataReady ? foods : []

  function handlePlanUpdated(updated: FeedingPlan) {
    setPlans((previous) =>
      previous.map((plan) => {
        if (plan.id === updated.id) {
          return updated
        }
        if (updated.status === 'active' && plan.status === 'active') {
          return { ...plan, status: 'archived' }
        }
        return plan
      }),
    )
  }

  function handlePlanCreated(created: FeedingPlan) {
    setPlans((previous) => [
      created,
      ...previous.filter((plan) => plan.id !== created.id),
    ])
  }

  function handleFoodSaved(saved: Food) {
    setFoods((previous) => [
      saved,
      ...previous.filter((food) => food.id !== saved.id),
    ])
  }

  function handleFoodDeleted(id: number) {
    setFoods((previous) => previous.filter((food) => food.id !== id))
  }

  /**
   * Выбрать корм из каталога для плана.
   *
   * Каталожный корм добавляется в локальный список `foods`, иначе селект шага 3
   * не покажет выбранную позицию; мастер получает `initialFoodId`.
   */
  function handleUseCatalogFoodInPlan(food: Food) {
    setFoods((previous) =>
      previous.some((item) => item.id === food.id)
        ? previous
        : [food, ...previous],
    )
    setWizardFoodId(food.id)
    setTab('plan')
  }

  function handleCancelPlan() {
    setWizardFoodId(null)
    setTab('overview')
  }

  return (
    <div className="mx-auto w-full max-w-5xl px-3 py-5 sm:px-6 sm:py-6">
      <header className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="flex items-center gap-2 text-[18px] font-semibold tracking-tight text-ink-strong">
            <Utensils className="h-4.5 w-4.5 text-accent-icon" />
            {t('nutrition.nav')}
          </h1>
          <p className="mt-0.5 text-[11.5px] text-ink-muted">
            {t('nutrition.subtitle')}
          </p>
        </div>

        {patients.length > 0 && (
          <label
            htmlFor="nutrition-patient-select"
            className="flex min-w-0 items-center gap-2 text-[11px] text-ink-muted"
          >
            <span className="shrink-0">{t('nutrition.selectPatient')}</span>
            <select
              id="nutrition-patient-select"
              value={activePatientId ?? ''}
              onChange={(event) =>
                onSelectPatient(
                  event.target.value ? Number(event.target.value) : null,
                )
              }
              className="min-h-11 max-w-[210px] min-w-0 rounded-xl border border-line bg-tint px-3 text-[12.5px] text-ink outline-none transition-colors focus:border-emerald-500/40"
            >
              <option value="">{t('patient.noPatient')}</option>
              {patients.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · {t(`patient.${item.species}`)}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>

      {patient === null ? (
        <div className="rounded-2xl border border-dashed border-line px-4 py-10 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/10 text-accent">
            {patientsLoading ? (
              <Loader2 className="h-5 w-5 animate-spin" />
            ) : (
              <PawPrint className="h-5 w-5" />
            )}
          </div>
          <h2 className="mt-3 text-[14px] font-semibold text-ink-strong">
            {patientsLoading
              ? t('nutrition.loading')
              : t('nutrition.noPatient.title')}
          </h2>
          {!patientsLoading && (
            <>
              <p className="mx-auto mt-1 max-w-md text-[11.5px] leading-4 text-ink-muted">
                {t('nutrition.noPatient.body')}
              </p>
              <button
                type="button"
                onClick={onCreatePatient}
                className="mt-3 inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-emerald-500 px-3.5 text-[12px] font-semibold text-zinc-950 transition-colors hover:bg-emerald-400"
              >
                <Plus className="h-4 w-4" />
                {t('nutrition.noPatient.cta')}
              </button>
            </>
          )}
        </div>
      ) : (
        <>
          <div
            role="tablist"
            aria-label={t('nutrition.nav')}
            className="mb-4 flex gap-1.5 overflow-x-auto pb-1"
          >
            {TABS.map((item) => {
              const selected = tab === item.value
              return (
                <button
                  key={item.value}
                  id={`nutrition-tab-${item.value}`}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  aria-controls={`nutrition-panel-${item.value}`}
                  aria-disabled={!item.enabled}
                  disabled={!item.enabled}
                  title={!item.enabled ? t('nutrition.tabs.soon') : undefined}
                  onClick={() => {
                    if (item.enabled) {
                      if (item.value !== 'plan') {
                        setWizardFoodId(null)
                      }
                      setTab(item.value as NutritionTab)
                    }
                  }}
                  className={`inline-flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl border px-3.5 text-[12px] font-medium transition-colors ${
                    selected
                      ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                      : 'border-line bg-tint text-ink-soft hover:bg-hover'
                  } disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:bg-tint`}
                >
                  {t(item.labelKey)}
                  {!item.enabled && (
                    <span className="rounded-full border border-line px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-ink-faint">
                      {t('nutrition.tabs.soon')}
                    </span>
                  )}
                </button>
              )
            })}
          </div>

          <div
            id={`nutrition-panel-${tab}`}
            role="tabpanel"
            aria-labelledby={`nutrition-tab-${tab}`}
          >
          {tab === 'diary' ? (
            <div className="space-y-3.5">
              <div
                role="tablist"
                aria-label={t('nutrition.diary.title')}
                className="flex gap-1.5 overflow-x-auto pb-1"
              >
                {DIARY_TABS.map((item) => {
                  const selected = diaryTab === item.value
                  return (
                    <button
                      key={item.value}
                      id={`diary-tab-${item.value}`}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-controls={`diary-panel-${item.value}`}
                      onClick={() => setDiaryTab(item.value)}
                      className={`inline-flex min-h-11 shrink-0 items-center rounded-xl border px-3.5 text-[11.5px] font-medium transition-colors ${
                        selected
                          ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                          : 'border-line bg-tint text-ink-soft hover:bg-hover'
                      }`}
                    >
                      {t(item.labelKey)}
                    </button>
                  )
                })}
              </div>

              <div
                id={`diary-panel-${diaryTab}`}
                role="tabpanel"
                aria-labelledby={`diary-tab-${diaryTab}`}
              >
                {diaryTab === 'feeding' ? (
                  <Diary
                    key={`feeding-${patient.id}`}
                    patient={patient}
                    plan={readyPlan}
                    foods={readyFoods}
                    online={online}
                  />
                ) : diaryTab === 'weight' ? (
                  <WeightChart
                    key={`weight-${patient.id}`}
                    patient={patient}
                    profile={readyProfile}
                    online={online}
                  />
                ) : (
                  <VetReport
                    key={`report-${patient.id}`}
                    patient={patient}
                    online={online}
                  />
                )}
              </div>
            </div>
          ) : tab === 'catalog' ? (
            <div className="space-y-3.5">
              <div
                role="tablist"
                aria-label={t('nutrition.catalog.title')}
                className="flex gap-1.5 overflow-x-auto pb-1"
              >
                {CATALOG_TABS.map((item) => {
                  const selected = catalogTab === item.value
                  return (
                    <button
                      key={item.value}
                      id={`catalog-tab-${item.value}`}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-controls={`catalog-panel-${item.value}`}
                      onClick={() => setCatalogTab(item.value)}
                      className={`inline-flex min-h-11 shrink-0 items-center rounded-xl border px-3.5 text-[11.5px] font-medium transition-colors ${
                        selected
                          ? 'border-emerald-500/40 bg-emerald-500/12 text-accent-strong'
                          : 'border-line bg-tint text-ink-soft hover:bg-hover'
                      }`}
                    >
                      {t(item.labelKey)}
                    </button>
                  )
                })}
              </div>

              <div
                id={`catalog-panel-${catalogTab}`}
                role="tabpanel"
                aria-labelledby={`catalog-tab-${catalogTab}`}
              >
                {catalogTab === 'search' ? (
                  <CatalogSearch
                    online={online}
                    onUseInPlan={handleUseCatalogFoodInPlan}
                    onScanLabel={() => setCatalogTab('scanner')}
                  />
                ) : catalogTab === 'barcode' ? (
                  <BarcodeScanner
                    online={online}
                    onUseInPlan={handleUseCatalogFoodInPlan}
                    onScanLabel={() => setCatalogTab('scanner')}
                  />
                ) : (
                  <FoodScanner
                    key={`catalog-scanner-${patient.id}`}
                    patient={patient}
                    online={online}
                    onSaved={handleFoodSaved}
                    onAddToPlan={handleUseCatalogFoodInPlan}
                  />
                )}
              </div>
            </div>
          ) : tab === 'foods' ? (
            <FoodLibrary
              key={patient.id}
              patient={patient}
              online={online}
              onSaved={handleFoodSaved}
              onDeleted={handleFoodDeleted}
              onAddToPlan={() => setTab('plan')}
            />
          ) : tab === 'recipes' ? (
            <RecipeList
              key={patient.id}
              patient={patient}
              online={online}
            />
          ) : tab === 'overview' ? (
            <Overview
              patient={patient}
              profile={readyProfile}
              plan={readyPlan}
              foods={readyFoods}
              loading={loading || !dataReady}
              error={error}
              online={online}
              onRetry={() => setReloadKey((key) => key + 1)}
              onEditProfile={() => setTab('plan')}
              onCreatePlan={() => setTab('plan')}
              onPlanUpdated={handlePlanUpdated}
              onAskChat={onAskChat}
              onOpenRecipes={() => setTab('recipes')}
            />
          ) : dataReady ? (
            <PlanWizard
              key={patient.id}
              patient={patient}
              profile={profile}
              foods={foods}
              online={online}
              initialFoodId={wizardFoodId}
              onCancel={handleCancelPlan}
              onProfileSaved={(saved) => setProfile(saved)}
              onPlanCreated={handlePlanCreated}
              onAskChat={onAskChat}
            />
          ) : (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center justify-center gap-2 rounded-2xl border border-line bg-panel/60 py-10 text-[12px] text-ink-muted"
            >
              <Loader2 className="h-4 w-4 animate-spin" />
              {t('nutrition.loading')}
            </div>
          )}
          </div>
        </>
      )}
    </div>
  )
}
