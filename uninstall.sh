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
        echo "uninstall.sh           удалить программу, журнал и настройки оставить"
        echo "uninstall.sh --purge   удалить вместе с журналом и настройками"
        [[ $1 == -h || $1 == --help ]]
        exit
        ;;
    esac
    ((EUID)) || die "Запустите от своего пользователя, без sudo: пароль скрипт спросит сам."

    # ── the battery first ──
    if [[ -x $TOOL ]]; then
        sudo modprobe -a acpi_call 2>/dev/null || true
        sudo $TOOL stop >/dev/null || die "Циклы не остановились, поэтому ничего не удалено."
        sudo $TOOL auto >/dev/null ||
            die "Не удалось вернуть батарее обычный режим, поэтому ничего не удалено. Нужен модуль ядра acpi_call."
    fi
    busctl --user call $APP /app $APP quit &>/dev/null || true # the icon and its window

    # ── the program ──
    sudo systemctl disable -q battery-workout battery-normal-mode 2>/dev/null || true
    sudo rm -f $TOOL $TOOL-app \
        /etc/systemd/system/battery-workout.service /etc/systemd/system/battery-normal-mode.service \
        /etc/modules-load.d/battery-workout.conf /etc/sudoers.d/zz-battery-workout \
        /etc/UPower/UPower.conf.d/50-battery-workout.conf \
        $SHARE/applications/battery-workout.desktop $SHARE/color-schemes/BatteryWorkout.colors \
        $SHARE/konsole/BatteryWorkout.profile $SHARE/konsole/BatteryWorkout.colorscheme \
        $SHARE/icons/hicolor/scalable/apps/batteryworkout.svg $SHARE/icons/hicolor/256x256/apps/batteryworkout.png \
        $SHARE/locale/en@batteryworkout/LC_MESSAGES/konsole.mo
    sudo rm -rf /usr/local/lib/battery-workout /run/battery-workout
    sudo systemctl daemon-reload
    sudo systemctl reset-failed battery-workout battery-normal-mode 2>/dev/null || true
    sudo systemctl try-restart upower || true
    rm -rf ~/.cache/battery-workout
    rm -f ~/.config/autostart/battery-workout.desktop "${XDG_RUNTIME_DIR:-/tmp}/battery-workout-visible"
    cd $SHARE # folders the installer may have made, if nobody else uses them
    sudo rmdir -p --ignore-fail-on-non-empty applications color-schemes konsole icons/hicolor/scalable/apps \
        icons/hicolor/256x256/apps locale/en@batteryworkout/LC_MESSAGES 2>/dev/null || true
    kbuildsycoca6 &>/dev/null || true

    # ── what it has written ──
    if [[ $purge ]]; then
        sudo rm -rf /var/log/battery-workout /var/lib/battery-workout /etc/battery-workout.json
        rm -f ~/.config/battery-workout.json ~/.local/state/battery-workout.json
        echo "Battery Workout удалён вместе с журналом и настройками. Батарея заряжается как обычно."
    else
        sudo rmdir /var/lib/battery-workout 2>/dev/null || true
        echo "Battery Workout удалён. Батарея заряжается как обычно."
        echo "Журнал остался в /var/log/battery-workout, настройки в /etc/battery-workout.json и ~/.config/battery-workout.json."
    fi
    echo "Пакеты остались, ими могут пользоваться другие программы: konsole python-pyqt6 qt6-svg libnotify acpi_call."
}

main "$@"
