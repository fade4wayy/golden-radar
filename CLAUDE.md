# Golden Radar — правила и карта проекта

Индекс влияния новостей и внешних показателей на «Альянс Алтын». Кейс «Дата-аналитика», сдача 10.12.2026 до 12:30.
Условия кейса — `CASE_BRIEF.md` (рабочий бриф команды, лежит локально, в репозиторий не входит). Общие правила владельца — `~/.claude/CLAUDE.md`.

## Правила

- Ядро своё: оценка и индекс считаются кодом этого репозитория, без внешних ИИ-сервисов и без сети.
- Все веса, пороги и словари — в `config/*.yaml`. В коде чисел настроек нет.
- Правила настраивать по `data/labels/` (обучающая разметка), `data/gold/stress*.txt` и замечаниям скептика;
  пороги модели — по контрольной части обучающей разметки.
  По новостям эталона (`data/gold/items.jsonl`) и набора со статьями (`data/gold/articles/`) правила не подгонять.
- Слепые результаты стресс-наборов записаны в `data/reports/stress*_first_run.json`: их не переписывать.
  Новая проверка устойчивости — новый набор от нового агента, а не повторный прогон старого.
- Правка правил — только общая (механизм или слово), не под одну новость. После правки:
  `uv run pytest`, `uv run golden-radar rescore`, `uv run golden-radar eval-report`.
- 21 пример из условия кейса закреплён тестом `tests/test_scoring_rules.py`: менять ожидаемые числа только осознанно.
- Тексты для человека — по-русски, спокойный тон, без эмодзи и восклицательных знаков; минус — «−», дробь через запятую.
- Экран: только токены бренда из `web/styles.css`, одна светлая тема, элементы для тестов — по `data-testid`.
- В запросах к внешним сервисам — только общий User-Agent из `settings.py`, никаких сведений о проекте и владельце.
- Тестовая база — `*_test.sqlite` во временной папке, иначе тесты отказываются запускаться.
- Новая возможность или удаление — обновить строку в `CHECKLIST.md`.

## Карта

| Область | Путь | Что читать первым |
|---|---|---|
| Методика, веса, ограничения | `docs/methodology.md` | весь документ |
| Инструкция разметки | `docs/rubric.md` | шкала и примеры |
| Факторы влияния | `config/drivers.yaml` | шапка файла |
| Компания, подразделения, словари | `config/company.yaml` | |
| Настройки индекса и показателей | `config/index.yaml` | шапка файла |
| Оценка новости | `src/golden_radar/scoring.py` | `score_news` |
| Чтение материала: тип, срок, подтверждение | `src/golden_radar/reading.py`, `sources/articles.py` | `read` |
| Влияние на подразделения | `config/effects.yaml` | шапка файла, блок `assumptions` |
| Ситуации | `src/golden_radar/situations.py` | `assign` |
| Индекс | `src/golden_radar/index.py` | `compute` |
| Показатели | `src/golden_radar/indicator_scores.py`, `sources/indicators.py` | `refresh` |
| Сбор, склейка повторов, первый запуск | `src/golden_radar/jobs.py` | `ingest`, `init` |
| Модель | `src/golden_radar/model.py` | `train` |
| Данные для экрана | `src/golden_radar/views.py`, `api.py` | `overview` |
| Экран | `src/golden_radar/web/` | `app.js` |
| Качество | `src/golden_radar/evaluation.py`, `data/gold/`, `data/reports/` | `build_report` |
| Запуск | `README.md`, `Dockerfile`, `docker-compose.yml` | |
| Реестр возможностей | `CHECKLIST.md` | |
| Сдача | `submission/` | концепция, презентация |

## Команды

`uv run pytest` · `uv run golden-radar serve` · `uv run golden-radar check "заголовок"` · остальные — в `README.md`.
