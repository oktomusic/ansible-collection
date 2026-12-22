# Oktomusic Ansible Collection

`afcms.oktomusic.kiosk` installs `cage`, `seatd`, and `wayland-utils`. It does
not start a compositor, enable services, configure autologin, or install the
Oktomusic app. Alpine 3.25 is tested on both `x86_64` and `x86`.

## Try it in a VM

On an x86-64 Linux desktop, install the host dependencies for your distribution.

**Fedora:**

```sh
sudo dnf install uv qemu-system-x86-core qemu-ui-gtk qemu-img xorriso openssh-clients /usr/bin/curl
```

**Debian or Ubuntu:** Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run:

```sh
sudo apt install qemu-system-x86 qemu-system-gui qemu-utils xorriso curl openssh-client
```

From the checkout:

```sh
uv run --locked python tools/alpine-vm/vm.py start
```

This caches the verified Alpine 3.25.1 Virtual ISO, runs `setup-alpine` with
the [answer file](tools/alpine-vm/answers) on a fresh virtual disk, and opens a
QEMU console for the installed guest. It then applies the playbook over SSH
and prints the installed package versions in your terminal. It uses KVM when
available and can fall back to software emulation.

Pass `--arch x86` for the 32-bit guest, or `--port 2223` if local port 2222 is
busy. The launcher prints commands to SSH into the guest and to rebuild and
reapply the role to the same VM after an edit. Closing the window or pressing
Ctrl+C stops the VM and discards its disk; the installer ISO stays cached.
There is no Wayland desktop to display in this milestone.

## Apply to an existing Alpine host

Run `setup-alpine` first. The target needs SSH, Python 3, and the Alpine
`main` and `community` repositories enabled. Connect as root or configure
privilege escalation in your inventory. The role leaves repository settings
alone.

```sh
uv run --locked ansible-galaxy collection build --force --output-path dist
uv run --locked ansible-galaxy collection install --force --no-deps dist/afcms-oktomusic-1.0.0.tar.gz
uv run --locked ansible-playbook -i inventory.yml playbooks/kiosk.yml
```

The locked controller environment already includes `community.general`.
When installing the collection outside that environment, omit `--no-deps`
so Galaxy can install that dependency if needed.

## Checks

```sh
uv run --locked ansible-lint
uv run --locked ansible-galaxy collection build --force --output-path dist
uv run --locked python tools/alpine-vm/vm.py test --arch x86_64
uv run --locked python tools/alpine-vm/vm.py test --arch x86
```

CI runs the same commands. Each headless VM test checks that the packages
are absent from the base system, installs and applies the built collection,
verifies the package versions, then reapplies the playbook and requires zero
changes.
