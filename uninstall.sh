#!/usr/bin/env bash
# Removes Battery Workout. First the cycles stop and the battery goes back to its normal mode; if that does not work out,
# nothing is removed. The log and the settings stay unless --purge is given.
set -euo pipefail

SHARE=/usr/local/share
APP=org.cactus.BatteryWorkout
TOOL=/usr/local/bin/battery-workout

die() {
    echo "$*" >&2
    exit 1
}

main() { # read as a whole before it starts: it removes its own installed copy
    local purge=
    case ${1-} in
    '') ;;
    --purge) purge=1 ;;
    *)
        echo "uninstall.sh           удаление программы, журнал и настройки сохраняются"
        echo "uninstall.sh --purge   удаление вместе с журналом и настройками"
        [[ $1 == -h || $1 == --help ]]
        exit
        ;;
    esac
    ((EUID)) || die "Запустите скрипт от имени обычного пользователя, без sudo. Пароль будет запрошен при необходимости."

    # ── the battery first ──
    if [[ -x $TOOL ]]; then
        sudo modprobe -a acpi_call 2>/dev/null || true
        sudo $TOOL stop >/dev/null || die "Не удалось остановить циклы, ничего не удалено."
        sudo $TOOL auto >/dev/null ||
            die "Не удалось восстановить обычный режим батареи, ничего не удалено. Требуется модуль ядра acpi_call."
    fi
    busctl --user call $APP /app $APP quit &>/dev/null || true # the icon and its window

    # ── the program ──
    sudo systemctl disable -q battery-workout battery-normal-mode 2>/dev/null || true
    sudo rm -f $TOOL $TOOL-app \
        /etc/systemd/system/battery-workout.service /etc/systemd/system/battery-normal-mode.service \
        /etc/modules-load.d/battery-workout.conf /etc/sudoers.d/zz-battery-workout \
        /etc/UPower/UPower.conf.d/50-battery-workout.conf \
        $SHARE/applications/battery-workout.desktop \
        $SHARE/icons/hicolor/scalable/apps/batteryworkout.svg $SHARE/icons/hicolor/256x256/apps/batteryworkout.png \
        $SHARE/konsole/BatteryWorkout.{profile,colorscheme} $SHARE/color-schemes/BatteryWorkout.colors \
        $SHARE/locale/en@batteryworkout/LC_MESSAGES/konsole.mo # the last two lines: version 1
    sudo rm -rf /usr/local/lib/battery-workout /run/battery-workout
    sudo systemctl daemon-reload
    sudo systemctl reset-failed battery-workout battery-normal-mode 2>/dev/null || true
    sudo systemctl try-restart upower || true
    rm -rf ~/.cache/battery-workout # version 1 too
    rm -f ~/.config/autostart/battery-workout.desktop "${XDG_RUNTIME_DIR:-/tmp}/battery-workout-visible"
    cd $SHARE # folders the installer may have made, if nobody else uses them
    sudo rmdir -p --ignore-fail-on-non-empty applications icons/hicolor/scalable/apps icons/hicolor/256x256/apps \
        konsole color-schemes locale/en@batteryworkout/LC_MESSAGES 2>/dev/null || true
    kbuildsycoca6 &>/dev/null || true

    # ── what it has written ──
    if [[ $purge ]]; then
        sudo rm -rf /var/log/battery-workout /var/lib/battery-workout /etc/battery-workout.json
        rm -f ~/.config/battery-workout.json ~/.local/state/battery-workout.json
        echo "Battery Workout удалён вместе с журналом и настройками. Восстановлен обычный режим батареи."
    else
        sudo rmdir /var/lib/battery-workout 2>/dev/null || true
        echo "Battery Workout удалён. Восстановлен обычный режим батареи."
        echo "Сохранены журнал (/var/log/battery-workout) и настройки (/etc/battery-workout.json, ~/.config/battery-workout.json)."
    fi
    echo "Пакеты сохранены, они могут использоваться другими программами: python-pyqt6 qt6-svg ttf-hack acpi_call."
}

main "$@"
