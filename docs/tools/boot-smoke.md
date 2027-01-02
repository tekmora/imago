# Boot Smoke Test

A Packer build that finishes shows only that the provisioners ran. It does not show that the image boots. The `Boot the Image Once` step of [`release-matrix.yml`](https://github.com/cordanaLLM/imago/blob/main/.github/workflows/release-matrix.yml) boots every built flavor once, before its SBOM is generated and before it is compressed, catalogued and released. A flavor that does not boot fails its job and is never published.

## Run it

```bash
python3 -I tools/ci/boot_smoke.py --image packer/output-images/base-generic/<image>.qcow2 --accel kvm
```

It needs `qemu-system-x86_64` and `xorriso`. `--accel` is `kvm` on a workstation and `tcg` on a hosted runner, which has no `/dev/kvm`. `--timeout` (default 1500 s) is the deadline for the marker. The script exits 0 and prints `boot smoke test passed:` with the marker line, or prints `::error::boot smoke test failed for <image>:` with the reason and the last 40 lines of the QEMU and serial log, and exits 1.

## What it does

[`tools/ci/boot_smoke.py`](https://github.com/cordanaLLM/imago/blob/main/tools/ci/boot_smoke.py):

1. Writes a NoCloud seed (`cidata` ISO) with a fresh instance id, so cloud-init runs again on an image whose state `99-cleanup.sh` cleared.
2. Boots the image with `snapshot=on`: writes go to a throw-away overlay and the image file stays byte-identical.
3. The seed's `runcmd` writes `IMAGO-BOOT-OK <nonce> <kernel release>` to `ttyS0` and powers the machine off.
4. Polls the serial log until the marker with this run's nonce appears, QEMU exits or the deadline passes.

The marker proves that the kernel booted, the root file system mounted, systemd reached `cloud-final.service` and cloud-init read the seed. The seed holds the nonce reversed and the guest's `rev` turns it round, so a console that only echoes the seed shows no marker.

| Case | Result |
| :--- | :--- |
| Marker with this run's nonce | pass |
| Marker with another nonce, or the seed echoed | fail at the deadline |
| No output | fail at the deadline |
| QEMU exits before the marker | fail at once, with its exit code |
| Missing file, not `.qcow2`, unknown accelerator | fail before QEMU starts |

## When the build itself hangs

The smoke test needs a finished image. A build machine that stops before SSH opens fails earlier, in Packer, which reports only a timeout. `packer/sources.pkr.hcl` therefore writes the machine's serial console to `packer/output-images/<flavor>-console.log`. The file lies beside the flavor's directory, because Packer deletes that directory when a build fails.

The release build prints the end of that file after a failed build. The name follows the Packer variable `flavor`, which a local `make build` leaves at `base-generic` unless you set it. The next build under the same name overwrites the file once QEMU starts; a build that fails earlier leaves the old one. For a local build, set the variable and run the same tool:

```bash
PKR_VAR_flavor=base-generic make build FLAVOR=base-generic
python3 -I tools/ci/build_console.py packer/output-images/base-generic-console.log
```

It reads the last 4 MiB of the file and prints at most 200 lines of 400 characters. While systemd waits for a job it redraws one line up to three times a second; only the last 30 of these lines are printed. Of what remains, the tool looks at the last 256 KiB.

The job log is public, so [`tools/ci/build_console.py`](https://github.com/tekmora/imago/blob/main/tools/ci/build_console.py) replaces what looks like a credential with `[removed]`. The filter goes by name and shape. It is a second defence, not a proof: keep real credentials off the console, because a short secret without a known name or shape is printed.

- **By name:** the rest of a line after a known word and the next `:` or `=` within 128 characters, even when only a message follows. The lines below it that are indented deeper, and the list items below it, go as well, because YAML puts long values there; a systemd `Starting` line is indented too and goes with them when it follows directly. A less indented line between the name and its value, such as a message of another program, ends this: what follows is printed. The known words are `password`, `passwd`, `passphrase`, `passcode`, `pwd`, `psk`, `secret`, `token`, `authorization`, and `key` behind `access`, `api`, `client`, `encryption`, `private` or `signing`; `pass` and `pw` count directly before the `:` or `=`. They also count inside a longer name such as `DB_PASSWORD`, but `Bypass` is a kernel message. The value after `bearer`, `sshpass -p`, `--password`, `--passwd`, `--token` and `--secret` is removed too. Any other name is not known. Such a word inside the name of a systemd unit, a Python file or a cloud-init stage is exempt only in the known forms of their messages, for example `run-secrets.mount: Failed with result`; any other text after the name is removed. A few common messages that say why a boot failed are exempt too.
- **By position:** the rest of a line after `name:` when the name is lowercase, no space follows the colon, and the name stands at the start of a line, where a kernel timestamp may come first, after a colon and a space, or behind `echo`; everything behind `printf`, whose values follow a format; and the password in a web address.
- **By shape:** hashes, private keys, and unbroken runs of 32 or more letters, digits, `+`, `/`, `_` and `-` that are not made of short words, as kernel symbols are. In a path below a system directory such as `/usr` or `/var`, each name is judged alone. A private key with only its first or only its last line in the log takes all text after or before it along.
- **By character:** everything outside printable ASCII; an ellipsis becomes three dots and a space.

Each console line is printed behind a `|`, so no guest line can act as a workflow command. [`tests/test_build_console.py`](https://github.com/tekmora/imago/blob/main/tests/test_build_console.py) plants a credential for each rule and holds ordinary boot lines that must stay whole.

## Evidence

- **Live.** The Ubuntu 26.04 cloud image booted to the marker under KVM in 25 s and under emulation (`tcg`) in 95 s on a workstation; its SHA-256 was unchanged afterwards. An empty disk failed at the deadline.
- **Tests.** [`tests/test_boot_smoke.py`](https://github.com/cordanaLLM/imago/blob/main/tests/test_boot_smoke.py) runs the script against a stub QEMU for every case of the table, holds the overlay and read-only seed in the QEMU command line, and checks that the workflow runs the step between the build and compression, without `continue-on-error`.
