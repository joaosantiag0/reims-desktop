#!/usr/bin/env bash
# Boot a Golden Gate (macOS 27 / 26B131) disk on Linux/KVM using the
# reims-vgpu QEMU built by the spike workflow.
set -euo pipefail

: "${DISK:?Set DISK to the Golden Gate qcow2}"
: "${OPEN_CORE_IMG:?Set OPEN_CORE_IMG to the OpenCore.img from prepare_opencore.py}"
: "${ROM:?Set ROM to ReimsGraphics.rom}"
: "${QEMU:?Set QEMU to qemu-system-x86_64}"

FW_CODE="${FW_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}"
FW_VARS_TPL="${FW_VARS_TPL:-/usr/share/OVMF/OVMF_VARS_4M.fd}"
QMP_PORT="${QMP_PORT:-4444}"
SSH_PORT="${SSH_PORT:-2222}"
MEM="${MEM:-8192}"
CPUS="${CPUS:-4}"
MAC="${MAC:-52:54:00:12:34:56}"
RESOLUTION="${RESOLUTION:-1920x1080}"
RUN_DIR="${RUN_DIR:-$PWD/runs/$(date +%Y%m%d-%H%M%S)}"
GPU_SELECT="${GPU_SELECT:-default}"

for f in "$DISK" "$OPEN_CORE_IMG" "$ROM" "$QEMU" "$FW_CODE" "$FW_VARS_TPL"; do
  [[ -f "$f" ]] || { echo "Missing required file: $f" >&2; exit 1; }
done

mkdir -p "$RUN_DIR"
cp "$FW_VARS_TPL" "$RUN_DIR/OVMF_VARS.fd"
printf '%s\n' "$RUN_DIR" > "$PWD/last-run.txt"

export REIMS_VGPU_WINDOW="${REIMS_VGPU_WINDOW:-0}"
export REIMS_VGPU_LOG="${REIMS_VGPU_LOG:-info}"
export REIMS_VGPU_STATS=1
if [[ "$GPU_SELECT" != "default" ]]; then
  export MESA_VK_DEVICE_SELECT="$GPU_SELECT"
  export VK_LOADER_DEVICE_SELECT="$GPU_SELECT"
fi

CPU_MODEL="Haswell-noTSX,stepping=3,vendor=GenuineIntel,+ssse3,+sse4.2,+popcnt,+avx,+avx2,+aes,+xsave,+xsaveopt,-arat,enforce,kvm=on,+invtsc,vmware-cpuid-freq=on"

nohup setsid "$QEMU" \
  -L "$(dirname "$FW_CODE")" \
  -name golden-gate-test \
  -machine q35,memory-backend=ram,dump-guest-core=off,max-ram-below-4g=1G \
  -object "memory-backend-memfd,id=ram,size=${MEM}M,share=on,prealloc=on,prealloc-threads=${CPUS}" \
  -accel kvm -m "${MEM}M" \
  -cpu "$CPU_MODEL" \
  -smp "${CPUS},sockets=1,cores=${CPUS},threads=1" \
  -global ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off \
  -global ICH9-LPC.disable_s3=1 \
  -global ICH9-LPC.disable_s4=1 \
  -device pcie-root-port,bus=pcie.0,addr=0x1,slot=1,speed=16,width=32 \
  -device isa-applesmc,osk='ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc' \
  -drive "if=pflash,format=raw,readonly=on,file=$FW_CODE" \
  -drive "if=pflash,format=raw,file=$RUN_DIR/OVMF_VARS.fd" \
  -smbios type=2 \
  -device ich9-ahci,id=sata,addr=0x2 \
  -drive "id=opencore,if=none,format=raw,snapshot=on,file=$OPEN_CORE_IMG" \
  -device ide-hd,bus=sata.2,drive=opencore,bootindex=1 \
  -drive "id=disk,if=none,format=qcow2,file=$DISK" \
  -device ide-hd,bus=sata.3,drive=disk,rotation_rate=1 \
  -netdev "user,id=net0,ipv6=off,hostfwd=tcp:127.0.0.1:${SSH_PORT}-:22" \
  -device "virtio-net-pci,netdev=net0,id=net0,mac=${MAC},addr=0x3" \
  -vga none \
  -device "reims-graphics-pci,id=gfx,bus=pcie.0,addr=0x4,romfile=$ROM,displays=1,resolution=${RESOLUTION}" \
  -device qemu-xhci,id=xhci,addr=0x5,p2=8,p3=6,conditional-intr-mapping=on \
  -device usb-kbd,id=kbd,bus=xhci.0 \
  -device usb-tablet,id=tablet,bus=xhci.0 \
  -display none -monitor none \
  -serial "file:$RUN_DIR/serial.log" \
  -msg timestamp=on \
  -qmp "tcp:127.0.0.1:${QMP_PORT},server=on,wait=off" \
  >"$RUN_DIR/stdout.log" 2>"$RUN_DIR/stderr.log" </dev/null &
echo $! > "$RUN_DIR/qemu.pid"
echo "started QEMU pid $(cat "$RUN_DIR/qemu.pid"), run dir $RUN_DIR"
