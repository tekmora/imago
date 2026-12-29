#!/usr/bin/env bash
# Copyright 2026 Lusoris
# 37-gpu-nvidia-modern.sh — NVIDIA Modern (Ada Lovelace, Hopper) driver stack
# Open kernel modules of drivers.nvidia.modern_driver (versions.json); 600-series stack with native Container Device Interface (CDI).
# Complies with NASA/JPL Power of 10: short functions (<= 60 lines), checked returns.
set -euo pipefail

DRIVER_BRANCH="${NVIDIA_MODERN_DRIVER:?NVIDIA_MODERN_DRIVER must come from versions.json}"
CUDA_VER="${CUDA_MODERN:?CUDA_MODERN must come from versions.json}"

install_modern_driver() {
  echo "==> Installing NVIDIA modern branch ${DRIVER_BRANCH} (CUDA ${CUDA_VER}) and toolkit..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    nvidia-headless-"${DRIVER_BRANCH}"-open \
    nvidia-utils-"${DRIVER_BRANCH}" \
    nvidia-container-toolkit \
    hwinfo
}

configure_nvidia_cdi() {
  echo "==> Generating CDI specifications for Ada Lovelace / Hopper hardware..."
  sudo mkdir -p /etc/cdi
  if command -v nvidia-ctk >/dev/null 2>&1; then
    if ! sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml; then
      echo "    nvidia-ctk cdi generate returned non-zero; /etc/cdi/nvidia.yaml was not written at build time." >&2
    fi
    if ! sudo nvidia-ctk runtime configure --runtime=containerd --mode=cdi; then
      echo "    nvidia-ctk runtime configure returned non-zero; containerd was not switched to CDI mode." >&2
    fi
  fi
  sudo usermod -aG render,video ubuntu
}

main() {
  install_modern_driver
  configure_nvidia_cdi
  echo "==> 37-gpu-nvidia-modern: Complete."
}

main "$@"
