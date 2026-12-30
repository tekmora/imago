#!/usr/bin/env bash
# Copyright 2026 Lusoris
# 33-gpu-nvidia-legacy.sh — NVIDIA Legacy (Pascal & Volta) driver and container runtime
# Headless driver of the legacy branch (drivers.nvidia.legacy_driver in versions.json) and
# the NVIDIA Container Toolkit; repository setup runs in 29 and CDI generation in 38.
set -euo pipefail

DRIVER_BRANCH="${NVIDIA_LEGACY_DRIVER:?NVIDIA_LEGACY_DRIVER must come from versions.json}"
# tools/ci/upstream_sources.py checks that cuda-compat for this CUDA label depends on the driver branch. No CUDA toolkit is installed.
CUDA_VER="${CUDA_LEGACY:?CUDA_LEGACY must come from versions.json}"

install_legacy_driver() {
  echo "==> Installing NVIDIA legacy branch ${DRIVER_BRANCH} (CUDA ${CUDA_VER}) and container toolkit..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    nvidia-headless-"${DRIVER_BRANCH}" \
    nvidia-utils-"${DRIVER_BRANCH}" \
    nvidia-container-toolkit \
    hwinfo
}

main() {
  install_legacy_driver
  echo "==> 33-gpu-nvidia-legacy: Complete."
}

main "$@"
