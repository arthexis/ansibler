#!/bin/bash
# Run only inside the disposable CI job container. No mounts or host services.
set -euo pipefail
test -f /.dockerenv
work=$(mktemp -d)
guest=$work/root
mkdir -p "$guest"/{dev,proc,sys,run,tmp,root,var/lib,etc/systemd/system,opt/ansibler,usr}
cp -a /usr/{bin,sbin,lib,lib64,share} "$guest/usr/"
cp -a /{bin,sbin,lib,lib64} "$guest/"
cp /etc/{passwd,group,os-release,nsswitch.conf} "$guest/etc/"
touch "$guest/etc/machine-id"
chmod 1777 "$guest/tmp"
cp src/ansibler/{__init__,evidence,local}.py "$guest/opt/ansibler/"
mkdir -p "$guest/opt/collection/plugins/module_utils"
cp collection/plugins/module_utils/{lifecycle,publication,recovery,scheduler,unit_policy,sqlite_cut,socket_fence}.py "$guest/opt/collection/plugins/module_utils/"
mkdir -p "$guest/opt/collection/plugins/modules"
cp collection/plugins/modules/sqlite_migrate.py "$guest/opt/collection/plugins/modules/"
cp tests/vm/guest.py "$guest/opt/"
cat > "$guest/etc/systemd/system/ansibler-test.service" <<'UNIT'
[Unit]
Description=Disposable Ansibler lifecycle probe
After=basic.target
[Service]
Type=oneshot
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS0
ExecStart=/usr/bin/python3 -B /opt/guest.py
TimeoutStartSec=510
UNIT
truncate -s 4G "$work/disk"
mkfs.ext4 -q -d "$guest" "$work/disk"
kernel=$(ls /boot/vmlinuz-* | sort -V | tail -1)
initrd=/boot/initrd.img-${kernel#/boot/vmlinuz-}
test -s "$initrd"
timeout 600 qemu-system-x86_64 -accel tcg -cpu max -m 1536 -smp 2 -nic none \
  -display none -monitor none -serial stdio -kernel "$kernel" -initrd "$initrd" \
  -drive file="$work/disk",format=raw,if=virtio \
  -append 'root=/dev/vda rw console=ttyS0 panic=-1 quiet systemd.unit=ansibler-test.service ansibler.disposable=1' \
  > "$work/log" 2>&1 || { tail -70 "$work/log"; exit 1; }
grep 'ANSIBLER_VM' "$work/log"
grep -q 'ANSIBLER_VM PASS' "$work/log" || { tail -70 "$work/log"; exit 1; }
