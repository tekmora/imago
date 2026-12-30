#!/usr/bin/env bash
# Copyright 2026 Lusoris
# 29-gpu-nvidia-toolkit-repository.sh — Configure NVIDIA Container Toolkit apt repository
# Installs the libnvidia-container signing key, writes the signed-by apt list, and updates apt indexes.
# Complies with NASA/JPL Power of 10: short functions (<= 60 lines), checked returns.
set -euo pipefail

setup_nvidia_toolkit_repository() {
  echo "==> Configuring NVIDIA Container Toolkit apt repository..."
  curl -fsSL --max-time 30 https://nvidia.github.io/libnvidia-container/gpgkey |
    sudo gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg

  curl -fsSL --max-time 30 https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list |
    sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' |
    sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list

  sudo apt-get update
}

main() {
  setup_nvidia_toolkit_repository
  echo "==> 29-gpu-nvidia-toolkit-repository: Complete."
}

main "$@"
