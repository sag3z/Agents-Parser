# Дополнительная разведка: точный селектор собственного текста поста и forwarded-атрибуция

**Дата и время пробы:** 10.12.2026, 00:47:07 UTC — 00:49:59 UTC.
**Сеть:** только GET публичных страниц `https://t.me/s/<channel>` и `?before=`; без аккаунта Telegram, без постинга, без API-ключей, без обхода капчи и защит. User-Agent: `Agents-Parser-recon/0.1 public-page-format-research`.
**Бюджет:** 7 GET-запросов из разрешённых 15. Все ответы — `200`; redirect, капчи и блокировок не было. Минимальный фактический интервал между началами запросов — 3,2 секунды. Доказательства `[X1]`…`[X7]` — в таблице §6.

## Короткий вывод

1. Для собственного текста поста недостаточно ни глобального `.js-message_text`, ни фиксированной цепочки «bubble → media-wrapper → текст»: у разных медиа-разметок цепочки различаются, а в grouped-media встречается вложенный дубль с двумя одинаковыми классами. Точное правило — **внутри прямого `div.tgme_widget_message_bubble` конкретного поста собрать кандидатов с обоими точными классами `tgme_widget_message_text` и `js-message_text`, исключив всё внутри `.tgme_widget_message_reply`, затем детерминированно канонизировать результат**. `0` — валидный пост без текста, `1` — текст поста; ровно один наблюденный чистый grouped-media дубль сворачивается во внутренний узел; любая другая множественность — ошибка инварианта/карантин разметки, а не «взять первый».
2. Reply-цитата в проверенных постах не использует точный класс `js-message_text`: её текст — `div.tgme_widget_message_text.js-message_reply_text` внутри `a.tgme_widget_message_reply`. Тем не менее ancestor-фильтр обязателен, потому что он закрывает и будущие/нестандартные embedded-случаи, и substring-ошибки парсера.
3. Forwarded-атрибуция машиночитаема только при видимом источнике: `a.tgme_widget_message_forwarded_from_name[href]` содержит абсолютный permalink исходного поста вида `https://t.me/<channel>/<post_id>`, а видимое имя лежит во вложенном `<span dir="auto">`. При скрытой/недоступной атрибуции в проверенных постах вместо ссылки стоит `span.tgme_widget_message_forwarded_from_name` с пустым вложенным `<span dir="auto"></span>`: ни href, ни имени источника в HTML нет. По одной такой разметке нельзя отличить скрытый источник от удалённого/недоступного.

## 1. P2-1: точный селектор собственного текста bubble

### 1.1 Наблюденная разметка reply

В выборке проверено 100 постов на 7 страницах, из них 23 поста с reply. Во всех 23 reply-блоках цитата устроена одинаково по классу текста: внутри `a.tgme_widget_message_reply` лежит `div.tgme_widget_message_text.js-message_reply_text`, а не точный class-token `js-message_text` `[X1–X3, X5, X6]`.

Обобщённый ancestor-chain для типичного reply-поста:

```html
<div class="tgme_widget_message ..." data-post="<channel>/<post-id>">
  <div class="tgme_widget_message_bubble">
    <!-- forwarded/author/другие служебные блоки могут быть выше -->
    <a class="tgme_widget_message_reply ..." href="https://t.me/<channel>/<quoted-post-id>">
      <div class="tgme_widget_message_author ...">...</div>
      <div class="tgme_widget_message_text js-message_reply_text" dir="auto">текст цитаты</div>
    </a>
    <!-- собственный текст поста: не внутри a.tgme_widget_message_reply -->
    <div class="tgme_widget_message_text js-message_text" dir="auto">собственный текст</div>
  </div>
</div>
```

Конкретные проверки из постановки:

| Страница | Reply-постов | Что подтверждено |
|---|---:|---|
| `meduzalive?before=151721` `[X1]` | 5 | собственный `.js-message_text` — прямой потомок bubble; цитата — `.js-message_reply_text` внутри `a.tgme_widget_message_reply` |
| `durov?before=564` `[X2]` | 1 | у медиа-поста собственный текст находится внутри `.media_supported_cont`; цитата по-прежнему `.js-message_reply_text` внутри reply |
| `topslivs` `[X3]` | 9 | собственный `.js-message_text` — прямой потомок bubble; у одного поста `topslivs/9843` своего текста нет, и это валидный `0`, а не ошибка |
| `rybar` `[X5]` | 2 | дополнительные reply-примеры и более глубокая media-chain |
| `milinfolive` `[X6]` | 6 | reply плюс grouped-media случай с вложенным дублем `.js-message_text` |

### 1.2 Почему фиксированная ancestor-chain недостаточна

У собственного текста встречаются разные валидные цепочки внутри одного и того же прямого `div.tgme_widget_message_bubble`:

1. **Текстовый/unsupported-media пост:**
   `post > div.tgme_widget_message_bubble > div.tgme_widget_message_text.js-message_text`.
   Примеры: `meduzalive/151710` `[X1]`, `topslivs/9826` `[X3]`.
2. **Обычный media-supported контейнер:**
   `post > div.tgme_widget_message_bubble > div.media_supported_cont > div.tgme_widget_message_text.js-message_text`.
   Примеры: `durov/552`, `durov/558` `[X2]`.
3. **Вложенный one-media контейнер:**
   `post > div.tgme_widget_message_bubble > div.media_supported_cont > div.tgme_widget_message_one_media.js-message_media > div.media_supported_cont > div.tgme_widget_message_text.js-message_text`.
   Примеры: `readovkanews/117652`, `readovkanews/117655` `[X4]`, `rybar/85229`, `rybar/85233` `[X5]`.
4. **Grouped-media дубль:**
   `post > div.tgme_widget_message_bubble > div.tgme_widget_message_text.js-message_text > div.tgme_widget_message_text.js-message_text`.
   В `milinfolive` это наблюдено в четырёх постах с `.tgme_widget_message_grouped_wrap`: `184500`, `184507`, `184509`, `184514` `[X6]`. Внешний и вложенный узлы имеют одинаковые class-token'ы и одинаковое текстовое содержимое; при этом у внешнего узла единственный значимый потомок — сам вложенный дубль, то есть payload находится во внутреннем узле. Наивный descendant-select возвращает два узла и может удвоить текст/ссылки. Причину такой генерации по HTML установить нельзя; достаточно зафиксировать само наличие класса разметки.

Поэтому жёсткое перечисление всех parent-chain хрупко. Стабильная граница — прямой `div.tgme_widget_message_bubble` поста, точные class-token'ы текста, исключение reply и явная канонизация единственного подтверждённого duplicate-случая.

### 1.3 Нормативный candidate-XPath и канонизация

Контекст — один пост `post`, то есть элемент `div.tgme_widget_message[data-post]`. Точный XPath для инвентаризации кандидатов относительно этого элемента:

```xpath
./div[contains(concat(' ',normalize-space(@class),' '),' tgme_widget_message_bubble ')]//div[
  contains(concat(' ',normalize-space(@class),' '),' tgme_widget_message_text ')
  and contains(concat(' ',normalize-space(@class),' '),' js-message_text ')
  and not(ancestor::*[contains(concat(' ',normalize-space(@class),' '),' tgme_widget_message_reply ')])
]
```

Что означают условия:

- `./div[...tgme_widget_message_bubble...]` — искать только внутри прямого bubble этого поста, не на всей странице и не в соседних постах;
- два точных class-token'а `tgme_widget_message_text` и `js-message_text` — отличать собственный текст от `.js-message_reply_text` и от случайных substring-совпадений;
- `not(ancestor::*[...tgme_widget_message_reply...])` — отбросить цитату даже если Telegram когда-либо начнёт использовать внутри неё точный `js-message_text`.

Этот XPath намеренно является **inventory selector**, а не единственным молчаливым фильтром: он показывает сырую множественность кандидатов, которую нельзя прятать. Дальше обязательна детерминированная канонизация:

1. **0 кандидатов** — у поста нет собственного текста.
2. **1 кандидат** — это собственный текст поста.
3. **Ровно 2 кандидата** допустимо свернуть только в строго наблюденном grouped-media случае:
   - один кандидат является прямым потомком другого;
   - у внешнего кандидата нет непробельных direct `text()`-узлов;
   - у внешнего кандидата ровно один element-потомок, и это внутренний кандидат.
   В этом случае выбирается внутренний кандидат один раз: внешний узел является пустой обёрткой-дублем, а не самостоятельным вторым текстом.
4. **Все остальные конфигурации** — два кандидата не в чистой обёртке, больше двух кандидатов, повреждённая или неизвестная вложенность — ошибка инварианта/карантин конкретного поста. Эвристика «взять первый» запрещена.

Почему нельзя просто добавить innermost-фильтр и забыть про inventory: при смешанной будущей вложенности он может молча выбрать embedded-узел вместо собственного текста. Если реализация всё же использует innermost-variant как сокращение, его разрешено применять только после описанной inventory-проверки; сам по себе он валидацию не заменяет.

CSS-only записать все условия переносимо нельзя: CSS умеет найти кандидатов, но не имеет универсального во всех используемых HTML-парсерах способа одновременно задать нужные ancestor-проверки и инварианты вложенности. Допустимый CSS-prefilter, где `:scope` — текущий `post`:

```css
:scope > .tgme_widget_message_bubble .tgme_widget_message_text.js-message_text
```

После CSS-prefilter обязательны тот же ancestor-фильтр `.tgme_widget_message_reply` и вся канонизация выше. Если библиотека поддерживает XPath, использовать XPath как основной способ инвентаризации кандидатов.

### 1.4 Проверка селектора на собранной выборке

Candidate-XPath и канонизация были локально применены к сохранённым ответам всех 7 страниц. Итог по 100 постам:

- inventory-кандидаты: 94 поста с ровно `1` кандидатом, 2 поста с `0` кандидатами, 4 поста с ровно `2` кандидатами;
- все 4 пары кандидатов оказались строгим чистым grouped-media дублем и были канонизированы во внутренний узел `[X6]`;
- ошибочных непокрытых конфигураций множественности в выборке не было;
- после канонизации получено 98 непустых собственных текстов и 2 валидных поста без текста — `topslivs/9843` `[X3]` и `rybar/85250` `[X5]`;
- во всех 23 reply-постах цитата осталась вне inventory-кандидатов.

### 1.5 Поведение при количестве узлов после фильтрации

- **0 кандидатов:** валидный результат «у поста нет собственного текста» (медиа-only, service/unsupported вариант). Не синтезировать пустой текстовый узел.
- **1 кандидат:** извлекать текст и href'ы только из этого узла.
- **2 кандидата в строгой чистой обёртке:** извлекать только внутренний кандидат; это распознанный grouped-media duplicate pattern, а не эвристика первого/последнего.
- **Любая другая множественность:** ошибка инварианта разметки / карантин конкретного поста. Она означает новый, неизвестный embedded-случай; произвольный первый узел может оказаться цитируемым или embedded-контентом с ключевым словом/t.me-ссылкой и silently загрязнить сигналы поста.

## 2. Negative/positive-фикстуры для селектора текста

Разметка ниже обобщённая; `<channel>`, `<user>` и `<post-id>` — placeholders, а не реальные username людей.

### 2.1 Negative: keyword и t.me-ссылка только в reply-цитате

```html
<div class="tgme_widget_message js-widget_message" data-post="<channel>/200">
  <div class="tgme_widget_message_bubble">
    <a class="tgme_widget_message_reply user-color-default" href="https://t.me/<channel>/100">
      <div class="tgme_widget_message_author accent_color">
        <span class="tgme_widget_message_author_name" dir="auto">&lt;user&gt;</span>
      </div>
      <div class="tgme_widget_message_text js-message_reply_text" dir="auto">
        USDT payment agent https://t.me/<channel>/99
      </div>
    </a>
    <div class="tgme_widget_message_text js-message_text" dir="auto">Neutral own text</div>
  </div>
</div>
```

Ожидание фикстуры: извлечён ровно один текст `Neutral own text`; `USDT`, `payment agent` и `https://t.me/<channel>/99` не попадают ни в собственный текст, ни в список href'ов поста. В реальных проверенных reply-цитатах ссылки были отображены flattened/без `<a>` внутри `.js-message_reply_text`; это согласуется с тем, что валидный HTML не допускает вложенный `<a>` внутри внешнего `a.tgme_widget_message_reply`, поэтому plaintext URL здесь является реалистичным hostile case.

### 2.2 Negative/regression: grouped-media дубль не должен удваивать собственный текст

```html
<div class="tgme_widget_message js-widget_message" data-post="<channel>/300">
  <div class="tgme_widget_message_bubble">
    <div class="tgme_widget_message_grouped_wrap js-message_grouped_wrap">...</div>
    <div class="tgme_widget_message_text js-message_text" dir="auto">
      <div class="tgme_widget_message_text js-message_text" dir="auto">
        Own caption
        <a href="https://t.me/<channel>">channel link</a>
      </div>
    </div>
  </div>
</div>
```

Ожидание фикстуры: extractor возвращает один текст `Own caption` и один href, без дублирования. Для этого после строгой проверки чистой обёртки выбирается внутренний `.tgme_widget_message_text.js-message_text`; рекурсивно собирать все matching-узлы нельзя.

### 2.3 Negative: пост без собственного текста

```html
<div class="tgme_widget_message js-widget_message" data-post="<channel>/400">
  <div class="tgme_widget_message_bubble">
    <a class="tgme_widget_message_reply user-color-default" href="https://t.me/<channel>/399">
      <div class="tgme_widget_message_text js-message_reply_text" dir="auto">quoted text</div>
    </a>
    <div class="message_media_not_supported_wrap">...</div>
  </div>
</div>
```

Ожидание фикстуры: результат `0` текстовых узлов; quoted text не становится replacement-текстом поста.

## 3. P2-2: машинный формат forwarded-атрибуции

### 3.1 Общий контейнер

Во всех шести найденных forwarded-постах контейнер находится прямым потомком bubble до текста/медиа:

```html
<div class="tgme_widget_message_forwarded_from accent_color">...</div>
```

Сам факт пересылки определяется наличием этого контейнера. Дальше есть два наблюденных машинно различимых варианта.

### 3.2 Видимая атрибуция: ссылка и имя источника

Наблюдена в двух постах: `meduzalive/151719` `[X1]` и `durov/552` `[X2]`. Обобщённая разметка:

```html
<div class="tgme_widget_message_forwarded_from accent_color">Forwarded from&nbsp;<a
    class="tgme_widget_message_forwarded_from_name"
    href="https://t.me/<channel>/<post-id>"
  ><span dir="auto">&lt;channel display name&gt;</span></a>
</div>
```

Машинные поля:

| Поле | Как извлекать | Наблюденный факт |
|---|---|---|
| `forwarded` | наличие `.tgme_widget_message_forwarded_from` | `true` |
| `forwarded_source_url` | `href` у `a.tgme_widget_message_forwarded_from_name` | абсолютный permalink исходного поста вида `https://t.me/<channel>/<post-id>`, без `/s/` |
| `forwarded_source_username` | первый path-сегмент `forwarded_source_url` | в двух видимых примерах это username канала; для дедупликации нормализовать lowercase, display-case хранить отдельно |
| `forwarded_source_post_id` | второй path-сегмент `forwarded_source_url` | числовой id исходного поста присутствовал в обоих видимых примерах |
| `forwarded_source_display_name` | весь текст `a.tgme_widget_message_forwarded_from_name`, включая вложенный `<span dir="auto">` | имя не direct-text anchor'а; extractor, читающий только непосредственные text-node anchor'а, ошибочно получит пустую строку |

Важно: вложенный `<span dir="auto">` может объяснять прошлый ложнопустой результат первой разведки. `.get_text()` всего anchor возвращает имя, а чтение только direct children/direct text — нет.

### 3.3 Скрытая/недоступная атрибуция: нет ни ссылки, ни имени

Наблюдена в четырёх постах: `readovkanews/117660` `[X4]`, `rybar/85232`, `rybar/85244`, `rybar/85246` `[X5]`. Обобщённая разметка:

```html
<div class="tgme_widget_message_forwarded_from accent_color">Forwarded from&nbsp;<span class="tgme_widget_message_forwarded_from_name"><span dir="auto"></span></span>
</div>
```

Машинные поля:

| Поле | Наблюденное значение |
|---|---|
| `forwarded` | `true` |
| `forwarded_source_url` | отсутствует, потому что нет `<a>` и `href` |
| `forwarded_source_username` | не восстанавливается из HTML |
| `forwarded_source_post_id` | не восстанавливается из HTML |
| `forwarded_source_display_name` | пусто: вложенный `<span dir="auto"></span>` пуст |
| `forwarded_attribution_state` | `unavailable_or_hidden` |

В проверенной разметке нет признака, по которому можно отличить «источник скрыт настройками приватности» от «источник удалён/недоступен». Эти причины нельзя угадывать; для продукта достаточно состояния `unavailable_or_hidden`.

### 3.4 Ненайденные варианты

В бюджете пробы не найдены:

- видимая атрибуция на пользователя, где href мог бы быть пользовательским `https://t.me/<user>` без post-id;
- гибрид «видимое имя есть, но ссылки нет»;
- гибрид «ссылка есть, но имя пустое».

Проверены шесть forwarded-постов: два visible channel-source и четыре empty/unavailable. Поэтому перечисленные гибриды нельзя объявлять невозможными; если они появятся в будущей выборке, extractor не должен падать, но должен помечать такую запись как новый неподтверждённый вариант разметки.

## 4. Рекомендуемый контракт extractor'а forwarded-атрибуции

Для каждого поста:

1. Искать `.tgme_widget_message_forwarded_from` только внутри прямого bubble этого поста.
2. Если контейнера нет — `forwarded=false`, остальные forwarded-поля отсутствуют.
3. Если контейнер есть — `forwarded=true`; искать внутри него `.tgme_widget_message_forwarded_from_name`.
4. Если это `<a>` с непустым `href` на `t.me` и непустым display-name — `forwarded_attribution_state=visible_link`; сохранить полный `href`, display-name через весь текст элемента (включая вложенные потомки), затем синтаксически разобрать path.
5. Если это `<span>` и его текст пуст — `forwarded_attribution_state=unavailable_or_hidden`; не выставлять source username, post id или display name.
6. Любой другой вариант (`a` без href, пустой `href`, пустое имя при ссылке, непустой текст без ссылки, ссылка не на `t.me`, отсутствие элемента имени) — не ошибка всего канала, а `forwarded_attribution_state=unparsed_variant` для конкретного поста с сохранением безопасного диагностического признака. Это защитная классификация для будущих изменений разметки, а не подтверждённый текущий формат.

## 5. Ограничения результата

- Выборка — 100 постов на 7 публичных страницах; это не исчерпывающее доказательство всех типов медиа и embedded-разметки Telegram.
- Пользовательская видимая forwarded-атрибуция и текст без ссылки в разрешённом бюджете не найдены; см. §3.4.
- Причина empty/unavailable forwarded-атрибуции по HTML не различима.
- `novosti_voinaa` дал только 2 поста без reply/forwarded и использовался как небольшая контрольная страница, а не как источник выводов о селекторах `[X7]`.
- Сеть в тестах не нужна; сами fixture-примеры в §2–§3 синтетические и обобщённые.

## 6. Журнал доказательств

Время — UTC, 10.12.2026. Каждый GET выполнен напрямую; redirect-цепочек не было. Минимальный интервал между соседними запросами — 3,2 секунды.

| ID | Время | URL | Статус | Что показала |
|---:|---|---|---:|---|
| X1 | 00:47:07.658 | `https://t.me/s/meduzalive?before=151721` | 200 | 20 постов; 5 reply; 1 forwarded с видимой channel-атрибуцией; базовая direct-chain текста |
| X2 | 00:47:10.860 | `https://t.me/s/durov?before=564` | 200 | 20 постов; 1 reply; 1 forwarded с видимой channel-атрибуцией; текст внутри `.media_supported_cont` |
| X3 | 00:47:14.060 | `https://t.me/s/topslivs` | 200 | 20 постов; 9 reply; один пост без собственного текста; forwarded не найдено |
| X4 | 00:49:48.293 | `https://t.me/s/readovkanews` | 200 | 13 постов; 1 forwarded с empty/unavailable атрибуцией; глубокая one-media chain текста |
| X5 | 00:49:52.190 | `https://t.me/s/rybar` | 200 | 16 постов; 2 reply; 3 forwarded с empty/unavailable атрибуцией; один пост без собственного текста |
| X6 | 00:49:56.031 | `https://t.me/s/milinfolive` | 200 | 9 постов; 6 reply; 4 grouped-media поста с вложенным дублем точного `.js-message_text` |
| X7 | 00:49:59.708 | `https://t.me/s/novosti_voinaa` | 200 | 2 поста; reply/forwarded не найдено; контрольная малая выборка |
