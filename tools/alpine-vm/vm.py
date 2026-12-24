#!/usr/bin/env python3
"""Install and exercise the collection on a disposable Alpine QEMU guest."""

import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urljoin

from kiosk_check import (
    CHECK_COOKIE,
    FIRST_VISIT,
    FIXTURE_URL,
    PAGE_IN_HISTORY,
    PROFILE_ON_DISK,
    PWA_MANIFEST_ID,
    RETURN_VISIT,
    await_page,
)

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[1]
CACHE = ROOT / ".cache" / "alpine-vm"
ALPINE_VERSION = "3.25.1"
ALPINE_BRANCH = f"v{ALPINE_VERSION.rsplit('.', 1)[0]}"
PACKAGES = ("cage", "greetd", "seatd", "wayland-utils")
HOST = "oktomusic-vm"
ARCHITECTURES = ("x86_64", "x86", "aarch64")
ARM_FIRMWARE = Path("/usr/share/AAVMF")
# On runners without KVM, the ARM installer can still be booting after two minutes.
BOOT_TIMEOUT = 300


def run(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def installer_iso(arch):
    name = f"alpine-virt-{ALPINE_VERSION}-{arch}.iso"
    checksums = (TOOLS / "SHA256SUMS").read_text().splitlines()
    expected = {name: digest for digest, name in map(str.split, checksums)}[name]
    iso = CACHE / name
    if not iso.is_file() or checksum(iso) != expected:
        with tempfile.TemporaryDirectory(dir=CACHE) as download_dir:
            download = Path(download_dir) / name
            run(
                "curl",
                "--fail",
                "--location",
                "--retry",
                "3",
                "--max-time",
                "180",
                "--output",
                download,
                f"https://dl-cdn.alpinelinux.org/alpine/{ALPINE_BRANCH}/releases/{arch}/{name}",
            )
            if checksum(download) != expected:
                raise RuntimeError(f"Checksum mismatch: {name}")
            download.replace(iso)
    return iso


@contextmanager
def qemu(state, arch, network, *args, **kwargs):
    if arch == "aarch64":
        kvm_available = platform.machine() == "aarch64" and os.access(
            "/dev/kvm", os.R_OK | os.W_OK
        )
        accel = "kvm:tcg" if kvm_available else "tcg"
        # EDK2 2025.11 can hang at boot with the LPA2 exposed by TCG's max CPU.
        cpu = "max" if kvm_available else "cortex-a76"
        machine = [
            "qemu-system-aarch64",
            "-machine",
            f"virt,accel={accel}",
            "-cpu",
            cpu,
            "-drive",
            f"if=pflash,unit=0,format=raw,readonly=on,file={ARM_FIRMWARE / 'AAVMF_CODE.fd'}",
            "-drive",
            "if=pflash,unit=1,format=raw,file=efi-vars.fd",
        ]
        # Give AAVMF an explicit path to Alpine's fallback EFI loader on the disk.
        disk_args = [
            "-drive",
            "file=alpine.qcow2,if=none,id=system,format=qcow2",
            "-device",
            "virtio-blk-pci,drive=system,bootindex=1",
        ]
    else:
        machine = ["qemu-system-x86_64", "-machine", "accel=kvm:tcg"]
        disk_args = ["-drive", "file=alpine.qcow2,if=virtio,format=qcow2"]
    command = [
        *machine,
        "-m",
        "2048",
        "-smp",
        "2",
        *disk_args,
        "-nic",
        network,
        "-monitor",
        "none",
        *args,
    ]
    with subprocess.Popen(command, cwd=state, **kwargs) as guest:
        try:
            yield guest
        finally:
            if guest.poll() is None:
                guest.terminate()
                try:
                    guest.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    guest.kill()


def await_console(stream, log, token, timeout):
    deadline = time.monotonic() + timeout
    tail = b""
    while select.select([stream], [], [], max(0, deadline - time.monotonic()))[0]:
        chunk = os.read(stream.fileno(), 4096)
        if not chunk:
            break
        log.write(chunk)
        if token in tail + chunk:
            return
        tail = (tail + chunk)[-len(token) :]
        if time.monotonic() >= deadline:
            break
    raise RuntimeError(f"Alpine installer did not emit {token.decode()!r}.")


def installer_boot_args(state, arch, iso):
    if arch == "aarch64":
        # Boot the UEFI installer before the system disk.
        shutil.copyfile(ARM_FIRMWARE / "AAVMF_VARS.fd", state / "efi-vars.fd")
        return (
            "-device",
            "virtio-scsi-pci",
            "-drive",
            f"if=none,id=installer,format=raw,media=cdrom,file={iso}",
            "-device",
            "scsi-cd,drive=installer,bootindex=0",
        )

    kernel = state / "vmlinuz-virt"
    initramfs = state / "initramfs-virt"
    run(
        "xorriso",
        "-osirrox",
        "on",
        "-indev",
        iso,
        "-extract",
        "/boot/vmlinuz-virt",
        kernel,
        "-extract",
        "/boot/initramfs-virt",
        initramfs,
    )
    return (
        "-cdrom",
        iso,
        "-kernel",
        kernel,
        "-initrd",
        initramfs,
        "-append",
        "modules=loop,squashfs,sd-mod,usb-storage quiet console=tty0 console=ttyS0,115200",
    )


def install_alpine(state, arch, iso):
    boot_args = installer_boot_args(state, arch, iso)
    run("qemu-img", "create", "-f", "qcow2", state / "alpine.qcow2", "4G")

    with (
        (state / "installer.log").open("wb") as log,
        qemu(
            state,
            arch,
            "user,model=virtio-net-pci",
            "-display",
            "none",
            "-serial",
            "stdio",
            "-no-reboot",
            *boot_args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        ) as guest,
    ):
        await_console(guest.stdout, log, b"login: ", BOOT_TIMEOUT)
        guest.stdin.write(b"root\n")
        guest.stdin.flush()
        await_console(guest.stdout, log, b":~# ", 30)

        payload = []
        for source, target in (
            ("answers", "oktomusic-answers"),
            ("install.sh", "oktomusic-install"),
        ):
            content = base64.b64encode((TOOLS / source).read_bytes()).decode()
            payload.append(f"echo {content} | base64 -d > /tmp/{target}")
        key = shlex.quote((state / "id_ed25519.pub").read_text().strip())
        payload.append(
            f"ROOTSSHKEY={key} ALPINE_BRANCH={ALPINE_BRANCH} sh /tmp/oktomusic-install"
        )
        command = " && ".join(payload)
        guest.stdin.write(
            (
                f"if {command}; then echo OKTOMUSIC_INSTALL_DONE; "
                "else echo OKTOMUSIC_INSTALL_FAILED; fi; poweroff\n"
            ).encode()
        )
        guest.stdin.flush()
        await_console(guest.stdout, log, b"\r\nOKTOMUSIC_INSTALL_DONE\r\n", 300)
        if guest.wait(timeout=45) != 0:
            raise RuntimeError("The installer VM exited unsuccessfully.")


def prepare_ssh(state, port, browser, *, kiosk_url):
    key = state / "id_ed25519"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    config = state / "ssh_config"
    config.write_text(
        f"Host {HOST}\n"
        f"    HostName 127.0.0.1\n"
        f"    Port {port}\n"
        "    User root\n"
        f'    IdentityFile "{key}"\n'
        f'    UserKnownHostsFile "{state / "known_hosts"}"\n'
        "    IdentitiesOnly yes\n"
        "    StrictHostKeyChecking accept-new\n"
        "    BatchMode yes\n"
        "    ConnectTimeout 3\n"
    )
    guest_vars = {
        "ansible_user": "root",
        "ansible_become": False,
        # Ansible includes the inventory port in its SSH multiplexing socket path.
        "ansible_port": port,
        "ansible_python_interpreter": "/usr/bin/python3",
        "ansible_ssh_common_args": shlex.join(["-F", str(config)]),
        "kiosk_browser": browser,
    }
    if kiosk_url is not None:
        guest_vars["kiosk_url"] = kiosk_url
    inventory = {"all": {"hosts": {HOST: guest_vars}}}
    (state / "inventory.json").write_text(json.dumps(inventory))


def ssh(state, *args, **kwargs):
    return subprocess.run(("ssh", "-F", state / "ssh_config", HOST, *args), **kwargs)


def install_kiosk_fixture(state):
    ssh(
        state,
        "cat > /root/oktomusic-fixture.py",
        input=(TOOLS / "kiosk_check.py").read_bytes(),
        check=True,
    )
    ssh(
        state,
        "cat > /etc/init.d/oktomusic-fixture && "
        "chmod 0755 /etc/init.d/oktomusic-fixture && rc-update add oktomusic-fixture default",
        input=(
            "#!/sbin/openrc-run\n"
            "command=/usr/bin/python3\n"
            "command_args=/root/oktomusic-fixture.py\n"
            "command_background=true\n"
            "pidfile=/run/oktomusic-fixture.pid\n"
            "depend() { before greetd; }\n"
        ),
        text=True,
        check=True,
    )


def await_ssh(state, guest):
    deadline = time.monotonic() + BOOT_TIMEOUT
    while guest.poll() is None and time.monotonic() < deadline:
        probe = ssh(state, "true", capture_output=True, text=True, timeout=8)
        if probe.returncode == 0:
            return
        time.sleep(2)
    raise RuntimeError("Could not connect to the installed Alpine guest over SSH.")


def apply(state, *, test=False):
    # Install the artifact rather than adding source directories to Ansible's path.
    with tempfile.TemporaryDirectory(dir=CACHE) as build_dir:
        build = Path(build_dir)
        env = os.environ | {
            "ANSIBLE_COLLECTIONS_PATH": str(build / "collections"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_NOCOWS": "1",
            "ANSIBLE_STDOUT_CALLBACK": "default",
        }
        run(
            "ansible-galaxy",
            "collection",
            "build",
            "--output-path",
            build,
            cwd=ROOT,
            env=env,
        )
        (release,) = build.glob("afcms-oktomusic-*.tar.gz")
        run("ansible-galaxy", "collection", "install", "--no-deps", release, env=env)
        play = (
            "ansible-playbook",
            "-i",
            state / "inventory.json",
            ROOT / "playbooks/kiosk.yml",
        )
        run(*play, env=env)
        ssh(state, "apk", "info", "--exists", *PACKAGES, check=True)
        print("Installed kiosk package versions:", flush=True)
        ssh(state, "apk", "list", "--installed", *PACKAGES, check=True)

        if test:
            rerun = subprocess.run(play, env=env, stdout=subprocess.PIPE, text=True)
            print(rerun.stdout, end="", flush=True)
            rerun.check_returncode()
            if not re.search(
                rf"^{HOST}\s+: ok=\d+\s+changed=0\s", rerun.stdout, re.MULTILINE
            ):
                raise RuntimeError("Reapplying the role did not report zero changes.")

        print("Rebooting the guest into the kiosk...", flush=True)
        run(
            "ansible",
            "-i",
            state / "inventory.json",
            HOST,
            "-m",
            "ansible.builtin.reboot",
            "-a",
            f"reboot_command=/sbin/reboot reboot_timeout={BOOT_TIMEOUT}",
            env=env,
        )


def verify_kiosk(state, guest, browser, *, use_fixture, expect_pwa):
    try:
        if not use_fixture:
            ssh(
                state,
                "/usr/bin/python3",
                "-",
                browser,
                input=PAGE_IN_HISTORY,
                text=True,
                timeout=135,
                check=True,
            )
            print("Verified a web page load in the kiosk browser profile.", flush=True)
            return

        await_page(state, guest, FIRST_VISIT)
        # Wait for the manifest-based install and cookie write before restarting.
        ssh(
            state,
            "/usr/bin/python3",
            "-",
            browser,
            urljoin(FIXTURE_URL, PWA_MANIFEST_ID),
            str(expect_pwa).lower(),
            input=PROFILE_ON_DISK,
            text=True,
            timeout=75,
            check=True,
        )
        if expect_pwa:
            print("Verified the managed PWA install in the kiosk profile.", flush=True)
        print("Verified the fullscreen kiosk. Restarting the session...", flush=True)
        ssh(state, "touch", CHECK_COOKIE, check=True)
        ssh(
            state,
            'pkill -TERM -u "$(id -u oktomusic-kiosk)" -x cage',
            check=True,
        )
        await_page(state, guest, RETURN_VISIT)
        print(
            "Verified the fullscreen page and persistent browser cookie after restart.",
            flush=True,
        )
    except RuntimeError, subprocess.SubprocessError:
        ssh(state, "tail -n 40 /var/lib/oktomusic-kiosk/session.log", timeout=10)
        raise


def boot(arch, port, browser, *, test, kiosk_url):
    iso = installer_iso(arch)
    use_fixture = test and kiosk_url is None
    with tempfile.TemporaryDirectory(prefix=f"{arch}-", dir=CACHE) as guest_dir:
        state = Path(guest_dir)
        try:
            prepare_ssh(
                state, port, browser, kiosk_url=FIXTURE_URL if use_fixture else kiosk_url
            )
            print(
                f"Installing Alpine {ALPINE_VERSION} ({arch}) with setup-alpine...",
                flush=True,
            )
            install_alpine(state, arch, iso)
            print("Booting the installed Alpine guest...", flush=True)
            if arch == "aarch64":
                # The PCI framebuffer avoids partial updates from the software-rendered virtio GPU.
                display_devices = (
                    "-device",
                    "bochs-display,xres=1600,yres=900",
                    "-device",
                    "virtio-keyboard-pci",
                    "-device",
                    "virtio-tablet-pci",
                )
            else:
                # With virtio-vga, GTK's small boot window overrides the preferred mode.
                display_devices = ("-device", "VGA,xres=1600,yres=900")
            with qemu(
                state,
                arch,
                f"user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:{port}-:22",
                "-display",
                "none" if test else "gtk",
                *display_devices,
                "-serial",
                "file:guest.log",
                *(("-qmp", "unix:qmp.sock,server=on,wait=off") if test else ()),
            ) as guest:
                await_ssh(state, guest)
                guest_arch = ssh(
                    state,
                    "apk --print-arch",
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                if guest_arch != arch:
                    raise RuntimeError(f"Expected {arch}, booted {guest_arch}.")
                ssh(state, "apk add --no-cache python3", check=True)
                if test:
                    for package in PACKAGES:
                        result = ssh(
                            state,
                            "apk",
                            "info",
                            "--exists",
                            package,
                            capture_output=True,
                        )
                        if result.returncode != 1:
                            raise RuntimeError(
                                f"Expected {package} to be absent on the base guest."
                            )
                if use_fixture:
                    install_kiosk_fixture(state)
                apply(state, test=test)
                if test:
                    verify_kiosk(
                        state, guest, browser, use_fixture=use_fixture, expect_pwa=arch != "x86"
                    )
                else:
                    print(
                        f"SSH: {shlex.join(['ssh', '-F', str(state / 'ssh_config'), HOST])}"
                    )
                    print(
                        f"Reapply: {shlex.join(['uv', 'run', '--locked', 'python', str(TOOLS / 'vm.py'), 'apply', guest_dir])}",
                        flush=True,
                    )
                    if guest.wait() != 0:
                        raise RuntimeError("The Alpine VM exited unsuccessfully.")
        except RuntimeError, subprocess.SubprocessError:
            for name in ("installer.log", "guest.log"):
                log = state / name
                if log.exists():
                    print(f"--- {name} (tail) ---", file=sys.stderr)
                    print(log.read_text(errors="replace")[-5000:], file=sys.stderr)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    default_arch = "aarch64" if platform.machine() == "aarch64" else "x86_64"
    for action, help_text in (
        ("start", "Install a VM, apply the role and show the kiosk after reboot"),
        ("test", "Verify kiosk boot headlessly (uses a test fixture by default)"),
    ):
        command = commands.add_parser(action, help=help_text)
        command.add_argument(
            "--arch",
            choices=ARCHITECTURES,
            default=default_arch,
            help="Alpine guest architecture (aarch64 on ARM64 hosts, x86_64 otherwise)",
        )
        command.add_argument(
            "--browser",
            choices=("thorium", "chromium"),
            default="thorium",
            help="Kiosk browser (default: thorium; chromium requires aarch64 or x86_64)",
        )
        command.add_argument(
            "--port", type=int, default=2222, help="Local SSH port (default: 2222)"
        )
        command.add_argument(
            "--kiosk-url",
            metavar="URL",
            help="Open an HTTP(S) URL instead of the role default (start) or the test fixture (test)",
        )
    commands.add_parser(
        "apply", help="Reapply the role and reboot a running VM"
    ).add_argument("guest_dir", type=Path)
    args = parser.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    try:
        if args.action == "apply":
            apply(args.guest_dir.resolve())
        else:
            if not 1024 <= args.port <= 65535:
                parser.error("--port must be between 1024 and 65535")
            if args.browser == "chromium" and args.arch == "x86":
                parser.error("--browser chromium requires --arch aarch64 or x86_64")
            if args.kiosk_url is not None and not re.fullmatch(
                r"https?://[^/\s?#]+[^\s]*", args.kiosk_url
            ):
                parser.error("--kiosk-url must be an HTTP or HTTPS URL without whitespace")
            boot(
                args.arch,
                args.port,
                args.browser,
                test=args.action == "test",
                kiosk_url=args.kiosk_url,
            )
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
