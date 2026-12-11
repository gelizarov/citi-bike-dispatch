"""Materialize the pinned ctbk.dev GBFS validation period as SQLite."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from .analytics import ROOT, utc_iso, write_text
from .ingest import SCHEMA
from .study import AREAS


BASE_URL = "https://data.ctbk.dev/gbfs"
ARCHIVE_START = date(2026, 10, 12)
ARCHIVE_END = date(2026, 10, 26)
POLL_BUCKET_SECONDS = 300
BUFFER_METERS = 600
SNAPSHOT_COLUMNS = ("ts", "polled_at", "station_id", "num_bikes_available", "is_renting", "is_installed", "last_reported")


def archive_files(cache: Path, first_day: date, last_day: date) -> list[tuple[str, Path]]:
    paths = []
    for offset in range((last_day - first_day).days + 1):
        day = (first_day + timedelta(days=offset)).isoformat()
        paths.extend([
            (f"{BASE_URL}/status/{day}.parquet", cache / f"{day}.parquet"),
            (f"{BASE_URL}/info/{day}.json", cache / f"{day}-info.json"),
        ])
    return paths


def valid_file(path: Path, source: str) -> bool:
    if not path.is_file() or path.stat().st_size < 8:
        return False
    if source.endswith(".parquet"):
        with path.open("rb") as handle:
            start = handle.read(4)
            handle.seek(-4, 2)
            return start == handle.read(4) == b"PAR1"
    try:
        metadata_rows(path)
    except (ValueError, KeyError, TypeError):
        return False
    return True


def cached_file(source: str, path: Path, *, offline: bool) -> dict:
    if not valid_file(path, source):
        if offline:
            raise ValueError(f"В кэше нет пригодного файла {path}")
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".partial", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            download = subprocess.run(
                ["curl", "-q", "--fail", "--location", "--silent", "--show-error", "--retry", "2",
                 "--connect-timeout", "15", "--max-time", "180", "--output", str(temporary), source],
                capture_output=True, text=True, check=False,
            )
            if download.returncode:
                raise OSError(f"curl не смог загрузить {source}: {download.stderr.strip()}")
            if not valid_file(temporary, source):
                raise ValueError(f"Архив вернул файл неизвестного формата {source}")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 512), b""):
            digest.update(chunk)
    return {"file": path.name, "url": source, "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def metadata_rows(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    container = payload.get("data", payload) if isinstance(payload, dict) else payload
    rows = container.get("stations") if isinstance(container, dict) else container
    if not isinstance(rows, list) or not rows or "station_id" not in rows[0]:
        raise ValueError(f"В {path} нет списка станций GBFS")
    return rows


def belongs_to_buffer(lat: float, lon: float) -> bool:
    for _, _, (south, west, north, east) in AREAS:
        lat_pad = BUFFER_METERS / 111_000
        lon_pad = lat_pad / math.cos(math.radians(north + lat_pad))
        if south - lat_pad <= lat <= north + lat_pad and west - lon_pad <= lon <= east + lon_pad:
            return True
    return False


def read_stations(paths: list[Path]) -> dict[str, tuple]:
    first_metadata = {}
    for path in paths:
        for row in metadata_rows(path):
            station_id = str(row["station_id"])
            if station_id not in first_metadata:
                first_metadata[station_id] = (
                    station_id, row["name"], float(row["lat"]), float(row["lon"]), row.get("capacity"),
                )
    stations = {
        station_id: row
        for station_id, row in first_metadata.items()
        if belongs_to_buffer(row[2], row[3])
    }
    if not stations:
        raise ValueError("Географический отбор исключил все станции")
    return stations


def epoch_at_midnight(day: date) -> int:
    return int(datetime.combine(day, time.min, tzinfo=timezone.utc).timestamp())


def select_observations(duck, parquet: list[str], start: int, stop: int, stations: dict[str, tuple]):
    schema = duck.execute("DESCRIBE SELECT * FROM read_parquet(?, union_by_name=true)", [parquet])
    missing = set(SNAPSHOT_COLUMNS) - {column[0] for column in schema.fetchall()}
    if missing:
        raise ValueError(f"В parquet архива отсутствуют поля {', '.join(sorted(missing))}")
    duck.execute("CREATE TEMP TABLE relevant (station_id VARCHAR PRIMARY KEY)")
    duck.executemany("INSERT INTO relevant VALUES (?)", [(station_id,) for station_id in stations])
    duck.execute(
        """
        CREATE TEMP TABLE collected_polls AS
        SELECT DISTINCT polled_at, ts
        FROM read_parquet(?, union_by_name=true)
        WHERE polled_at >= ? AND polled_at < ?
        """,
        [parquet, start, stop],
    )
    poll_count = duck.execute("SELECT COUNT(*) FROM collected_polls").fetchone()[0]
    duck.execute(
        """
        CREATE TEMP TABLE selected_polls AS
        SELECT polled_at, ts
        FROM collected_polls
        QUALIFY ROW_NUMBER() OVER (PARTITION BY polled_at // ? ORDER BY polled_at, ts DESC) = 1
        """,
        [POLL_BUCKET_SECONDS],
    )
    sample_count = duck.execute("SELECT COUNT(*) FROM selected_polls").fetchone()[0]
    cursor = duck.execute(
        """
        SELECT DISTINCT p.polled_at, s.station_id, CAST(s.num_bikes_available AS INTEGER),
            CAST(s.is_renting AS INTEGER), CAST(s.is_installed AS INTEGER), s.last_reported
        FROM read_parquet(?, union_by_name=true) AS s
        JOIN selected_polls AS p USING (polled_at, ts)
        JOIN relevant AS r USING (station_id)
        WHERE s.num_bikes_available >= 0 AND s.is_renting IN (0, 1) AND s.is_installed IN (0, 1)
        ORDER BY p.polled_at, s.station_id
        """,
        [parquet],
    )
    return cursor, poll_count, sample_count


def materialize(args: argparse.Namespace) -> dict:
    try:
        import duckdb
    except ImportError as error:
        raise ValueError("Для parquet установи DuckDB: python3 -m pip install duckdb") from error

    args.cache.mkdir(parents=True, exist_ok=True)
    files = archive_files(args.cache, args.start, args.end)
    with ThreadPoolExecutor(max_workers=4) as executor:
        manifest_files = list(executor.map(lambda pair: cached_file(*pair, offline=args.offline), files))
    if args.verify_manifest is not None:
        expected = json.loads(args.verify_manifest.read_text(encoding="utf-8"))["files"]
        if manifest_files != expected:
            raise ValueError(f"Файлы отличаются от сохранённой версии в {args.verify_manifest}")
    parquet = [str(path) for source, path in files if source.endswith(".parquet")]
    stations = read_stations([path for source, path in files if source.endswith(".json")])
    first = epoch_at_midnight(args.start)
    stop = epoch_at_midnight(args.end + timedelta(days=1))

    args.db.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=args.db.parent, suffix=".sqlite", delete=False) as handle:
        staged = Path(handle.name)
    try:
        with closing(duckdb.connect(":memory:")) as duck, closing(sqlite3.connect(staged)) as db:
            duck.execute("SET threads=4")
            duck.execute("SET memory_limit='512MB'")
            cursor, polls, selected = select_observations(duck, parquet, first, stop, stations)
            db.executescript(SCHEMA)
            with db:
                db.executemany("INSERT INTO stations VALUES (?, ?, ?, ?, ?)", stations.values())
                while batch := cursor.fetchmany(8192):
                    db.executemany("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)", batch)
                count, times, oldest, newest = db.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT observed_at), MIN(observed_at), MAX(observed_at) FROM snapshots"
                ).fetchone()
                if not count:
                    raise ValueError("В выбранные даты нет статусов станций")
        staged.replace(args.db)
    finally:
        staged.unlink(missing_ok=True)

    return {
        "source": BASE_URL,
        "archive_start_utc_date": args.start.isoformat(),
        "archive_end_utc_date_inclusive": args.end.isoformat(),
        "sampling_seconds": POLL_BUCKET_SECONDS,
        "raw_polls": polls,
        "selected_polls": selected,
        "retained_polls": times,
        "observations": count,
        "mapped_stations": len(stations),
        "earliest_observation_utc": utc_iso(oldest),
        "latest_observation_utc": utc_iso(newest),
        "duckdb_version": duckdb.__version__,
        "files": manifest_files,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "build" / "ctbk")
    parser.add_argument("--db", type=Path, default=ROOT / "build" / "ctbk.sqlite")
    parser.add_argument("--manifest", type=Path, default=ROOT / "build" / "ctbk-manifest.json")
    parser.add_argument("--verify-manifest", type=Path, help="Require the same raw archives as an earlier run.")
    parser.add_argument("--start", type=date.fromisoformat, default=ARCHIVE_START)
    parser.add_argument("--end", type=date.fromisoformat, default=ARCHIVE_END)
    parser.add_argument("--offline", action="store_true", help="Use and verify cached archive files only.")
    args = parser.parse_args()
    if args.end < args.start:
        parser.error("--end должен быть не раньше --start")
    try:
        metadata = materialize(args)
        write_text(args.manifest, json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
    except (OSError, sqlite3.Error, ValueError, KeyError) as error:
        parser.exit(1, f"Не удалось загрузить внешний архив: {error}\n")
    print(json.dumps({key: value for key, value in metadata.items() if key != "files"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
