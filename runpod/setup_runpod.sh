#!/bin/bash
# Set up a RunPod GPU pod (Ubuntu, e.g. the "Runpod PyTorch" template) to render character videos with
# Blender 4.5.17 + Eevee on the GPU. Safe to re-run (e.g. after the pod restarts).
#
#   bash /workspace/unity3d_to_mp4/runpod/setup_runpod.sh
#
# Start it with "bash", as above: network volumes refuse chmod, so ./setup_runpod.sh gives "Permission denied".
#
# What it does:
#   1. installs the system libraries Blender needs (+ tmux, rsync) and the Python packages in requirements.txt
#   2. downloads Blender 4.5.17 LTS for Linux into blender/ in this project (on the volume, kept across
#      restarts), or into /root/blender on the pod's own disk if the volume doesn't allow running programs.
#      Set BLENDER_PARENT=/root/blender to go straight there.
#   3. checks that Eevee really renders on the NVIDIA GPU, not in software on the CPU.
#      RunPod containers often lack NVIDIA's graphics (EGL/Vulkan) libraries, so if the first check
#      fails it installs the ones matching the host driver and tries OpenGL and Vulkan.
#   4. saves the working settings to /workspace/unity3d_env.sh (loaded automatically in new shells)
set -euo pipefail
WORK=/workspace
BL_VER=4.5.17
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"                       # the project folder
LOCAL_PARENT=/root/blender                      # the pod's own disk
BL_PARENT=${BLENDER_PARENT:-$ROOT/blender}
BL_DIR=$BL_PARENT/blender-$BL_VER-linux-x64
CHECK="$HERE/gpu_check.py"
log() { echo "[$(date +%H:%M:%S)] $*"; }

if [ "$(id -u)" != 0 ]; then
  echo "This needs root to install packages. Run:  sudo bash $HERE/$(basename "$0")"
  exit 1
fi

log "1/4 System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq wget xz-utils tmux rsync python3 kmod \
  libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 \
  libgl1 libegl1 libglvnd0 libvulkan1 python3-pip >/dev/null
# UnityPy reads Tabletop Simulator / HeroForge .unity3d bundles
python3 -m pip install -q -r "$ROOT/requirements.txt" 2>/dev/null \
  || python3 -m pip install -q --break-system-packages -r "$ROOT/requirements.txt"
log "    done"

log "2/4 Blender $BL_VER"
use_parent() { BL_PARENT=$1; BL_DIR=$BL_PARENT/blender-$BL_VER-linux-x64; }
can_run_from() {   # can files in $1 be made executable and run? RunPod network volumes often refuse
  local t="$1/.run_test.$$" ok=1
  if mkdir -p "$1" && printf '#!/bin/sh\nexit 0\n' > "$t" && chmod 755 "$t" && "$t"; then ok=0; fi 2>/dev/null
  rm -f "$t" 2>/dev/null || true
  return $ok
}
blender_works() {
  local out
  out=$("$BL_DIR/blender" -b --factory-startup --version 2>&1 || true)
  [[ "$out" == *"Blender $BL_VER"* ]]
}
unpack() { mkdir -p "$BL_PARENT" && tar --no-same-owner -xf /tmp/blender.tar.xz -C "$BL_PARENT" 2>/tmp/blender_unpack.log; }

if [ "$BL_PARENT" != "$LOCAL_PARENT" ] && ! can_run_from "$BL_PARENT"; then
  echo "    $BL_PARENT doesn't allow running programs (normal on a network volume)."
  echo "    Using the pod's own disk instead: run this setup again if the pod restarts."
  use_parent "$LOCAL_PARENT"
fi
if ! blender_works && [ -x "$LOCAL_PARENT/blender-$BL_VER-linux-x64/blender" ]; then
  use_parent "$LOCAL_PARENT"                    # an earlier run had to put it here
fi
if ! blender_works; then
  wget -q --show-progress -O /tmp/blender.tar.xz \
    "https://download.blender.org/release/Blender4.5/blender-$BL_VER-linux-x64.tar.xz"
  if ! { unpack && blender_works; } && [ "$BL_PARENT" != "$LOCAL_PARENT" ]; then
    echo "    Blender doesn't work from $BL_PARENT; using the pod's own disk instead."
    rm -rf "$BL_DIR"
    use_parent "$LOCAL_PARENT"
    unpack || true
  fi
  if ! blender_works; then
    echo "Blender could not be installed in $BL_PARENT:"
    tail -3 /tmp/blender_unpack.log
    "$BL_DIR/blender" -b --factory-startup --version 2>&1 | tail -5 || true
    exit 1
  fi
  rm -f /tmp/blender.tar.xz
fi
echo "    $BL_DIR"
ln -sf "$BL_DIR/blender" /usr/local/bin/blender

gpu_test() {   # $1 = opengl|vulkan ; prints the GPU_CHECK line, returns 0 if it rendered on the GPU
  local out
  out=$(timeout 300 blender -b --factory-startup --gpu-backend "$1" -P "$CHECK" 2>&1 | grep GPU_CHECK || true)
  echo "    $1: ${out:-no result (backend failed to start)}"
  [[ "$out" == GPU_CHECK_OK* ]]
}

pick_backend() {
  for b in opengl vulkan; do
    if gpu_test "$b"; then BACKEND=$b; return 0; fi
  done
  return 1
}

log "3/4 Is Eevee on the GPU?"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader || { echo "nvidia-smi failed: no GPU visible"; exit 1; }
BACKEND=""
if ! pick_backend; then
  log "    Software rendering only: installing NVIDIA graphics libraries that match the host driver"
  DRV=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -1 | tr -d ' ')
  RUN=/tmp/NVIDIA-Linux-x86_64-$DRV.run
  for url in "https://us.download.nvidia.com/XFree86/Linux-x86_64/$DRV/NVIDIA-Linux-x86_64-$DRV.run" \
             "https://us.download.nvidia.com/tesla/$DRV/NVIDIA-Linux-x86_64-$DRV.run"; do
    [ -s "$RUN" ] || wget -q -O "$RUN" "$url" || rm -f "$RUN"
  done
  [ -s "$RUN" ] || { echo "Could not download NVIDIA driver $DRV. See README (RunPod troubleshooting)."; exit 1; }
  rm -rf /tmp/nvdrv && sh "$RUN" --extract-only --target /tmp/nvdrv >/dev/null
  LIBDIR=/usr/lib/x86_64-linux-gnu
  # copy only the user-space graphics libraries; never overwrite what the container runtime mounted
  for f in /tmp/nvdrv/libEGL_nvidia.so.$DRV /tmp/nvdrv/libGLX_nvidia.so.$DRV /tmp/nvdrv/libnvidia-eglcore.so.$DRV \
           /tmp/nvdrv/libnvidia-glcore.so.$DRV /tmp/nvdrv/libnvidia-glsi.so.$DRV /tmp/nvdrv/libnvidia-tls.so.$DRV \
           /tmp/nvdrv/libnvidia-gpucomp.so.$DRV /tmp/nvdrv/libnvidia-glvkspirv.so.$DRV /tmp/nvdrv/libnvidia-rtcore.so.$DRV \
           /tmp/nvdrv/libnvidia-allocator.so.$DRV; do
    [ -f "$f" ] && [ ! -e "$LIBDIR/$(basename "$f")" ] && cp "$f" "$LIBDIR/" || true
  done
  ln -sf "$LIBDIR/libEGL_nvidia.so.$DRV" "$LIBDIR/libEGL_nvidia.so.0"
  ln -sf "$LIBDIR/libGLX_nvidia.so.$DRV" "$LIBDIR/libGLX_nvidia.so.0"
  mkdir -p /usr/share/glvnd/egl_vendor.d /usr/share/vulkan/icd.d
  echo '{"file_format_version":"1.0.0","ICD":{"library_path":"libEGL_nvidia.so.0"}}' \
    > /usr/share/glvnd/egl_vendor.d/10_nvidia.json
  echo '{"file_format_version":"1.0.0","ICD":{"library_path":"libGLX_nvidia.so.0","api_version":"1.3"}}' \
    > /usr/share/vulkan/icd.d/nvidia_icd.json
  ldconfig
  log "    retrying"
  pick_backend || {
    echo
    echo "Eevee still can't reach the GPU on this pod. Stop here (it would render on the CPU, very slowly)."
    echo "Try: terminate this pod and deploy one with the environment variable NVIDIA_DRIVER_CAPABILITIES=all,"
    echo "or a different host/region. See README, 'RunPod troubleshooting'."
    exit 1
  }
fi
log "    Eevee renders on the GPU with the $BACKEND backend"

log "4/4 Saving settings"
cat > $WORK/unity3d_env.sh <<ENV
export BLENDER=$BL_DIR/blender
export SWING_GPU_BACKEND=$BACKEND
ENV
grep -q unity3d_env.sh ~/.bashrc 2>/dev/null || echo "source $WORK/unity3d_env.sh" >> ~/.bashrc
log "Ready. Next:  source $WORK/unity3d_env.sh   then start a tmux session (see README)."
