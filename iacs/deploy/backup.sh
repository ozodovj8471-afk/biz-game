#!/bin/sh
# Резервная копия: дамп PostgreSQL + архив файлов документов (включая data/secret.key).
#   sh backup.sh once  — одна копия сейчас
#   sh backup.sh loop  — ежедневно в BACKUP_HOUR, хранение BACKUP_KEEP_DAYS дней
set -eu
DB_HOST=${DB_HOST:-db}
KEEP=${BACKUP_KEEP_DAYS:-30}
OUT=${BACKUP_DIR:-/backups}
DATA=${DATA_DIR:-/data}

one() {
  ts=$(date +%Y%m%d_%H%M%S)
  pg_dump -h "$DB_HOST" -U iacs -d iacs -Fc -f "$OUT/iacs_db_$ts.dump"
  tar -czf "$OUT/iacs_files_$ts.tar.gz" -C "$DATA" .
  find "$OUT" -name 'iacs_*' -mtime +"$KEEP" -delete
  echo "$(date) backup ok: $ts"
}

if [ "${1:-once}" = "loop" ]; then
  while true; do
    if [ "$(date +%H)" -eq "${BACKUP_HOUR:-2}" ]; then one; sleep 3600; fi
    sleep 300
  done
else
  one
fi
