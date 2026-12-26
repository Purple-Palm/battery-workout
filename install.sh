#!/usr/bin/env bash
# Installs Battery Workout or brings it up to date. Run it as your normal user, not as root.
# Running cycles are not interrupted: the window changes at once, the engine at its next start.
# uninstall.sh removes everything that is put in place here; tests/test_install.sh watches over that.
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"

LIB=/usr/local/lib/battery-workout
SHARE=/usr/local/share
ICONS=$SHARE/icons/hicolor
APP=org.cactus.BatteryWorkout

die() {
    echo "$*" >&2
    exit 1
}
put() { sudo install -Dm644 "$@"; }

((EUID)) || die "Запустите установщик от имени обычного пользователя, без sudo. Пароль будет запрошен при необходимости."
command -v pacman >/dev/null || die "Поддерживается только Arch Linux."

# ── is it a laptop whose battery commands are known? ──
command -v python3 >/dev/null || sudo pacman -S --needed --noconfirm python
python3 -I bin/battery-workout check || exit 1

# ── packages ──
packages=(python-pyqt6 qt6-svg ttf-hack)
if ! modinfo acpi_call &>/dev/null; then
    case $(uname -r) in
    *-arch*) packages+=(acpi_call) ;;
    *-lts) packages+=(acpi_call-lts) ;;
    *) packages+=(acpi_call-dkms) ;; # builds itself for any kernel, but needs the headers of that kernel
    esac
fi
mapfile -t missing < <(pacman -T "${packages[@]}")
if ((${#missing[@]})); then
    sudo pacman -S --needed --noconfirm "${missing[@]}" ||
        die "Не удалось установить пакеты. Обновите систему (sudo pacman -Syu) и запустите установщик повторно."
fi
picture=$(mktemp -d)
trap 'rm -r "$picture"' EXIT
python3 -B lib/ui.py --self-test >/dev/null &&
    python3 -B lib/tray.py --icon share/batteryworkout.svg "$picture/batteryworkout.png" ||
    die "Самопроверка программы завершилась с ошибкой. Установка отменена."

# ── kernel modules: ec_sys reads the battery controller, acpi_call talks to the firmware ──
sudo modprobe -a ec_sys acpi_call ||
    die "Не удалось загрузить модули ядра ec_sys и acpi_call. Если ядро недавно обновлялось, перезагрузите ноутбук и повторите."
put share/modules.conf /etc/modules-load.d/battery-workout.conf

# ── the program ──
sudo install -Dm755 -t /usr/local/bin bin/battery-workout bin/battery-workout-app
put -t $LIB lib/{model,report,draw,charts,ui,window,tray}.py
sudo install -Dm755 -t $LIB uninstall.sh
put -t /etc/systemd/system share/systemd/battery-workout.service share/systemd/battery-normal-mode.service
sudo systemctl daemon-reload
sudo systemctl enable -q battery-workout battery-normal-mode

# UPower must not switch the laptop off because of the wrong percentage of a worn battery.
if ! cmp -s share/upower.conf /etc/UPower/UPower.conf.d/50-battery-workout.conf; then
    put share/upower.conf /etc/UPower/UPower.conf.d/50-battery-workout.conf
    sudo systemctl try-restart upower || true
fi

# The window starts and stops the cycles through sudo and has nowhere to ask for a password. Where sudo wants one, this
# single program is allowed without it; the limits of every setting are inside the program.
# (zz: the last matching rule wins.)
if ! sudo -kn true 2>/dev/null; then
    rule=$(mktemp)
    echo "$(id -un) ALL=(root) NOPASSWD: /usr/local/bin/battery-workout" >"$rule"
    sudo visudo -cqf "$rule" || die "Не удалось создать правило sudo."
    sudo install -Dm440 "$rule" /etc/sudoers.d/zz-battery-workout
    rm "$rule"
fi

# ── the menu entry and its picture ──
put -t $SHARE/applications share/battery-workout.desktop
put -t $ICONS/scalable/apps share/batteryworkout.svg
put -t $ICONS/256x256/apps "$picture/batteryworkout.png"
sudo touch $ICONS
kbuildsycoca6 &>/dev/null || true # KDE; the other desktops look by themselves

# ── an icon that is already running gives way to the new one, together with its window if that was open ──
running() { busctl --user status $APP &>/dev/null; }
if running; then
    window=--tray
    [[ ! -e ${XDG_RUNTIME_DIR-}/battery-workout-visible ]] || window=
    busctl --user call $APP /app $APP quit &>/dev/null || true
    for _ in {1..40}; do
        running || break
        sleep .2
    done
    screen=() # not every desktop tells systemd which one it is
    for name in DISPLAY WAYLAND_DISPLAY XAUTHORITY XDG_CURRENT_DESKTOP; do
        [[ -z ${!name-} ]] || screen+=("--setenv=$name")
    done
    systemd-run --user --quiet --collect "${screen[@]}" battery-workout-app $window
fi

# ── version 1 had its window in Konsole: what only that needed goes ──
if [[ -e $SHARE/konsole/BatteryWorkout.profile ]]; then
    sudo rm -f $SHARE/konsole/BatteryWorkout.{profile,colorscheme} $SHARE/color-schemes/BatteryWorkout.colors \
        $SHARE/locale/en@batteryworkout/LC_MESSAGES/konsole.mo
    (cd $SHARE && sudo rmdir -p --ignore-fail-on-non-empty konsole color-schemes \
        locale/en@batteryworkout/LC_MESSAGES 2>/dev/null) || true
    rm -rf ~/.cache/battery-workout
fi

battery-workout status
echo "Установка завершена. Battery Workout добавлен в меню приложений, команда: battery-workout-app."
echo "Удаление: $LIB/uninstall.sh"
