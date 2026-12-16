#!/usr/bin/env python3
# Runs often, but only does something when the disk is plugged in: "no_disk" is
# a normal outcome, and a success is expected at least once a week.
# --- cronkeeper ---
# id: usb-backup
# title: Weekly USB backup
# title.fr: Sauvegarde USB hebdomadaire
# cron: */10 * * * * root /opt/scripts/usb-backup.py
# expect_success_within: 7d
# result: json
# result.fields: status(enum: ok|failure|no_disk=skipped), copied_gb(number, GB)
# severity: warning
# --- end ---
"""Copy the backups to a USB disk when it is plugged in."""
