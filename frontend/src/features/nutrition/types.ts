/**
 * Контракты API модуля питания (Design v2 §6, §10; T-207).
 *
 * Типы повторяют `app/nutrition/schemas.py`: даты — ISO-строки, nullable-поля
 * помечены `| null`. Никакой UI-логики здесь нет, только форма данных.
 */

/** Вид питомца в карточке пациента. */
export type Species = 'dog' | 'cat'

/** Вид, для которого предназначен корм. */
export type FoodSpecies = 'dog' | 'cat' | 'both'

/** Стадия жизни корма. */
export type LifeStage = 'puppy' | 'kitten' | 'adult' | 'senior' | 'all'

/** Форма выпуска корма. */
export type FoodForm = 'dry' | 'wet' | 'semi_moist' | 'treat' | 'complementary'

/** Тип питания питомца. */
export type DietType = 'commercial' | 'mixed' | 'home_cooked' | 'raw' | 'unknown'

/** Уровень активности для расчёта энергии. */
export type ActivityLevel = 'low' | 'moderate' | 'high' | 'working'

/** Статус плана кормления. */
export type PlanStatus = 'draft' | 'active' | 'archived'

/** Статус клинического ревью. */
export type ReviewStatus =
  | 'pending'
  | 'approved'
  | 'changes_requested'
  | 'rejected'

/** Решение ревьюера. */
export type ReviewDecisionValue = 'approved' | 'changes_requested' | 'rejected'

/** Роль позиции в плане кормления. */
export type PlanRole = 'main' | 'treat' | 'supplement'

/** Источник корма при создании/изменении пользователем. */
export type FoodSource = 'manual' | 'label_photo' | 'curated'

/** Источник корма в ответах API, включая каталоги. */
export type FoodSourceRead =
  | FoodSource
  | 'catalog'
  | 'open_pet_food_facts'

/**
 * Гарантированный анализ корма.
 *
 * API принимает только известные ключи (`GUARANTEED_ANALYSIS_KEYS`), но каждый
 * показатель необязателен и может быть `null`, если он не указан на этикетке.
 */
export interface GuaranteedAnalysis {
  protein?: number | null
  fat?: number | null
  fiber?: number | null
  ash?: number | null
  moisture?: number | null
  calcium?: number | null
  phosphorus?: number | null
  kcal_me_per_kg?: number | null
}

/** Профиль питания питомца в ответах API. */
export interface NutritionProfile {
  id: number
  patient_id: number
  neutered: boolean
  activity_level: ActivityLevel
  bcs: number | null
  mcs: number | null
  target_weight_kg: number | null
  current_food_id: number | null
  diet_type: DietType
  food_allergies: string | null
  medical_conditions: string[]
  notes: string | null
  created_at: string
  updated_at: string
}

/** Тело `PUT /v1/nutrition/profiles/{patient_id}` (создать/заменить). */
export interface NutritionProfileUpsert {
  neutered?: boolean
  activity_level?: ActivityLevel
  bcs?: number | null
  mcs?: number | null
  target_weight_kg?: number | null
  current_food_id?: number | null
  diet_type?: DietType
  food_allergies?: string | null
  medical_conditions?: string[]
  notes?: string | null
}

/** Тело `PATCH /v1/nutrition/profiles/{patient_id}`. */
export interface NutritionProfilePatch {
  neutered?: boolean
  activity_level?: ActivityLevel
  bcs?: number | null
  mcs?: number | null
  target_weight_kg?: number | null
  current_food_id?: number | null
  diet_type?: DietType
  food_allergies?: string | null
  medical_conditions?: string[]
  notes?: string | null
}

/** Корм в ответах API. */
export interface Food {
  id: number
  brand: string
  product_name: string
  species: FoodSpecies
  life_stage: LifeStage
  form: FoodForm
  is_complete: boolean | null
  guaranteed_analysis: GuaranteedAnalysis
  kcal_me_per_kg: number | null
  ingredients: string | null
  aafco_statement: string | null
  source: FoodSourceRead
  source_id: string | null
  source_url: string | null
  license: string | null
  last_verified_at: string | null
  confidence: number | null
  created_at: string
}

/** Тело `POST /v1/nutrition/foods`. */
export interface FoodCreate {
  brand: string
  product_name: string
  species: FoodSpecies
  life_stage: LifeStage
  form: FoodForm
  is_complete?: boolean | null
  guaranteed_analysis?: GuaranteedAnalysis
  kcal_me_per_kg?: number | null
  ingredients?: string | null
  aafco_statement?: string | null
  source?: FoodSource
  confidence?: number | null
}

/** Тело `PATCH /v1/nutrition/foods/{food_id}`. */
export interface FoodPatch {
  brand?: string
  product_name?: string
  species?: FoodSpecies
  life_stage?: LifeStage
  form?: FoodForm
  is_complete?: boolean | null
  guaranteed_analysis?: GuaranteedAnalysis
  kcal_me_per_kg?: number | null
  ingredients?: string | null
  aafco_statement?: string | null
  source?: FoodSource
  confidence?: number | null
}

/** Страница списка кормов. */
export interface FoodList {
  items: Food[]
  total: number
  limit: number
  offset: number
}

/** Параметры поиска по каталогу Open Pet Food Facts (T-221). */
export interface CatalogSearchParams {
  query?: string
  species?: FoodSpecies
  life_stage?: LifeStage
  limit?: number
  offset?: number
  signal?: AbortSignal
}

/** Страница каталога: те же поля, что у `FoodList`, но семантически read-only. */
export interface CatalogList {
  items: Food[]
  total: number
  limit: number
  offset: number
}

/** Статус анализа фото этикетки (Design v2 §9). */
export type FoodAnalysisStatus =
  | 'pending'
  | 'processing'
  | 'needs_review'
  | 'done'
  | 'failed'

/** Значение распознанного поля с уверенностью и исходным фрагментом. */
export interface FoodAnalysisField {
  value: number | null
  confidence: number
  raw: string | null
}

/**
 * Структура `parsed` из `FoodAnalysisRead` (результат `label_parser`).
 *
 * Ключи необязательны: парсер не додумывает значения, поэтому отсутствующее
 * поле означает «на этикетке не распознано», а не ноль.
 */
export interface FoodAnalysisParsed {
  brand?: string | null
  product_name?: string | null
  species?: FoodSpecies | null
  life_stage?: LifeStage
  form?: FoodForm
  guaranteed_analysis?: GuaranteedAnalysis
  kcal_me_per_kg?: number | null
  ingredients?: string | null
  is_complete?: boolean | null
  confidence?: number
  fields?: Record<string, FoodAnalysisField>
  warnings?: string[]
  text_length?: number
}

/** Анализ этикетки в ответах API (без приватного пути к фото). */
export interface FoodAnalysis {
  id: number
  status: FoodAnalysisStatus
  parsed: FoodAnalysisParsed
  confidence: number | null
  warnings: string[]
  ocr_text: string | null
  error: string | null
  created_at: string
  processed_at: string | null
}

/** Тело `POST /v1/nutrition/analyses/{id}/confirm`. */
export interface FoodAnalysisConfirm {
  brand: string
  product_name: string
  species: FoodSpecies
  life_stage: LifeStage
  form: FoodForm
  is_complete?: boolean | null
  guaranteed_analysis?: GuaranteedAnalysis
  kcal_me_per_kg?: number | null
  ingredients?: string | null
  aafco_statement?: string | null
  confidence?: number | null
}

/** Страница истории анализов этикеток. */
export interface FoodAnalysisList {
  items: FoodAnalysis[]
  total: number
  limit: number
  offset: number
}

/** Тело `POST /v1/nutrition/energy/preview`. */
export interface EnergyPreviewRequest {
  patient_id?: number | null
  species: Species
  weight_kg: number
  birth_date?: string | null
  neutered?: boolean
  activity_level?: ActivityLevel
  bcs?: number | null
  target_weight_kg?: number | null
  conditions?: string[]
  pregnant?: boolean
  lactating?: boolean
  litter_size?: number | null
}

/** Результат детерминированного расчёта энергии и воды. */
export interface EnergyPreview {
  rer_kcal: number
  mer_kcal: number
  mer_factor: number
  kcal_min: number
  kcal_max: number
  water_ml_min: number
  water_ml_max: number
  target_weight_kg: number | null
  warnings: string[]
}

/** Позиция плана кормления. */
export interface FeedingPlanItem {
  id: number
  food_id: number
  role: PlanRole
  grams_per_day: number
  kcal_per_day: number
  meals_per_day: number
  schedule: string[]
  notes: string | null
}

/** План кормления с энергией, флагами и позициями. */
export interface FeedingPlan {
  id: number
  patient_id: number
  version: number
  status: PlanStatus
  rer_kcal: number
  mer_kcal: number
  mer_factor: number
  kcal_target_min: number
  kcal_target_max: number
  water_ml_min: number
  water_ml_max: number
  bcs: number | null
  target_weight_kg: number | null
  vet_review_required: boolean
  safety_flags: string[]
  explanation: string
  sources: string[]
  created_at: string
  valid_until: string | null
  items: FeedingPlanItem[]
}

/** Тело `POST /v1/nutrition/plans`. */
export interface PlanCreate {
  patient_id: number
  food_id: number
  meals_per_day?: number
  schedule?: string[] | null
}

/** Страница списка планов. */
export interface PlanList {
  items: FeedingPlan[]
  total: number
  limit: number
  offset: number
}

/** Запись клинического ревью. */
export interface NutritionReview {
  id: number
  /** Заполнен для ревью плана кормления; для рецепта — ``null``. */
  plan_id: number | null
  /** Заполнен для ревью домашнего рациона; для плана — ``null``. */
  recipe_id: number | null
  patient_id: number
  status: ReviewStatus
  comment: string | null
  reviewer_id: number | null
  rules_version: string
  created_at: string
  resolved_at: string | null
}

/** Тело `POST /v1/nutrition/reviews/{review_id}/decide`. */
export interface ReviewDecision {
  decision: ReviewDecisionValue
  comment?: string | null
}

/** Страница очереди или истории ревью. */
export interface ReviewList {
  items: NutritionReview[]
  total: number
}

/** Краткая запись истории ревью в контексте ревьюера. */
export interface ReviewHistoryItem {
  id: number
  status: ReviewStatus
  comment: string | null
  reviewer_id: number | null
  created_at: string
  resolved_at: string | null
}

/** Карточка питомца в контексте ревью (без контактов владельца). */
export interface ReviewContextPatient {
  id: number
  name: string
  species: Species
  breed: string | null
  birth_date: string | null
  weight: number | null
  known_allergies: string | null
  chronic_conditions: string | null
}

/** Профиль питания питомца в контексте ревью. */
export interface ReviewContextProfile {
  neutered: boolean
  activity_level: ActivityLevel
  bcs: number | null
  mcs: number | null
  target_weight_kg: number | null
  diet_type: DietType
  food_allergies: string | null
  medical_conditions: string[]
  notes: string | null
  current_food_id: number | null
}

/** Позиция плана с названием корма в контексте ревью. */
export interface ReviewContextPlanItem {
  food_id: number
  food_brand: string
  food_name: string
  role: PlanRole
  grams_per_day: number
  kcal_per_day: number
  meals_per_day: number
  schedule: string[]
  notes: string | null
}

/** План кормления в контексте ревью. */
export interface ReviewContextPlan {
  id: number
  patient_id: number
  version: number
  status: PlanStatus
  rer_kcal: number
  mer_kcal: number
  mer_factor: number
  kcal_target_min: number
  kcal_target_max: number
  water_ml_min: number
  water_ml_max: number
  bcs: number | null
  target_weight_kg: number | null
  vet_review_required: boolean
  safety_flags: string[]
  explanation: string
  sources: string[]
  rules_version: string | null
  created_at: string
  valid_until: string | null
  items: ReviewContextPlanItem[]
}

/** Позиция рецепта с названием ингредиента для контекста ревью. */
export interface ReviewContextRecipeItem {
  ingredient_id: number
  ingredient_name_ru: string
  ingredient_name_en: string
  grams: number
  state: RecipeItemState
  note: string | null
}

/** Домашний рацион в контексте ревью. */
export interface ReviewContextRecipe {
  id: number
  patient_id: number
  name: string
  status: RecipeStatus
  is_active: boolean
  total_kcal: number
  total_grams: number
  nutrients: RecipeNutrients
  adequacy: RecipeAdequacy
  kcal_per_day: number | null
  grams_per_day: number | null
  meals_per_day: number
  cooking_loss: number
  rules_version: string | null
  reviewer_id: number | null
  reviewed_at: string | null
  review_comment: string | null
  created_at: string
  updated_at: string
  items: ReviewContextRecipeItem[]
}

/** Полный контекст ревью для ветеринара-нутрициолога. */
export interface ReviewContext {
  review: NutritionReview
  history: ReviewHistoryItem[]
  patient: ReviewContextPatient
  profile: ReviewContextProfile | null
  plan: ReviewContextPlan | null
  recipe: ReviewContextRecipe | null
}

/** Единый формат ошибки API питания. */
export interface NutritionError {
  status: number
  detail: string
  code?: string
}

/**
 * Коды предупреждений и ошибок домена питания.
 *
 * Часть кодов приходит в `detail` (например, `review_required`), часть — в
 * `warnings`/`safety_flags` планов и расчётов.
 */
// --- Домашние рационы и ингредиенты (T-216, T-218, T-219) -----------------

/** Статус домашнего рациона. */
export type RecipeStatus =
  | 'draft'
  | 'submitted'
  | 'approved'
  | 'changes_requested'
  | 'rejected'
  | 'archived'

/** Состояние ингредиента в рецепте. */
export type RecipeItemState = 'raw' | 'cooked'

/** Базис нутриентного профиля ингредиента. */
export type IngredientBasis =
  | 'per_100g_raw'
  | 'per_100g_cooked'
  | 'per_100g_dry'

/** Важность находки adequacy. */
export type AdequacySeverity = 'info' | 'warning' | 'critical'

/**
 * Нутриентный профиль ингредиента на 100 г в выбранном базисе.
 *
 * Макронутриенты, Ca/P, таурин, арахидоновая кислота и омега-3 — граммы;
 * минералы — мг; витамины A/D/E — IU. `null` означает «данных нет», а не ноль.
 */
export interface IngredientNutrients {
  water?: number | null
  protein?: number | null
  fat?: number | null
  fiber?: number | null
  ash?: number | null
  kcal?: number | null
  calcium?: number | null
  phosphorus?: number | null
  taurine?: number | null
  arachidonic_acid?: number | null
  zinc?: number | null
  iron?: number | null
  copper?: number | null
  vitamin_a?: number | null
  vitamin_d?: number | null
  vitamin_e?: number | null
  omega3?: number | null
}

/** Ингредиент нутриентной базы (USDA FDC или ручная запись). */
export interface Ingredient {
  id: number
  name_ru: string
  name_en: string
  category: string
  species: FoodSpecies
  basis: IngredientBasis
  nutrients: IngredientNutrients
  is_supplement: boolean
  confidence: number | null
  source_ref: string | null
}

/** Страница поиска ингредиентов. */
export interface IngredientList {
  items: Ingredient[]
  total: number
  limit: number
  offset: number
}

/** Позиция сохранённого рецепта. */
export interface RecipeItem {
  id: number
  ingredient_id: number
  grams: number
  state: RecipeItemState
  note: string | null
}

/** Тело позиции при создании/изменении рецепта. */
export interface RecipeItemInput {
  ingredient_id: number
  grams: number
  state?: RecipeItemState
  note?: string | null
}

/** Итоговые нутриенты рецепта (ключи совпадают с `recipes.py`). */
export type RecipeNutrients = Record<string, number | null>

/** Одна находка adequacy рецепта. */
export interface AdequacyFinding {
  code: string
  severity: AdequacySeverity
  nutrient: string
  message_ru: string
  action_ru: string
  /** Необязательный английский текст; при отсутствии показываем русский. */
  message_en?: string | null
  action_en?: string | null
}

/** Результат детерминированной проверки рецепта. */
export interface RecipeAdequacy {
  findings: AdequacyFinding[]
  nutrient_data_incomplete: boolean
  activation_allowed: boolean
  vet_review_required?: boolean
}

/** Домашний рацион с итогами, adequacy и позициями. */
export interface Recipe {
  id: number
  patient_id: number
  name: string
  status: RecipeStatus
  is_active: boolean
  total_kcal: number
  total_grams: number
  nutrients: RecipeNutrients
  adequacy: RecipeAdequacy
  kcal_per_day: number | null
  grams_per_day: number | null
  meals_per_day: number
  cooking_loss: number
  rules_version: string | null
  reviewer_id: number | null
  reviewed_at: string | null
  review_comment: string | null
  created_at: string
  updated_at: string
  items: RecipeItem[]
}

/** Тело `POST /v1/nutrition/recipes`. */
export interface RecipeCreate {
  patient_id: number
  name: string
  items: RecipeItemInput[]
  meals_per_day?: number
  cooking_loss?: number
}

/** Тело `PATCH /v1/nutrition/recipes/{recipe_id}`. */
export interface RecipePatch {
  name?: string
  items?: RecipeItemInput[]
  meals_per_day?: number
  cooking_loss?: number
}

/** Страница списка рецептов питомца. */
export interface RecipeList {
  items: Recipe[]
  total: number
  limit: number
  offset: number
}

// --- Дневник кормления, вес/BCS и отчёт врачу (T-211) ----------------------

/** Запись дневника кормления в ответах API. */
export interface FeedingLog {
  id: number
  patient_id: number
  food_id: number | null
  amount_g: number
  /** Калории всегда пересчитаны сервером по калорийности корма. */
  kcal: number
  eaten_at: string
  note: string | null
}

/** Тело `POST /v1/nutrition/logs`. */
export interface FeedingLogCreate {
  patient_id: number
  food_id: number
  amount_g: number
  eaten_at?: string | null
  note?: string | null
}

/** Страница дневника кормления. */
export interface FeedingLogList {
  items: FeedingLog[]
  total: number
  limit: number
  offset: number
}

/** Измерение веса и BCS в ответах API. */
export interface WeightLog {
  id: number
  patient_id: number
  weight_kg: number
  bcs: number | null
  measured_at: string
}

/** Тело `POST /v1/nutrition/weights`. */
export interface WeightLogCreate {
  patient_id: number
  weight_kg: number
  bcs?: number | null
  measured_at?: string | null
}

/** Страница измерений веса. */
export interface WeightLogList {
  items: WeightLog[]
  total: number
  limit: number
  offset: number
}

/** Markdown-отчёт для ветеринарного врача. */
export interface VetReport {
  patient_id: number
  markdown: string
  generated_at: string
}

export type NutritionWarningCode =
  | 'vet_review_required'
  | 'high_risk_condition'
  | 'cat_weight_loss_risk'
  | 'not_complete_food'
  | 'completeness_unknown'
  | 'life_stage_mismatch'
  | 'missing_calories'
  | 'species_mismatch'
  | 'patient_weight_required'
  | 'review_required'
  | 'nutrient_data_incomplete'
  | 'taurine_gap'
  | 'arachidonic_gap'
  | 'ca_p_imbalance'
  | 'calcium_gap'
  | 'protein_gap'
  | 'fat_gap'
  | 'raw_diet_risk'
  | 'cooking_loss_applied'
