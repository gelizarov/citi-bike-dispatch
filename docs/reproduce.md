# Как воспроизвести результаты

Команды выполняются из корня репозитория. Чтобы воспользоваться готовым дашбордом, откройте [автономный HTML](../dist/citi-bike.html). Для просмотра архивной карты скачайте [проект в ZIP](https://github.com/gelizarov/citi-bike-dispatch/archive/refs/heads/main.zip), распакуйте и откройте `dashboard/index.html`.

## Быстрая проверка без сети

Для проверки опубликованных итогов достаточно Python 3.11+ и файлов из репозитория.

```bash
python3 -m citibike.history_experiment --from-csv
```

Команда пересчитывает итоги по [сменам](../reports/station_shifts.csv), проверяет квоты и исходы, восстанавливает контрольную сумму модели и сравнивает её с [зафиксированным результатом](../reports/station_results.json). Ожидается 37 и 60 ранних предупреждений на 588 заявок у каждого правила. При обратном порядке ID — 50 и 60. [Протокол выбора правила](../reports/station_protocol.md)

В выводе по Нижнему Манхэттену ожидается разница +3 с интервалом от −8 до +13. По Куинсу разница +20 с интервалом от +7 до +32. При обратном порядке ID разницы равны 0 и +10. Команда проверяет и [график по датам](../reports/daily_warnings.svg). Сопоставление отдельных заявок и эпизодов требует данных о станциях и выполняется в полном расчёте.

## Дашборд и CSV

Время задаётся по Нью-Йорку. Кнопка «Сейчас» подставляет время, данные об остатках берутся из полей формы или файла. Поддерживаются файлы UTF-8 до 2 МБ и 5 000 строк с разделителем запятой, точкой с запятой или табуляцией.

| Раздел | Входные данные | Проверка на примере |
|---|---|---|
| Приоритет станций | [Один замер](../dashboard/priority-example.csv), `Станция;Сейчас` или `station,now`. Название или ID | Куинс, среда, 09:40. У 34 Ave & 83 St должно быть 16,90 балла, у 35 St & 30 Ave — 12,43 |
| Оценка по району | [Два замера](../dashboard/example.csv), `Станция;Было;Сейчас` или `station,before,now` | Нижний Манхэттен, 13:15, интервал 5 минут, цель до двух заявок. При снижении с двух велосипедов до одного риск 8,48%, при неизменном остатке в один велосипед — 11,69% |

Для приоритета станций выберите район, день недели и время. В расчёт берутся строки с одним велосипедом. При совпадении названий укажите ID из справочника «Названия и ID». Импортированные данные остаются в браузере.

## Пересчёт по исходным замерам

Нужны Python 3.11+, `curl` и DuckDB из `requirements.txt`. Команды приведены для macOS и Linux. В Windows используйте `.venv/Scripts/python.exe`, для часового пояса Нью-Йорка может понадобиться `tzdata`.

Даты загрузки указаны в UTC включительно. Для полного дня в Нью-Йорке захватываем ещё утро следующих суток UTC. Каждый импорт сверяет SHA-256 исходных файлов с [манифестами](../data/manifests/). При полном кеше `build/ctbk/` добавьте к импорту `--offline`.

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

`--test` обновляет `reports/station_shifts.csv`, `reports/station_results.json`, `reports/daily_warnings.svg` и `dashboard/history-data.js`. Затем пересоберите автономную страницу и [запустите тесты](#тесты).

Для разбора отдельных замеров в Нижнем Манхэттене можно выгрузить SQL-витрину за последние полные сутки. В CSV также попадает предыдущий замер для расчёта изменения запаса.

```bash
python3 -m citibike.analytics --db build/ctbk-december.sqlite --holdout-days 1 --mart-csv build/stations.csv
```

## Тесты

При изменении скриптов, данных или стилей пересоберите автономный HTML перед тестами. Для JavaScript нужен Node.js 20+. Проверка совпадения расчётов использует и Python.

```bash
python3 -m citibike.standalone
python3 -m unittest discover -s tests
node --test tests/*.test.js
```

## Ранние эксперименты

Эти команды нужны для воспроизведения [первой модели](../reports/archive/comparison.md) и карты. Основной декабрьский расчёт от них не зависит.

### Сравнение при одинаковой нагрузке

Первая команда читает [готовые смены](../reports/archive/shift_comparison.csv). Ожидается 58 и 61 раннее предупреждение на 556 дневных заявок за 9 ноября – 6 декабря.

```bash
python3 -m citibike.comparison --from-csv
```

Для полной сборки сначала импортируйте первые три периода из раздела [«Пересчёт по исходным замерам»](#пересчёт-по-исходным-замерам).

```bash
.venv/bin/python -m citibike.diagnose_calls --db build/ctbk.sqlite
.venv/bin/python -m citibike.tune_dispatch --calibration-db build/ctbk.sqlite --test-db build/ctbk-november.sqlite
.venv/bin/python -m citibike.tuning_report
.venv/bin/python -m citibike.comparison
```

Результаты сохраняются в `dashboard/november.js`, `reports/archive/tuning.md` и `reports/archive/shift_comparison.csv`.

### Архивная карта

Для сравнения трёх ранних правил нужны [архив NYC Comptroller за март 2024 года](https://github.com/NYCComptroller/citi-bike-gbfs/tree/sample-data) и октябрьская база `build/ctbk.sqlite` из раздела выше. При первом запуске команда `ingest` загружает ZIP. Если файл уже скачан, добавьте `--archive /path/to/source-public.zip`.

```bash
python3 -m citibike.ingest archive
python3 -m citibike.dispatch --external-db build/ctbk.sqlite
python3 -m citibike.report
```

Для одной мартовской карты опустите `--external-db build/ctbk.sqlite`. Карта читает `dashboard/operations.js`. [Результаты](../reports/archive/results.md), [данные по дням](../reports/archive/daily.csv) и [сценарии](../reports/archive/scenarios.csv) формируются в `reports/archive/`.

### Как проверить две станции за 10 ноября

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
