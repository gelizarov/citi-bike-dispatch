"""Load Citi Bike station information and GBFS status into SQLite."""

import argparse
import json
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parent.parent
ARCHIVE_COMMIT = '4c36513cf3842efe9a2940a78974bf45cb13fc0b'
ARCHIVE_URL = f'https://codeload.github.com/NYCComptroller/citi-bike-gbfs/zip/{ARCHIVE_COMMIT}'
DISCOVERY_URL = 'https://gbfs.citibikenyc.com/gbfs/gbfs.json'
FILE_PATTERN = re.compile(r'/data/(\d+)_(stations|status)\.json$')
SCHEMA = '''
CREATE TABLE IF NOT EXISTS stations (
    station_id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, capacity INTEGER
);
CREATE TABLE IF NOT EXISTS snapshots (
    observed_at INTEGER NOT NULL, station_id TEXT NOT NULL, bikes INTEGER NOT NULL CHECK (bikes >= 0),
    is_renting INTEGER NOT NULL, is_installed INTEGER NOT NULL, reported_at INTEGER,
    PRIMARY KEY (observed_at, station_id)
) WITHOUT ROWID;
'''


def as_epoch(value):
    if isinstance(value, str):
        return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())
    return int(value) if value is not None else None


def store_info(db, information):
    rows = [(str(row['station_id']), row['name'], row['lat'], row['lon'], row.get('capacity'))
            for row in information['data']['stations']]
    db.executemany('INSERT OR REPLACE INTO stations VALUES (?, ?, ?, ?, ?)', rows)


def store_status(db, snapshot):
    stamp = as_epoch(snapshot['last_updated'])
    rows = [(stamp, str(row['station_id']), int(row.get('num_vehicles_available', row.get('num_bikes_available'))),
             int(row['is_renting']), int(row['is_installed']), as_epoch(row.get('last_reported')))
            for row in snapshot['data']['stations']]
    db.executemany('INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?, ?, ?, ?)', rows)


def get_json(url):
    with urlopen(url, timeout=45) as response:
        return json.load(response)


def download(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.partial', delete=False) as output:
        partial = Path(output.name)
        try:
            with urlopen(ARCHIVE_URL, timeout=150) as response:
                for chunk in iter(lambda: response.read(1024 * 512), b''):
                    output.write(chunk)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    try:
        with ZipFile(partial):
            pass
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


def archive_into(db, path):
    with ZipFile(path) as archive:
        members = [(int(match[1]), match[2], item) for item in archive.infolist()
                   if (match := FILE_PATTERN.search(item.filename))]
        members.sort(key=lambda member: (member[0], member[1]))
        statuses = [item for _, kind, item in members if kind == 'status']
        station_files = [item for _, kind, item in members if kind == 'stations']
        if not statuses or not station_files:
            raise ValueError('The ZIP does not contain GBFS station information and status snapshots.')
        with db:
            for item in station_files:
                store_info(db, json.loads(archive.read(item)))
            for item in statuses:
                store_status(db, json.loads(archive.read(item)))
    print(f'Imported {len(statuses)} GBFS snapshots from {path}.')


def collect(db, interval, samples):
    catalog = get_json(DISCOVERY_URL)['data']
    feeds = catalog['feeds'] if 'feeds' in catalog else catalog['en']['feeds']
    urls = {feed['name']: feed['url'] for feed in feeds}
    for index in range(samples):
        information = get_json(urls['station_information'])
        status = get_json(urls['station_status'])
        with db:
            store_info(db, information)
            store_status(db, status)
        print(f'Collected snapshot {index + 1} of {samples}: {status["last_updated"]}', flush=True)
        if index + 1 < samples:
            time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    archive = sub.add_parser('archive')
    archive.add_argument('--db', type=Path, default=ROOT / 'build/citibike.sqlite')
    archive.add_argument('--archive', type=Path)
    live = sub.add_parser('live')
    live.add_argument('--db', type=Path, default=ROOT / 'build/live.sqlite')
    live.add_argument('--interval', type=int, default=300)
    live.add_argument('--samples', type=int, default=1)
    args = parser.parse_args()
    if args.mode == 'live' and (args.interval < 60 or args.samples < 1):
        parser.error('Live collection needs --interval of at least 60 seconds and positive --samples.')
    args.db.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(args.db)) as db:
            db.executescript(SCHEMA)
            if args.mode == 'archive':
                path = args.archive or ROOT / 'build/source-public.zip'
                if args.archive is None and not path.exists():
                    download(path)
                archive_into(db, path)
            else:
                collect(db, args.interval, args.samples)
    except (BadZipFile, OSError, sqlite3.Error, ValueError, KeyError) as error:
        parser.exit(1, f'Import failed: {error}\n')


if __name__ == '__main__':
    main()
