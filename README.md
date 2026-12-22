# Oktomusic Ansible Collection

`afcms.oktomusic.kiosk` boots Alpine Linux into a fullscreen Firefox ESR
session on Wayland. It opens `https://afcms.dev` by default; set `kiosk_url`
to another HTTP or HTTPS URL in your inventory or playbook. The role does
not install the Oktomusic server. Alpine 3.25 is tested on `x86_64` and `x86`.

The kiosk runs as the unprivileged `oktomusic-kiosk` user. Firefox uses the
same profile at `/var/lib/oktomusic-kiosk/firefox` across browser restarts,
role reruns, and reboots. If Firefox exits, the kiosk relaunches it.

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

This caches the verified Alpine 3.25.1 Virtual ISO and runs `setup-alpine`
with the [answer file](tools/alpine-vm/answers) on a fresh virtual disk. It
applies the playbook over SSH, prints the installed package versions, and
reboots the guest into Firefox in the QEMU window. It uses KVM when available
and can fall back to software emulation.

Pass `--arch x86` for the 32-bit guest, or `--port 2223` if local port 2222 is
busy. The launcher prints commands to SSH into the guest or rebuild and
reapply the role and reboot on the same VM disk. Closing the window or
pressing Ctrl+C discards that disk, including the test VM's Firefox profile;
the installer ISO stays cached.

## Apply to an existing Alpine host

Run `setup-alpine` first. The target needs SSH, Python 3, and the Alpine
`main` and `community` repositories enabled. Use disk-backed storage for the
Firefox profile if it should survive a system reboot. Connect as root or
configure privilege escalation in your inventory. The role leaves repository
settings alone.

```sh
uv run --locked ansible-galaxy collection build --force --output-path dist
uv run --locked ansible-galaxy collection install --force --no-deps dist/afcms-oktomusic-1.0.0.tar.gz
uv run --locked ansible-playbook -i inventory.yml playbooks/kiosk.yml -e 'kiosk_url=https://afcms.dev'
```

Reboot the target to start the kiosk or pick up a changed URL. The role
enables the services at boot; it does not reboot the target itself.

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

CI runs the same commands. Each headless VM test starts with a clean guest,
applies the built collection with a local test URL, and checks that a second
apply makes no changes. It then verifies the rendered page after boot and
checks that Firefox still has the page's cookie after a browser restart.
