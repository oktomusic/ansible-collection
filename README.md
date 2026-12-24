# Oktomusic Ansible Collection

`afcms.oktomusic.kiosk` boots Alpine Linux 3.25 on `x86_64`, `x86`, and
`aarch64` into a fullscreen Wayland kiosk. It opens `https://afcms.dev` by
default; set `kiosk_url` to another HTTP or HTTPS URL. The role does not
install the Oktomusic server.

The default, `kiosk_browser: thorium`, installs the standalone ZIP from
[Thorium M159.0.8154.74](https://github.com/gz83/thorium/releases/tag/M159.0.8154.74)
and checks its SHA-256 digest. It selects the SSE3 build for `x86_64`, the
i386 build for `x86`, and the arm64 build for `aarch64`. Thorium needs glibc,
so the role installs a minimal Debian 12 userspace from signed packages and
runs the browser inside it with Bubblewrap and the Chromium sandbox enabled.
Alpine remains the host OS; its kernel must support unprivileged user
namespaces. On `x86_64` or `aarch64`, set `kiosk_browser: chromium` to install
Chromium from Alpine's `community` repository instead, with no separate
userspace.

The kiosk runs as the unprivileged `oktomusic-kiosk` user. Thorium and
Chromium have separate persistent profiles at `/var/lib/oktomusic-kiosk/thorium`
and `/var/lib/oktomusic-kiosk/chromium`. The kiosk relaunches the browser if it
exits and reuses its profile. Existing Firefox profiles are left intact;
cookies and sign-in state are not migrated between browsers.

## Try it in a VM

On an x86-64 or ARM64 Linux desktop, install the host dependencies for your
distribution.

**Fedora:**

```sh
sudo dnf install uv qemu-system-x86-core qemu-ui-gtk qemu-img xorriso openssh-clients /usr/bin/curl
```

For `aarch64` guests, replace `qemu-system-x86-core xorriso` with
`qemu-system-aarch64-core edk2-aarch64`.

**Debian or Ubuntu:** Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run:

```sh
sudo apt install qemu-system-x86 qemu-system-gui qemu-utils xorriso curl openssh-client
```

For `aarch64` guests, replace `qemu-system-x86 xorriso` with
`qemu-system-arm qemu-efi-aarch64`.

From the checkout:

```sh
uv run --locked python tools/alpine-vm/vm.py start
```

This caches the verified Alpine 3.25.1 Virtual ISO and runs `setup-alpine`
with the [answer file](tools/alpine-vm/answers) on a fresh virtual disk. It
applies the playbook over SSH, prints the installed package versions, and
reboots the guest into the kiosk in the QEMU window at 1600×900. It uses KVM
for compatible guests when available and otherwise uses software emulation.

The guest defaults to `aarch64` on ARM64 hosts and `x86_64` on x86 hosts.
Pass `--arch aarch64` to emulate ARM64 on x86, `--arch x86` for a 32-bit
guest, `--browser chromium` on either 64-bit guest, or `--port 2223` if local
port 2222 is busy.
Pass `--kiosk-url 'https://music.example.org/'` to open a specific page. A
server running on the VM host can be reached from inside the guest at
`10.0.2.2`; `localhost` refers to the guest itself.
The launcher prints commands to SSH into the guest or reapply the role and
reboot on the same disk with the chosen URL. Closing the window or pressing
Ctrl+C discards that disk and its browser profile; the installer ISO stays cached.

## Apply to an existing Alpine host

Run `setup-alpine` first. The target needs SSH, Python 3, and the Alpine
`main` and `community` repositories enabled. Use disk-backed storage for the
browser profile if it should survive a system reboot. Connect as root or
configure privilege escalation in your inventory. The role leaves repository
settings alone.

```sh
uv run --locked ansible-galaxy collection build --force --output-path dist
uv run --locked ansible-galaxy collection install --force --no-deps dist/afcms-oktomusic-1.0.0.tar.gz
uv run --locked ansible-playbook -i inventory.yml playbooks/kiosk.yml -e 'kiosk_url=https://afcms.dev'
```

To use Alpine's Chromium on an `x86_64` or `aarch64` target, add
`-e kiosk_browser=chromium` or set it in inventory. Reboot the target to start
the kiosk or pick up a changed browser or URL. The role does not reboot the
target itself.

On `x86_64` and `aarch64`, the browser uses the same `kiosk_url` for fullscreen
display and managed PWA installation. The page must provide an installable
manifest. Installation is enabled for HTTPS and for HTTP on `localhost`,
`127.0.0.1`, or `[::1]`; other HTTP URLs are display-only. The kiosk opens the
page fullscreen while installation is pending.
On 32-bit `x86`, the pinned Thorium build cannot lock its web-app database,
so the kiosk opens the URL without installing it.
See [PWA provisioning](docs/chromium-pwa-provisioning.md) for how to verify the
installed app.

The locked controller environment already includes `community.general`.
When installing the collection outside that environment, omit `--no-deps`
so Galaxy can install that dependency if needed.

## Checks

```sh
uv run --locked ansible-lint
uv run --locked ansible-galaxy collection build --force --output-path dist
uv run --locked python tools/alpine-vm/vm.py test --arch x86_64
uv run --locked python tools/alpine-vm/vm.py test --arch x86
uv run --locked python tools/alpine-vm/vm.py test --arch x86_64 --browser chromium
uv run --locked python tools/alpine-vm/vm.py test --arch aarch64
uv run --locked python tools/alpine-vm/vm.py test --arch aarch64 --browser chromium
```

CI runs the same commands. By default, each headless VM test starts with a clean
guest, applies the built collection with a local test URL, and checks that a second
apply makes no changes. It then verifies the rendered page and, on 64-bit
guests, a manifest-based PWA install in the kiosk profile. It also checks
that the browser still has the page's cookie after a kiosk restart.

For a headless smoke test against your own page, run:

```sh
uv run --locked python tools/alpine-vm/vm.py test --kiosk-url 'https://music.example.org/'
```

With a custom URL the test still checks that the role can be reapplied without
changes, then checks that the kiosk browser records a successful page load
(redirects are allowed). The fullscreen, PWA installation, and cookie checks
require the default fixture.
