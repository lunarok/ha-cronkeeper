#!/usr/bin/env bash
# Template of a Cronkeeper header: every field. Only id, title and cron (or schedule)
# are required. cron is the full crontab line, user included (format of
# /etc/crontab); repeat it for several schedules. Lines inside the block must all
# be 'field: value'.
# --- cronkeeper ---
# id: nightly-backup
# title: Nightly backup
# title.fr: Sauvegarde nocturne
# description: Database dump, then a mirror of /srv.
# description.fr: Dump de la base, puis miroir de /srv.
# cron: 0 3 * * * root /opt/scripts/nightly-backup.sh >> /var/log/cron-jobs.log 2>&1
# host: backup-host
# timezone: Europe/Paris
# grace: 30m
# max_duration: 2h
# expected: Exit code 0 and status "ok"; "partial" if one copy failed.
# expected.fr: Code de sortie 0 et statut « ok » ; « partial » si une copie a échoué.
# result: json
# result.fields: status(enum: ok|partial|failure), duration_s(number, s), failed(list)
# severity: critical
# tags: backup, nightly
# owner: admin
# docs: https://example.com/runbooks/nightly-backup
# --- end ---
set -euo pipefail
