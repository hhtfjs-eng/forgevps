"""OS-specific SSH provisioning inside containers.

Package manager and service handling are specialised per image family:
debian (apt), alpine (apk), rhel (dnf/yum), suse (zypper).
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


class SSHError(RuntimeError):
    """Raised when SSH could not be provisioned or verified."""


FAMILY_COMMANDS = {
    "debian": {
        "install": (
            "export DEBIAN_FRONTEND=noninteractive; "
            "apt-get update -qq && apt-get install -y -qq openssh-server"
        ),
        "restart": "service ssh restart || systemctl restart ssh",
        "client": "apt-get install -y -qq openssh-client",
    },
    "alpine": {
        "install": "apk add --no-cache openssh",
        "restart": "rc-service sshd restart || service sshd restart",
        "client": "apk add --no-cache openssh-client",
    },
    "rhel": {
        "install": "(dnf install -y openssh-server 2>/dev/null || yum install -y openssh-server)",
        "restart": "systemctl enable sshd >/dev/null 2>&1; systemctl restart sshd",
        "client": "(dnf install -y openssh-clients 2>/dev/null || yum install -y openssh-clients)",
    },
    "suse": {
        "install": "zypper -n in openssh",
        "restart": "systemctl restart sshd",
        "client": "zypper -n in openssh",
    },
}

SSHD_CONFIG_SCRIPT = (
    "mkdir -p /run/sshd /var/run/sshd; "
    "if grep -qE '^#?[[:space:]]*PermitRootLogin' /etc/ssh/sshd_config; then "
    "sed -i 's/^#?[[:space:]]*PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config; "
    "else echo 'PermitRootLogin yes' >> /etc/ssh/sshd_config; fi; "
    "if grep -qE '^#?[[:space:]]*PasswordAuthentication' /etc/ssh/sshd_config; then "
    "sed -i 's/^#?[[:space:]]*PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config; "
    "else echo 'PasswordAuthentication yes' >> /etc/ssh/sshd_config; fi"
)


async def provision_ssh(backend, container_name: str, family: str, root_password: str) -> bool:
    """Install, configure and verify sshd. Returns True only when verified."""
    cmds = FAMILY_COMMANDS.get(family)
    if cmds is None:
        raise SSHError(f"Unsupported OS family {family!r} for SSH provisioning.")

    await backend.exec(container_name, cmds["install"], timeout=300)
    await backend.exec(container_name, SSHD_CONFIG_SCRIPT, timeout=30)
    await backend.exec(
        container_name, f"echo 'root:{root_password}' | chpasswd", timeout=30
    )
    await backend.exec(container_name, cmds["restart"], timeout=60)

    # Real verification: an sshd process must be alive after the restart.
    rc, out, err = await backend.exec(
        container_name,
        "pgrep -x sshd >/dev/null 2>&1 || pgrep -f 'sshd' >/dev/null 2>&1",
        timeout=15,
        check=False,
    )
    if rc != 0:
        raise SSHError(
            f"sshd is not running after setup (rc={rc}): {(err or out).strip()[:300]}"
        )
    log.info("SSH provisioned and verified in %s", container_name)
    return True


async def restart_sshd(backend, container_name: str, family: str) -> bool:
    cmds = FAMILY_COMMANDS.get(family)
    if cmds is None:
        raise SSHError(f"Unsupported OS family {family!r}.")
    await backend.exec(container_name, cmds["restart"], timeout=60)
    rc, _, _ = await backend.exec(
        container_name, "pgrep -x sshd >/dev/null 2>&1 || pgrep -f 'sshd' >/dev/null 2>&1",
        timeout=15, check=False,
    )
    return rc == 0
