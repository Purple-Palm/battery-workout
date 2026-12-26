#!/usr/bin/env bash
# Installs and removes the program in a copy of this system that exists only in memory: an overlay over / with its own
# processes, no network, no systemd and a plain file in place of the battery. The real system is not touched.
# Checks that the uninstaller takes away exactly what the installer has brought. Run: tests/test_install.sh (asks sudo)
set -euo pipefail

if [[ -z ${BW_SANDBOX-} ]]; then
    ((EUID)) || { echo "Запустите от своего пользователя." >&2; exit 1; }
    exec sudo unshare --mount --pid --fork --ipc --net --propagation private \
        env BW_SANDBOX=1 BW_USER="$(id -un)" bash "$(realpath "$0")"
fi

project=$(dirname "$(dirname "$(realpath "$0")")")
uid=$(id -u "$BW_USER")

# ── the copy ──
t=$(mktemp -d)
trap 'cd /; umount -l "$t"; rmdir "$t"' EXIT
mount -t tmpfs tmpfs "$t"
mkdir "$t"/{up,work,root}
mount -t overlay overlay -o "lowerdir=/,upperdir=$t/up,workdir=$t/work" "$t/root"
r=$t/root
mount -t proc proc "$r/proc"
mount -t sysfs -o ro sysfs "$r/sys"
mount --rbind /dev "$r/dev"
mount -t tmpfs tmpfs "$r/tmp"
mount -t tmpfs tmpfs "$r/run"
chmod 1777 "$r/tmp"
install -d -o "$BW_USER" "$r/run/user/$uid" "$r/tmp/home"
cp -r "$project" "$r/tmp/project"
chown -R "$BW_USER": "$r/tmp/project"

# ── the battery: files with the same names ──
mkdir -p "$r/proc/acpi" 2>/dev/null || true
mount -t tmpfs tmpfs "$r/proc/acpi"
mount -t tmpfs tmpfs "$r/sys/kernel/debug"
mkdir -p "$r/sys/kernel/debug/ec/ec0"
touch "$r/proc/acpi/call"
python3 - "$r/sys/kernel/debug/ec/ec0/io" <<'PY'
import sys
b = bytearray(256)
for at, v in ((0xC6, 11900), (0xE3, 3950), (0xE5, 4100), (0xE7, 3850)):
    b[at], b[at + 1] = v & 255, v >> 8
b[0xA3], b[0xD7] = 0x80, 24
open(sys.argv[1], "wb").write(b)
PY
echo HP >"$t/vendor"
echo 8332 >"$t/board"
mount --bind "$t/vendor" "$r/sys/class/dmi/id/sys_vendor"
mount --bind "$t/board" "$r/sys/class/dmi/id/board_name"

# ── commands that would reach outside are written down; sudo asks for a password, as it does on most machines ──
mv "$r/usr/bin/systemctl" "$r/usr/bin/systemctl.real"
cat >"$r/usr/bin/systemctl" <<'SH'
#!/bin/sh
echo "systemctl $*" >>/run/calls
case " $* " in *" is-active "*) exit 3 ;; esac
SYSTEMD_OFFLINE=1 exec /usr/bin/systemctl.real "$@" 2>/dev/null
SH
rm "$r/usr/bin/modprobe"
printf '#!/bin/sh\necho "modprobe $*" >>/run/calls\n' >"$r/usr/bin/modprobe"
chmod 755 "$r/usr/bin/systemctl" "$r/usr/bin/modprobe"
rm -f "$r"/etc/sudoers.d/*
echo "$BW_USER ALL=(ALL) ALL" >"$r/etc/sudoers.d/test"
mkdir "$r/tmp/bin"
printf '#!/bin/sh\necho test\n' >"$r/tmp/bin/password"
printf '#!/bin/sh\ncase $1 in -kn | -n) exec /usr/bin/sudo "$@" ;; esac\nexec /usr/bin/sudo -A "$@"\n' >"$r/tmp/bin/sudo"
chmod 755 "$r"/tmp/bin/*
chroot "$r" chpasswd <<<"$BW_USER:test"

user() {
    chroot "$r" setpriv --reuid "$BW_USER" --regid "$(id -g "$BW_USER")" --init-groups env -i -C /tmp/home \
        HOME=/tmp/home USER="$BW_USER" LANG=C.UTF-8 XDG_RUNTIME_DIR="/run/user/$uid" SUDO_ASKPASS=/tmp/bin/password \
        PATH=/tmp/bin:/usr/local/bin:/usr/bin "$@"
}
files() { # new or changed, compared with the real system
    {
        find "$t/up" ! -type d ! -type c ! -path '*/var/db/sudo/*' -printf '/%P\n'
        find "$r/run" ! -type d ! -path "$r/run/calls" ! -path "$r/run/s[uy]*/*" -printf '/run/%P\n'
        find "$r/tmp/home" ! -type d ! -name 'ksycoca6*' -printf '/tmp/home/%P\n'
    } | sort
}
gone() { find "$t/up" -type c -printf '/%P\n' | sort; } # no longer there
folders() { find "$r"/{etc,opt,usr/local,var/lib,var/log} -xdev -type d -printf '%P\n' | sort; }
bad=0
say() { # NAME, then a command that has to succeed
    local name=$1
    shift
    if "$@"; then echo "PASS $name"; else
        echo "FAIL $name"
        bad=1
    fi
}
same() { diff "$t/$1" "$t/$2"; }
no() { ! "$@"; }
quiet() { "$@" &>"$t/out" || { sed 's/^/     /' "$t/out"; return 1; }; }
refuses() { # WORDS, then a command that has to fail saying them
    local words=$1
    shift
    if "$@" &>"$t/out"; then return 1; fi
    grep -q "$words" "$t/out" || { sed 's/^/     /' "$t/out"; return 1; }
}

# ── start clean, whatever is installed on this machine ──
say "a clean start" quiet user /tmp/project/uninstall.sh --purge
say "nothing of the program is left" no grep . <(find "$r"/{etc,opt,usr,var} -xdev -iname '*battery*workout*')
files >"$t/f0"
gone >"$t/g0"
folders >"$t/d0"

echo 1234 >"$t/board"
say "refuses another laptop" refuses "не поддерживается" user /tmp/project/install.sh
files >"$t/f1"
say "… and has changed nothing" same f0 f1
echo 8332 >"$t/board"

say "installs" quiet user /tmp/project/install.sh
files >"$t/f2"
comm -13 "$t/f0" "$t/f2" | sed 's/^/     /'
say "has taken nothing away" no grep . <(comm -23 "$t/f0" "$t/f2"; comm -13 "$t/g0" <(gone))
say "both services are on" test -L "$r/etc/systemd/system/multi-user.target.wants/battery-workout.service" -a \
    -L "$r/etc/systemd/system/sysinit.target.wants/battery-normal-mode.service"
say "the unit files are sound" quiet chroot "$r" systemd-analyze verify --man=no battery-workout.service battery-normal-mode.service
say "sudo still wants a password" refuses "password" user sudo -n true
say "… but not for this program" quiet user sudo -n /usr/local/bin/battery-workout status
say "the installed copy is the one from the project" test -z "$(for f in bin/battery-workout bin/battery-workout-app; do
    cmp "$r/tmp/project/$f" "$r/usr/local/$f" 2>&1; done; for f in model report draw charts ui window tray; do
    cmp "$r/tmp/project/lib/$f.py" "$r/usr/local/lib/battery-workout/$f.py" 2>&1; done)"
say "the analysis finds its other half" quiet user battery-workout analyse
say "the hub gets its report" quiet user sh -c "battery-workout report --json | python3 -m json.tool"
files >"$t/f3"
say "… which has left nothing behind" same f2 f3
say "installs over itself" quiet user /tmp/project/install.sh
files >"$t/f3"
say "… and adds nothing" same f2 f3

# ── version 1 had its window in Konsole ──
folders >"$t/d3"
s=$r/usr/local/share
mkdir -p "$s"/{konsole,color-schemes,locale/en@batteryworkout/LC_MESSAGES}
touch "$s"/konsole/BatteryWorkout.{profile,colorscheme} "$s/color-schemes/BatteryWorkout.colors" \
    "$s/locale/en@batteryworkout/LC_MESSAGES/konsole.mo"
user sh -c 'mkdir -p .cache/battery-workout/konsole; touch .cache/battery-workout/konsole/konsolerc'
say "installs over version 1" quiet user /tmp/project/install.sh
files >"$t/f3"
folders >"$t/d4"
say "… and takes away what that needed for Konsole" same f2 f3
say "… with its folders" same d3 d4

# ── some use, then away with it ──
mkdir -p "$r"/var/{log,lib}/battery-workout "$r/run/battery-workout"
echo '{}' | tee "$r/etc/battery-workout.json" "$r/var/log/battery-workout/log.txt" "$r/var/lib/battery-workout/wanted" \
    "$r/run/battery-workout/state.json" >/dev/null
user sh -c 'mkdir -p .config/autostart .local/state .cache/battery-workout/konsole
    touch .config/autostart/battery-workout.desktop .config/battery-workout.json .local/state/battery-workout.json \
        .cache/battery-workout/konsole/konsolerc $XDG_RUNTIME_DIR/battery-workout-visible'
files >"$t/f4"
rm "$r/proc/acpi/call"
mkdir "$r/proc/acpi/call"
say "without the firmware nothing is removed" refuses "ничего не удалено" user /tmp/project/uninstall.sh
files >"$t/f5"
echo /var/lib/battery-workout/wanted >"$t/gone" # the wish to run is taken back before the battery is asked
comm -23 "$t/f4" "$t/f5" >"$t/less"
say "… really nothing" same gone less
rmdir "$r/proc/acpi/call"
touch "$r/proc/acpi/call"
: >"$r/run/calls"
say "the installed uninstaller works" quiet user /usr/local/lib/battery-workout/uninstall.sh
say "it has stopped the cycles" grep -q "systemctl stop battery-workout" "$r/run/calls"
say "the last word to the battery was: normal mode" grep -q 'SBCO 0x0$' "$r/proc/acpi/call"
files >"$t/f6"
sort >"$t/f7" - "$t/f0" <<'LIST'
/etc/battery-workout.json
/tmp/home/.config/battery-workout.json
/tmp/home/.local/state/battery-workout.json
/var/log/battery-workout/log.txt
LIST
say "only the log and the settings are left" same f7 f6
say "--purge" quiet user /tmp/project/uninstall.sh --purge
files >"$t/f8"
folders >"$t/d8"
say "nothing is left" same f0 f8
say "nothing else is gone" no grep . <(comm -13 "$t/g0" <(gone))
say "no empty folders either" no grep . <(comm -13 "$t/d0" "$t/d8")
say "a wrong option is explained" refuses "uninstall.sh --purge" user /tmp/project/uninstall.sh --what
exit $bad
