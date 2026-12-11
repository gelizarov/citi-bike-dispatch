# Как пересчитать проект

Команды выполняются из корня репозитория. Для просмотра уже рассчитанных результатов достаточно открыть [дашборд](../dashboard/index.html) в браузере.

## Мартовская проверка

Нужны Python 3.10+ и доступ к архиву NYC Comptroller при первой загрузке. ZIP занимает около 172 МиБ. На Windows для часовых поясов может понадобиться пакет `tzdata`. Импорт сохраняет архив и базу SQLite в `build/`.

```bash
python3 -m citibike.ingest archive
python3 -m citibike.dispatch
python3 -m citibike.report
```

Если архив уже скачан, укажи его явно.

```bash
python3 -m citibike.ingest archive --archive /path/to/source-public.zip
```

`dispatch` пишет `build/dispatch-metrics.json` и обновляет `dashboard/operations.js`. `report` собирает `reports/results.md`, `reports/scenarios.csv` и `reports/daily.csv`. После расчёта обнови страницу дашборда в браузере.

## Независимая проверка на октябре

Сначала рассчитай март. Для внешнего архива нужны Python 3.11+, `curl` и DuckDB версии из манифеста. В примерах используется интерпретатор виртуального окружения на macOS и Linux. В Windows он находится по пути `.venv/Scripts/python.exe`. [Версия DuckDB на PyPI](https://pypi.org/project/duckdb/2.0.1/)

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m citibike.external_archive --verify-manifest data/manifests/october-2026.json
.venv/bin/python -m citibike.dispatch --external-db build/ctbk.sqlite
.venv/bin/python -m citibike.report
```

Экспорт обновляется мартовским воспроизведением и октябрьскими итогами в одном файле. Архив сверяется по SHA-256 из [октябрьского манифеста](../data/manifests/october-2026.json). Параметр `--offline` позволяет повторить импорт из кеша `build/ctbk/`. При неполном кеше импорт завершится с ошибкой.

## Пороги риска и проверка на ноябре

Выполни октябрьский импорт из предыдущего раздела. Загрузчик принимает даты UTC, включая конечную. Поэтому для проверки по 22 ноября по времени Нью-Йорка архив скачивается по 23 ноября UTC. Октябрьский импорт по той же причине включает 26 октября UTC.

```bash
.venv/bin/python -m citibike.external_archive --start 2026-11-09 --end 2026-11-23 \
  --db build/ctbk-november.sqlite --manifest build/ctbk-november-manifest.json \
  --verify-manifest data/manifests/november-2026.json
.venv/bin/python -m citibike.diagnose_calls --db build/ctbk.sqlite
.venv/bin/python -m citibike.tune_dispatch \
  --calibration-db build/ctbk.sqlite --test-db build/ctbk-november.sqlite
.venv/bin/python -m citibike.tuning_report
```

Внешние архивы занимают около 726 МиБ суммарно по двум манифестам. Дополнительное место нужно для SQLite и промежуточных результатов. Разбивка по районам и настройкам собирается в `reports/tuning.md`. В дашборде опубликована сводка для конкретного периода 9–22 ноября 2026 года. При пересчёте на другом периоде сводку и README нужно сверить с новым отчётом.

## Тесты

```bash
python3 -m unittest discover -s tests
```

Тесты проверяют лимиты и повторные заявки, границы периодов и правила расчёта предупреждений.

[Методика](../reports/methodology.md) · [Итоги марта и октября](../reports/results.md) · [Итоги ноября](../reports/tuning.md)
