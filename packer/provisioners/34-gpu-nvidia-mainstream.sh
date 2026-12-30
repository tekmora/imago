#!/usr/bin/env bash
# Copyright 2026 Lusoris
# 34-gpu-nvidia-mainstream.sh — NVIDIA Mainstream (Ampere, Ada, Turing) driver stack
# Headless driver of the mainstream branch (drivers.nvidia.mainstream_driver in versions.json)
# and the NVIDIA Container Toolkit; repository setup runs in 29 and CDI generation in 38.
set -euo pipefail

DRIVER_BRANCH="${NVIDIA_MAINSTREAM_DRIVER:?NVIDIA_MAINSTREAM_DRIVER must come from versions.json}"
# tools/ci/upstream_sources.py checks that cuda-compat for this CUDA label depends on the driver branch. No CUDA toolkit is installed.
CUDA_VER="${CUDA_MAINSTREAM:?CUDA_MAINSTREAM must come from versions.json}"

install_mainstream_driver() {
  echo "==> Installing NVIDIA mainstream branch ${DRIVER_BRANCH} (CUDA ${CUDA_VER}) and container toolkit..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    nvidia-headless-"${DRIVER_BRANCH}" \
    nvidia-utils-"${DRIVER_BRANCH}" \
    nvidia-container-toolkit \
    hwinfo
}

main() {
  install_mainstream_driver
  echo "==> 34-gpu-nvidia-mainstream: Complete."
}

main "$@"
