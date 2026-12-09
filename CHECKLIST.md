# Реестр возможностей

Состояния: `included` — работает и проверено; `available` — код есть, по умолчанию выключено;
`absent` — нет; `removed` — было и убрано. Нет строки — возможности нет.

| Возможность | Состояние | Где |
|---|---|---|
| Сбор новостей из шести открытых лент, каждые 10 минут | included | `sources/feeds.py`, `jobs.py` |
| Архив новостей за 60 дней для первого запуска | included | `data/archive/backfill.jsonl`, `golden-radar init` |
| Склейка повторов одной новости из разных источников | included | `jobs.py` |
| Оценка новости: тональность, пять категорий 0–5, влияние −5…+5 | included | `scoring.py` |
| Подразделения из справочника (18) | included | `config/company.yaml` |
| Объяснение оценки простыми словами | included | `scoring.py` |
| Распознавание опровержений и отмен | included | `config/company.yaml` (`denial`) |
| Смешанные заголовки: две части с разным знаком | included | `scoring.py` (`CONTRAST`) |
| Плановое событие слабее внезапного; перенос и отсрочка плохого не считаются плохим | included | `config/company.yaml` (`magnitude.routine`, `denial`) |
| Снятое ограничение оценивается вдвое слабее введённого | included | `config/index.yaml` (`lifted_scale`) |
| Собственная модель как второе мнение | included | `model.py` |
| Внешние показатели: золото, доллар, погода, землетрясения | included | `sources/indicators.py`, `indicator_scores.py` |
| Единый индекс −5…+5 с затуханием и неравными весами | included | `index.py`, `config/index.yaml` |
| Два горизонта индекса: оперативный и стратегический | included | `views.py` |
| Индекс по звеньям производственной цепочки (8) | included | `views.py` |
| Индекс по подразделениям (18) | included | `views.py` |
| Лента событий, сортировка по силе влияния, фильтры | included | `/api/feed` |
| Выделение серьёзных событий в ленте (от ±3, критические от ±4; в спокойный период — три главных) | included | `config/index.yaml` (`serious`, `critical`, `feed_top`), `views.py` (`feed`) |
| Конец плохого события и снижение затрат дают плюс («забастовка завершилась», «роялти снижено») | included | `config/company.yaml` (`removal`, `decrease`, `increase`), `burden` в `config/drivers.yaml` |
| Прямая новость о компании со словом потери получает минус без слова направления | included | `scoring._fire`, `magnitude.harm` |
| Суть в тексте: предложение с названием компании оценивается как заголовок, не сильнее ±3 | included | `scoring._from_text`, `from_text` в `config/index.yaml` |
| Предел балла рыночных показателей ±3 | included | `max_score` в `config/index.yaml` |
| Статус не «нейтральный», пока в силе событие на −4 и сильнее; суммы минусов и плюсов рядом с индексом | included | `index.status_of`, `views.overview` |
| Независимый аудит: отчёт, 70 слепых новостей, первый прогон | included | `data/reports/audit_independent*.{md,jsonl,json}` |
| Короткое объяснение оценки одной фразой (в ленте, карточке, проверке и таблице); разбор по шагам — по запросу | included | `scoring.py` (`_summary`), поле `summary` |
| «Главное за минуту» под индексом: обстановка, главная причина, новое за сутки, кому смотреть первым | included | `views.py` (`_brief`), `/api/overview` |
| Одна строка ленты на ситуацию, оценки «по модели» свёрнуты в «Фон» | included | `views.py` (`feed`), `web/app.js` |
| Прямое событие о компании уходит в свой канал: лицензия, названное в заголовке подразделение | included | `config/drivers.yaml` (`topic_site`, `dep_cues`) |
| Слепой набор «жюри»: 64 новости с текстом, источником и датой | included | `data/gold/stress_jury.jsonl`, `data/reports/stress_jury_first_run.json` |
| Проверка своей новости и «что будет с индексом» | included | `/api/check` |
| Проверка списка или файла новостей с индексом по набору и таблицей CSV | included | `/api/batch`, `golden-radar score-file` |
| Обещание снять ограничение («когда отменят лимиты») не считается снятием | included | `config/company.yaml` (`pending`) |
| Перефразы от агентов в обучении модели, контрольная выборка только из настоящих новостей | included | `data/labels/synthetic_*.txt`, `model.py` |
| Картина дня текстом для корпоративного дайджеста | included | `/api/digest`, `golden-radar digest` |
| Отчёт о качестве на эталоне, стресс-наборах и наборе со статьями | included | `evaluation.py`, `/api/quality`, `data/gold/articles/` |
| Проверка сильных оценок агентом-скептиком | included | `data/reports/skeptic.txt`, таблица `audits` |
| Работа без интернета на сохранённых данных | included | `jobs.py` (`_with_snapshot`) |
| Запуск одной командой в Docker | included | `Dockerfile`, `docker-compose.yml` |
| Полный текст статьи: скачивание, хранение, показ в карточке события | included | `sources/articles.py`, `golden-radar fetch-articles`, `data/archive/bodies.jsonl.gz` |
| Тип материала (событие, решение, отчёт, прогноз, намерение, заявление, разъяснение, совет, обзор); совет и обзор не оцениваются | included | `reading.py`, `config/company.yaml` (`material`), `model.py` (`kind`) |
| Срок события из текста усиливает или ослабляет оценку | included | `reading.py`, `config/company.yaml` (`facts`) |
| Попытка снять риск не считается риском | included | `config/company.yaml` (`mitigation`) |
| Балл по каждому подразделению: что меняется и что проверить | included | `config/effects.yaml`, `scoring.py` (`_effects`) |
| Запасы подразделений (реагенты, топливо, запчасти) как допущения | included | `config/effects.yaml` (`assumptions`) |
| Подтверждение: ведомство в тексте или два издания; иначе вес вдвое ниже | included | `scoring.py` (`is_confirmed`), `config/index.yaml` (`confidence`) |
| Ситуации: новости об одном и том же входят в индекс один раз | included | `situations.py`, `index.py` |
| Поиск темы компании в тексте статьи (сейчас тема только из заголовка) | absent | по обучающей разметке снижал точность |
| Ленты ведомств как отдельные источники | absent | |
| Кнопка «оценка неверна» с дообучением | absent | |
| Кыргызские слова в словарях (названия рудника и около тридцати частых слов) | included | `config/drivers.yaml`, `config/company.yaml` |
| Связный текст на кыргызском языке | absent | |
| Внешняя ИИ-модель внутри работающей системы | absent | по условию ядро своё |
| Режим показа: проверка новости без добавления в ленту (`GOLDEN_RADAR_MANUAL=0`) | included | для публичного адреса |
| Вход по паролю и роли пользователей | absent | |
| Рассылка дайджеста по почте или в мессенджер | absent | |
| Тёмная тема | absent | у бренда одна светлая |
