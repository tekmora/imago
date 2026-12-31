# 43. Netboot Turns Kexec Handover Off

Date: 2026-12-31

## Status

Accepted. Amends [ADR-0034](0034-ipxe-netboot.md) decision 4.

## Context

[ADR-0034](0034-ipxe-netboot.md) defined the iPXE script and its kernel arguments. A `docker-nvidia` guest with 4096 MiB then ran out of memory while it downloaded the root image (issue #310).

- The image's kernel (7.0.0-56-generic) enables kexec handover by default. It reserves memory for it at boot, more with a larger initrd, and the root download cannot use that memory.
- The kernel option `KEXEC_HANDOVER_ENABLE_DEFAULT` turns it on by default. Its help text in Linux 7.0 says that `kho=off` overrides this at boot.
- Upstream has since added the advice not to enable kexec handover by default on general-purpose systems (commit `924f91207d26`, 2026-12-14). The releases 7.0 to 7.4 do not carry that text.

Each size was booted twice on 2026-12-31: 2560, 2816, 3328, 3584, 4096 and 4608 MiB with the kernel default, and 1792 to 3072 MiB in steps of 256, 3584 and 4096 MiB with `kho=off`. These are the smallest of those sizes at which both boots passed:

| Flavor | Kernel default | With `kho=off` |
| :--- | ---: | ---: |
| `docker-nvidia` | 4608 MiB | 2816 MiB |
| `base-nvidia-modern` | 4096 MiB | 2560 MiB |
| `base-generic` | 2816 MiB | 2048 MiB |

One `docker-nvidia` boot at 2816 MiB passed with the kernel default. In that boot the kernel logged `KHO: Failed to reserve scratch area, disabling kexec handover`.

## Decision

1. The generated iPXE script passes `kho=off` on the kernel line, for every flavor.
2. The netboot smoke test keeps its guest at 4096 MiB instead of deriving the size from the root image.

## Consequences

- **Positive**: a netbooted host needs less memory, and the smoke test has more than 1 GiB to spare for the largest flavor measured.
- **Negative**: a netbooted host has no kexec handover. An operator who needs it writes their own kernel line without the argument and provides the memory.
- **Neutral**: disk boots do not use the script and keep the kernel default.
- The base image's squashfs is 1462 MiB, not the 605 MiB that ADR-0034 estimated from the daily cloud image.

## References

- [ADR-0034](0034-ipxe-netboot.md): the netboot design this record amends.
- Linux [`kernel/liveupdate/Kconfig`](https://github.com/torvalds/linux/blob/v7.0/kernel/liveupdate/Kconfig) at tag v7.0, read 2026-12-31.
- Linux [`Documentation/admin-guide/mm/kho.rst`](https://github.com/torvalds/linux/blob/924f91207d26/Documentation/admin-guide/mm/kho.rst) at commit `924f91207d26`, read 2026-12-31.
- `tools/ci/netboot_assets.py`, `tests/test_netboot_assets.py`, `docs/platforms/baremetal.md`, issue #310.
