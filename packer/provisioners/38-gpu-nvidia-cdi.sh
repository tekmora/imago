#!/usr/bin/env bash
# Copyright 2026 Lusoris
# 38-gpu-nvidia-cdi.sh — Generate the NVIDIA CDI specification and set group access
# Runs after NVIDIA legacy, mainstream, and datacenter driver installation (33, 34, 35).
# Complies with NASA/JPL Power of 10: short functions (<= 60 lines), checked returns.
set -euo pipefail

configure_nvidia_runtime() {
  echo "==> Configuring NVIDIA CDI and user permissions..."
  if command -v nvidia-ctk >/dev/null 2>&1; then
    if ! sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml; then
      echo "    nvidia-ctk cdi generate returned non-zero; /etc/cdi/nvidia.yaml was not written at build time." >&2
    fi
  fi
  sudo usermod -aG render,video ubuntu
}

main() {
  configure_nvidia_runtime
  echo "==> 38-gpu-nvidia-cdi: Complete."
}

main "$@"
