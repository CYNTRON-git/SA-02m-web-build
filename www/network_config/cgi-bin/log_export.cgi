#!/bin/bash
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh"
echo "Content-type: text/plain; charset=UTF-8"
echo "Content-Disposition: attachment; filename=\"sa02m_journal.txt\""
echo "Cache-Control: no-store"
echo ""

web_session_check_cookie || {
  echo "Нет доступа"
  exit 0
}

LOG_FILE="/var/log/sa02m_install.log"
showed=0
if [ -s "$LOG_FILE" ] && [ -r "$LOG_FILE" ]; then
    cat "$LOG_FILE"
    showed=1
fi

# Separate root-owned log. Older versions may have no archive events.
ARCHIVE_LOG=/var/lib/sa02m-update/config-archive.log
for file in "$ARCHIVE_LOG.1" "$ARCHIVE_LOG"; do
    if [ -s "$file" ] && [ -r "$file" ]; then
        printf '\nРезервные копии настроек\n'
        showed=1
        cat "$file"
    fi
done
if [ "$showed" = 0 ]; then
    echo "Журнал пуст или недоступен"
fi
