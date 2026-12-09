# Android: питание в существующем приложении (T-220, T-210)

**Дата:** 2026-12-10
**Задачи:** T-220 «Android: nutrition-first вход без отдельного приложения»,
T-210 «Нативная камера/галерея и офлайн-очередь фото»
**Связано:** [Design_v2_Nutrition.md](Design_v2_Nutrition.md) §12 и §12.1,
[NUTRITION_UX_SPEC.md](NUTRITION_UX_SPEC.md) §9,
[NUTRITION_ROADMAP.md](NUTRITION_ROADMAP.md) T-220,
[ANDROID_RUSTORE_ROADMAP.md](ANDROID_RUSTORE_ROADMAP.md).

---

## 1. Почему одно приложение

Отдельный APK под питание не делаем (решение владельца продукта, Design v2 §12.1):

1. Авторизация, JWT, карточки питомцев, API и релизный пайплайн уже есть в
   текущем Capacitor-приложении; второй APK продублировал бы их и создал два
   источника правды.
2. Два приложения — это две сборки, две подписи, две модерации RuStore и риск
   расхождения версий.
3. Пользователю нужен один питомец и один план в одном месте.
4. Аналитика и клиническое ревью должны видеть единый профиль.

Вместо форка используем входные точки внутри одного приложения:

- статический ярлык на рабочем столе «Составить рацион»;
- deep link `vetassistant://nutrition` и `vetassistant://nutrition/{patientId}`;
- nutrition-first onboarding: при открытии по ярлыку/ссылке сразу показывается
  раздел «Питание», чат остаётся доступен через сайдбар.

Если позже понадобится отдельная витрина, делаем product flavor
(`applicationIdSuffix`, своя иконка/название) из этого же репозитория, а не
форк.

## 2. Статический ярлык

Файл: `frontend/android/app/src/main/res/xml/shortcuts.xml`.
Подключение: `<meta-data android:name="android.app.shortcuts"
android:resource="@xml/shortcuts" />` внутри `MainActivity` в
`AndroidManifest.xml`.

| Поле | Значение |
|---|---|
| `shortcutId` | `nutrition` |
| `shortcutShortLabel` | `@string/shortcut_nutrition_short` — «Составить рацион» |
| `shortcutLongLabel` | `@string/shortcut_nutrition_long` — «План питания питомца» |
| `shortcutDisabledMessage` | `@string/shortcut_nutrition_disabled` |
| `icon` | `@mipmap/ic_launcher` (существующая иконка) |
| intent action | `android.intent.action.VIEW` |
| targetPackage | `ru.vetassistant.app` |
| targetClass | `ru.vetassistant.app.MainActivity` |
| data | `vetassistant://nutrition` |

Ярлык намеренно ведёт **без patient id**: пользователь сам выберет питомца в
разделе, а при отсутствии карточки увидит CTA «Создать карточку» (T-208).

> Почему пакет указан явно, а не `${applicationId}`: подстановка
> `${applicationId}` работает только в `AndroidManifest.xml`. В `res/xml/*`
> AAPT2 её не заменяет, и ярлык с такой строкой не запустится. Значение
> совпадает с `applicationId` из `frontend/android/app/build.gradle`.

## 3. Deep link

Манифест содержит отдельный `intent-filter` (существующие `patient`/`open`
не тронуты):

```xml
<intent-filter android:autoVerify="false">
    <action android:name="android.intent.action.VIEW" />
    <category android:name="android.intent.category.DEFAULT" />
    <category android:name="android.intent.category.BROWSABLE" />
    <data android:scheme="vetassistant" android:host="nutrition" />
</intent-filter>
```

Поддерживаемые ссылки:

| Ссылка | Поведение |
|---|---|
| `vetassistant://nutrition` | открыть раздел «Питание», питомец не меняется |
| `vetassistant://nutrition/{patientId}` | открыть раздел и выбрать питомца |
| `vetassistant://nutrition?patient={patientId}` | то же (query-форма) |
| `vetassistant://nutrition/analysis/{id}` | открыть раздел без выбора питомца (id анализа пока не передаётся на клиент) |
| `vetassistant://patient/{id}`, `vetassistant://open?patient={id}` | прежнее поведение T-184: карточка питомца |

Разбор ссылок — `frontend/src/lib/native.ts`:

- `parseNativeDeepLink()` — чистый парсер (покрыт `native.test.ts`);
- `registerNativeDeepLinks({ onPatient, onNutrition })` — подписка на
  `appUrlOpen`; `onNutrition(patientId | null)`;
- холодный старт (запуск по ярлыку/ссылке) читается через
  `App.getLaunchUrl()`, потому что в этом случае `appUrlOpen` не срабатывает;
- ссылка, пришедшая до готовности UI, кладётся в `pending` и отдаётся при
  регистрации обработчиков; в `App.tsx` id питомца из ссылки, пришедшей до
  логина, запоминается и применяется после авторизации.

`App.tsx` при `onNutrition(patientId)` вызывает `setActiveView('nutrition')`,
а при наличии id выбирает питомца через `handleSelectPatient` /
`refreshPatients({ selectId })`.

## 4. Nutrition-first onboarding

Отдельного экрана нет — используется существующий раздел:

- открытие по ярлыку/ссылке переключает `activeView` на `nutrition`;
- если питомцев нет, `NutritionPage` показывает empty state «Сначала выберите
  питомца» с кнопкой «Создать карточку» (T-208);
- после создания карточки пользователь остаётся в разделе питания;
- чат не ломается: сайдбар и кнопка «Чат» работают как раньше.

## 5. Как проверить

Подготовка (Windows, из `frontend`):

```powershell
npm run build
npx cap sync android
```

Установить debug-сборку на подключённое устройство/эмулятор и проверить:

```powershell
# Раздел «Питание» без питомца
adb shell am start -a android.intent.action.VIEW -d "vetassistant://nutrition"

# Раздел «Питание» с питомцем (id должен принадлежать пользователю)
adb shell am start -a android.intent.action.VIEW -d "vetassistant://nutrition/1"

# Регресс T-184: карточка питомца
adb shell am start -a android.intent.action.VIEW -d "vetassistant://patient/1"

# Ярлык: долгое нажатие на иконку приложения → «Составить рацион»
```

Ожидаемо:

1. Приложение открывается (не падает), активен раздел «Питание».
2. Выбранный в ссылке питомец подсвечен в селекторе; при неверном id раздел
   открывается без выбора, текущий питомец не сбрасывается.
3. После «холодного» запуска по ссылке поведение то же (проверяется
   `getLaunchUrl`).
4. Если пользователь не авторизован, после входа открывается «Питание», а
   питомец из ссылки выбирается автоматически.

### 5.1. Проверка камеры и офлайн-очереди на устройстве

1. Открыть «Питание» → «Корма» → «Сканер».
2. Нажать «Снять фото»: Android один раз спрашивает разрешение камеры.
3. Отказать в разрешении → должен появиться баннер «Нет доступа к камере» с
   инструкцией открыть настройки; повторное нажатие снова показывает баннер,
   приложение не падает.
4. Выдать разрешение в настройках и снять этикетку → превью, прогресс
   загрузки и обычный результат анализа. Кнопка «Галерея» открывает выбор
   одного фото.
5. Включить авиарежим, снять/выбрать фото → «Фото сохранено, отправим при
   подключении». Фото > 2 МБ не сохраняется и показывает ошибку.
6. Выключить авиарежим → первое отложенное фото автоматически уходит на
   сервер и исчезает из очереди.

Сбросить/выдать разрешение и посмотреть логи:

```powershell
adb shell pm revoke ru.vetassistant.app android.permission.CAMERA
adb shell pm grant ru.vetassistant.app android.permission.CAMERA
adb shell dumpsys package ru.vetassistant.app | Select-String "CAMERA"
adb logcat | Select-String "Capacitor|Camera"
```

Полезные команды:

```powershell
adb logcat | Select-String "Capacitor"
adb shell dumpsys package ru.vetassistant.app | Select-String "vetassistant"
```

## 6. Ограничения

- `vetassistant://nutrition/analysis/{id}` пока открывает только раздел:
  экран анализа фото появится вместе с T-210/анализом этикеток.
- HTTPS App Links (`https://app.ai-pets.ru/nutrition/...`) не настраивались:
  нужен `assetlinks.json` и подтверждение домена; сейчас используется только
  custom scheme.
- Статический ярлык не динамический: список питомцев в ярлыке не показываем
  (dynamic shortcuts потребуют нативного кода и синхронизации).
- T-210 добавляет только разрешение `CAMERA` (по требованию, без фона).
  Доступ к галерее на Android 13+ выдаётся системным photo picker; лишние
  `READ_MEDIA_*` в манифест не добавлялись. В анкете RuStore нужно объявить
  камеру/фото и retention 30 дней.
- Идентификатор питомца в ссылке не является авторизацией: сервер всё равно
  проверяет `user_id`, чужой id даёт 404.

## 7. Камера и галерея (T-210)

Плагин: `@capacitor/camera` 8.2.8 (`npx cap sync android` регистрирует
`capacitor-camera` в нативных проектах). Разрешение `CAMERA` объявлено в
`AndroidManifest.xml`; запрашивается только по нажатию «Снять фото», без
фонового доступа и без записи в галерею.

Помощники в `frontend/src/lib/native.ts`:

| Функция | Поведение |
|---|---|
| `isCameraAvailable()` | `Capacitor.isNativePlatform()`: true только внутри приложения |
| `takePhoto()` | `Camera.getPhoto({ resultType: Uri, source: Camera, quality: 85, width: 2048, correctOrientation: true })`, затем `fetch(webPath)` → `Blob` → `File` |
| `pickPhoto()` | то же с `source: Photos` (одно изображение) |

Ошибки:

- отмена пользователем (`TakePhotoCancelled` / `ChooseMediaCancelled`) —
  `null`, без баннера и без повторной попытки;
- отказ в разрешении (`CameraPermissionDenied` / `GalleryPermissionDenied`) —
  `CameraError` с кодом `permission_denied`; UI показывает баннер с путём
  «Настройки → Приложения → VetAssistant → Разрешения»;
- нет камеры/не читается файл — `CameraError` с кодом `no_camera` или
  `read_failed`, UI предлагает галерею или повтор.

Web fallback: вне Capacitor `takePhoto()`/`pickPhoto()` возвращают `null`, а
`FoodScanner` рендерит прежние `<input type="file" capture="environment">` и
`<input type="file">`. Downscale до 2048 px и JPEG 0.85 остаётся общим —
нативные фото проходят тот же `downscalePhoto()` и `uploadFoodPhoto()`.

Выбранное фото сначала проверяется (`photoErrorKey`, до 8 МБ), затем
уменьшается и отправляется в `/v1/nutrition/foods/analyze-photo`. Логика
загрузки не дублируется.

### 7.1. Офлайн-очередь фото

Если сеть недоступна (`!navigator.onLine` или offline-состояние приложения),
фото не теряется:

- файл до **2 МБ** сохраняется в `localStorage` под ключом
  `vetassistant:nutrition:offline-photos` как
  `{ id, name, type, dataUrl, createdAt }`;
- UI показывает «Фото сохранено, отправим при подключении» и количество
  отложенных фото; существующий офлайн-баннер раздела не меняется;
- при появлении сети первый элемент очереди автоматически превращается
  обратно в `File`, проходит обычный downscale/upload и удаляется из очереди;
- файл больше 2 МБ не сохраняется: показывается понятная ошибка
  «Для офлайн-очереди фото должно быть не больше 2 МБ»;
- если `localStorage` недоступен или переполнен, показывается ошибка
  сохранения, сканер продолжает работать.

Ограничения очереди:

- data URL увеличивает размер примерно на 33 %, поэтому лимит файла 2 МБ, а
  не 5 МБ;
- `localStorage` на Android обычно ограничен ~5 МБ на origin: хранить тяжёлые
  изображения «навсегда» нельзя, очередь очищается после отправки;
- очередь не является медицинской записью: при очистке данных приложения она
  пропадает. Для долговременного черновика позже используем Preferences/SQLite
  (Design v2 §12), но не для самих изображений.

## 8. Файлы задач

T-220:

- `frontend/android/app/src/main/res/xml/shortcuts.xml` — новый ярлык;
- `frontend/android/app/src/main/res/values/strings.xml` — подписи ярлыка
  (атрибуты `shortcut*Label` принимают только string resource);
- `frontend/android/app/src/main/AndroidManifest.xml` — meta-data + фильтр
  `nutrition`;
- `frontend/src/lib/native.ts` — парсер и обработчики deep links;
- `frontend/src/lib/native.test.ts` — тесты парсинга;
- `frontend/src/App.tsx` — переход в «Питание» и выбор питомца;
- `docs/development/ANDROID_NUTRITION.md` — этот документ.

T-210:

- `frontend/package.json`, `frontend/package-lock.json` — `@capacitor/camera`;
- `frontend/src/lib/native.ts` — `isCameraAvailable`, `takePhoto`, `pickPhoto`,
  `CameraError`;
- `frontend/src/features/nutrition/FoodScanner.tsx` — нативные кнопки,
  fallback, офлайн-очередь, баннер разрешений;
- `frontend/src/features/nutrition/scanner.test.tsx` — тесты UI и очереди;
- `frontend/src/lib/native.test.ts` — тесты камеры/галереи;
- `frontend/src/locales/{ru,en}.json` — тексты кнопок, очереди и ошибок;
- `frontend/android/app/src/main/AndroidManifest.xml` — `CAMERA`;
- `docs/development/ANDROID_NUTRITION.md` — этот документ.
