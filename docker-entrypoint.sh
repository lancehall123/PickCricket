#!/bin/sh
# Volumes are mounted owned by root. Give the data folder to the app user,
# then run the app as that user rather than as root.
set -e
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data
  chown -R app:app /data
  exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"
