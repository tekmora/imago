#!/usr/bin/env bash
# Copyright 2026 Lusoris
# 35-gpu-nvidia-datacenter.sh — NVIDIA Datacenter (Hopper & Blackwell) driver stack
# Installs the server branch's open kernel modules, Fabric Manager for NVLink and the Container
# Toolkit; 29 sets up its repository and 38 generates the CDI specification.
# The branch is drivers.nvidia.datacenter_driver in versions.json.
set -euo pipefail

DRIVER_BRANCH="${NVIDIA_DATACENTER_BRANCH:?NVIDIA_DATACENTER_BRANCH must come from versions.json}"

install_datacenter_driver_and_fabric() {
  echo "==> Installing NVIDIA server branch ${DRIVER_BRANCH} open kernel modules and Fabric Manager..."
  # Fabric Manager depends on the -server driver packages, so the tier installs that series.
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    nvidia-headless-"${DRIVER_BRANCH}"-server-open \
    nvidia-utils-"${DRIVER_BRANCH}"-server \
    nvidia-fabricmanager-"${DRIVER_BRANCH}" \
    nvidia-container-toolkit \
    hwinfo

  if systemctl cat nvidia-fabricmanager.service >/dev/null 2>&1; then
    sudo systemctl enable nvidia-fabricmanager.service
  else
    echo "    nvidia-fabricmanager.service is not installed; Fabric Manager is not enabled." >&2
  fi
}

main() {
  install_datacenter_driver_and_fabric
  echo "==> 35-gpu-nvidia-datacenter: Complete."
}

main "$@"
