#!/bin/sh
# Восстановление из резервной копии (выполнять при остановленном сервисе app):
#   docker compose stop app
#   docker compose run --rm -e PGPASSWORD=$DB_PASSWORD -v ./backups:/backups -v ./deploy/restore.sh:/restore.sh app \
#       sh /restore.sh /backups/iacs_db_ДАТА.dump /backups/iacs_files_ДАТА.tar.gz
#   docker compose start app
set -eu
[ $# -eq 2 ] || { echo "usage: restore.sh <iacs_db_*.dump> <iacs_files_*.tar.gz>"; exit 1; }
pg_restore -h "${DB_HOST:-db}" -U iacs -d iacs --clean --if-exists "$1"
tar -xzf "$2" -C "${DATA_DIR:-/data}"
echo "restored"
