# Как пересчитать проект

Команды выполняются из корня репозитория. Для оценки станции достаточно открыть в браузере скачанный [автономный дашборд](../dist/citi-bike.html). Для просмотра архивной карты используйте [основную страницу](../dashboard/index.html) из распакованного проекта.

## Как проверить интерфейс

### Приоритет станций

Выберите район, день недели и время по Нью-Йорку. Сравните две станции с одним велосипедом на каждой или откройте «Список из CSV». Нажмите «Скачать пример» и загрузите шаблон для выбранного района через «Открыть CSV». Первой в списке будет станция с самым высоким баллом. Станции с другим остатком или без однозначного совпадения получат пояснение вместо балла.

Для одного замера нужны два столбца `Станция;Сейчас` или `station,now`. В первом укажите название или ID, во втором — число велосипедов. Лимит файла в UTF-8 — 5 000 строк и 2 МБ.

### Оценка по району

Время задаётся по Нью-Йорку. Выберите Нижний Манхэттен, время последнего замера 13:15, интервал 5 минут и цель до двух заявок без дефицита в среднем за смену. В 13:10 было два велосипеда, в 13:15 остался один. Ожидается «Пока подождать» при риске 8,48% на период до 13:45. При остатках 1 и 1 ожидается «Включить в очередь» при риске 11,69%. Смена определяется по последнему замеру, даже если предыдущий пришёлся на другую смену. «Сейчас» подставляет время Нью-Йорка на момент нажатия.

Для CSV и TSV нужны три столбца `Станция;Было;Сейчас` или `station,before,now`. Поддерживаются разделители запятая, точка с запятой и табуляция. Кодировка UTF-8. До 5 000 уникальных станций и 2 МБ на файл. Время и интервал в 1–25 минут задаются один раз для всего списка. В результате выгрузки оба времени записываются отдельно.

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

Внешние архивы занимают около 726 МиБ суммарно по двум манифестам. Дополнительное место нужно для SQLite и промежуточных результатов. `tuning_report` пишет расчёты в `reports/tuning.md` и обновляет `dashboard/november.js`. В нём сохраняются размеры и число положительных исходов октябрьских групп, средняя частота по району, вес сглаживания, пороги и ноябрьские результаты. После обновления кода заново выполни `tune_dispatch`, если в старом JSON нет полей `risk` или `active_shifts`. Проверь числовые примеры в HTML и README после пересчёта. Для воспроизведения примера из `dashboard/example.csv` нужны снимки Нижнего Манхэттена за 10 ноября 2026 в 13:10:20 и 13:15:13 по Нью-Йорку.

### Две станции из примера

Названия в архиве могут повторяться. Например, у Clinton St & Grand St в ноябрьской базе есть два разных идентификатора. Для проверки примера из дашборда выполните запрос в `build/ctbk-november.sqlite`. На 10 ноября 2026 года Нью-Йорк отстаёт от UTC на пять часов.

```sql
SELECT datetime(s.observed_at, 'unixepoch', '-5 hours') AS local_time,
       t.name, s.bikes,
       datetime(s.reported_at, 'unixepoch', '-5 hours') AS status_time
FROM snapshots AS s
JOIN stations AS t USING (station_id)
WHERE s.station_id IN ('a0eec052-257a-4c79-8171-6e2ad9864ad0', '2098714441479661752')
  AND s.observed_at >= strftime('%s', '2026-11-10 18:10:00')
  AND s.observed_at <  strftime('%s', '2026-11-10 18:46:00')
ORDER BY s.observed_at, t.name;
```

Два первых замера по каждой станции задают входные данные. На Ave D & E 10 St в 13:30:13 оставался один велосипед со временем обновления 13:29:25, то есть через 14 минут 12 секунд после решения. В 13:35:14 станцию увидели пустой. У Clinton St & Grand St на всех восьми замерах был один велосипед. Интерфейс показывает время с точностью до минуты, симулятор работает с секундами.

## Сравнение при одинаковой нагрузке

Для быстрой проверки достаточно Python 3.11+ и [CSV по сменам](../reports/shift_comparison.csv) из репозитория. Запуск из корня проекта не требует скачивания базы.

```bash
python3 -m citibike.comparison --from-csv
```

Команда проверяет состав смен и число заявок внутри каждой пары. Затем она выводит результаты за два периода и 95% интервалы разности, рассчитанные парным бутстрэпом по дням. В первом периоде ожидаются 33 и 35 ранних предупреждений на 280 заявок у каждого правила, во втором — 25 и 26 на 276. [Как читать результат](../reports/comparison.md)

Для полного пересчёта сначала выполните октябрьский и ноябрьский этапы, включая `tune_dispatch` и `tuning_report`. Загрузите ещё 15 суток UTC по [контрольным суммам](../data/manifests/followup-2026.json). Декабрьский день в конце нужен, чтобы включить вечер 6 декабря по Нью-Йорку. Загрузки за 23 ноября UTC частично совпадают, но полные местные даты в двух проверках не пересекаются.

```bash
.venv/bin/python -m citibike.external_archive --start 2026-11-23 --end 2026-12-07 \
  --db build/ctbk-followup.sqlite --manifest build/ctbk-followup-manifest.json \
  --verify-manifest data/manifests/followup-2026.json
.venv/bin/python -m citibike.comparison
```

Программа применяет октябрьские пороги из `build/tuning-metrics.json` к двум базам и обновляет `reports/shift_comparison.csv`. Итоги первого периода сверяются с исходным ноябрьским прогоном. Перед публикацией проверьте числа в README, отчётах и блоке дашборда «Какое правило лучше при одинаковой нагрузке?».

## Как воспроизвести приоритет станций

### Быстрая проверка без сети

Чтобы пересчитать итоги по [CSV смен](../reports/station_shifts.csv), достаточно Python 3.11+.

```bash
python3 -m citibike.history_experiment --from-csv
```

За 7–16 декабря 2026 года обе очереди выдали по 588 заявок. Их число совпало во всех 60 парах смен. Сортировка по ID (`stock`) дала 37 ранних предупреждений, по истории станции и времени (`calendar`) — 60. Заявок без наблюдаемого дефицита стало 397 вместо 419.

В симуляции выигрыш составил 23 предупреждения (95%-й интервал от +5 до +38). При обратном порядке ID выигрыш снизился до 10 (от −6 до +25). [Условия проверки](../reports/station_protocol.md)

### Полный пересчёт по архиву

Нужны Python 3.11+, `curl` и DuckDB 2.0.1. Мартовский этап можно пропустить. Если уже есть базы за [октябрь](#независимая-проверка-на-октябре), [ноябрь](#пороги-риска-и-проверка-на-ноябре) и [23 ноября – 6 декабря](#сравнение-при-одинаковой-нагрузке), начните с `--fit`. Каждый импорт сверяет SHA-256 исходных файлов с [манифестами](../data/manifests/). При полном кеше `build/ctbk/` добавьте к импорту `--offline`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m citibike.external_archive --verify-manifest data/manifests/october-2026.json
.venv/bin/python -m citibike.external_archive --start 2026-11-09 --end 2026-11-23 \
  --db build/ctbk-november.sqlite --manifest build/ctbk-november-manifest.json \
  --verify-manifest data/manifests/november-2026.json
.venv/bin/python -m citibike.external_archive --start 2026-11-23 --end 2026-12-07 \
  --db build/ctbk-followup.sqlite --manifest build/ctbk-followup-manifest.json \
  --verify-manifest data/manifests/followup-2026.json
.venv/bin/python -m citibike.history_experiment --fit
```

`--fit` считает частоты за 12–25 октября и 9–22 ноября, выбирает правило на 23 ноября – 6 декабря и пересчитывает частоты за все 42 дня. До проверки на следующих 10 днях сверьте выбранное правило `calendar` и SHA-256 файла `build/station-history.json` со значением `freezeSHA256` в [опубликованных итогах](../reports/station_results.json).

```bash
.venv/bin/python -m citibike.external_archive --start 2026-12-07 --end 2026-12-17 \
  --db build/ctbk-december.sqlite --manifest build/ctbk-december-manifest.json \
  --verify-manifest data/manifests/december-2026.json
.venv/bin/python -m citibike.history_experiment --test
```

Архив за 17 декабря UTC нужен для вечера 16 декабря в Нью-Йорке. `--test` обновляет `reports/station_shifts.csv`, `reports/station_results.json` и `dashboard/history-data.js`. Затем пересоберите автономную страницу и [запустите тесты](#тесты).

## Как обновить автономный дашборд

После изменения интерфейса или пересчёта модели выполните следующую команду. Если менялся только интерфейс, повторно загружать данные не нужно.

```bash
python3 -m citibike.standalone
```

Сборка объединяет разметку, стили, JavaScript, модель и шаблон CSV в `dist/citi-bike.html`. В репозитории хранится готовый файл, чтобы пользователь мог скачать его отдельно. Мартовская карта остаётся в полной версии проекта.

## Тесты

```bash
python3 -m unittest discover -s tests
node --test tests/*.test.js
```

Python-тесты проверяют очередь, границы периодов, пропуски в истории замеров, сравнение смен и экспорт модели. JavaScript-тесты требуют Node.js 20+ и Python 3.11+. Они сверяют баллы четырёх вариантов с расчётом на Python, 48 групп районной модели, обработку нулей, импорт и выгрузку CSV.

[Методика](../reports/methodology.md) · [Итоги марта и октября](../reports/results.md) · [Итоги ноября](../reports/tuning.md)
