#!/usr/bin/env bash
# Makes this Raspberry Pi Kaia's: run ON THE PI, as root, from a folder holding
# this file and lab_run.py. Safe to run again.
#
#   sudo ./setup_node.sh "ssh-ed25519 AAAA… kaia-lab" [level]
#
# Her account (`kaia`) has no password and no admin rights. Her key can start
# lab-run and nothing else, the account can open no network connection, and what
# it leaves running ends with the session. The level (0 looking, 1 making) is in
# /etc/kaia-lab/level, which only root can write.
set -euo pipefail

key=${1:?usage: setup_node.sh "<public key>" [level]}
level=${2:-0}
here=$(cd "$(dirname "$0")" && pwd)
[[ $key =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]] || { echo "that isn't an ed25519 public key" >&2; exit 1; }
[[ $level =~ ^[01]$ ]] || { echo "the level is 0 or 1" >&2; exit 1; }
[ "$(hostname)" != kaia ] || { echo "this is the desktop, not a Pi" >&2; exit 1; }
[ "$(id -u)" = 0 ] || { echo "run this with sudo" >&2; exit 1; }

command -v nft >/dev/null || apt-get install -y nftables
id kaia >/dev/null 2>&1 || useradd --create-home --shell /bin/sh kaia
passwd --lock kaia >/dev/null
chmod 700 /home/kaia
uid=$(id -u kaia)

install -d -m 755 /etc/kaia-lab
install -m 755 -o root -g root "$here/lab_run.py" /usr/local/bin/lab-run
echo "$level" > /etc/kaia-lab/level
printf 'restrict %s\n' "$key" > /etc/kaia-lab/authorized_keys
chmod 644 /etc/kaia-lab/level /etc/kaia-lab/authorized_keys

# Her key is read from a file she can't write, and starts one program.
cat > /etc/ssh/sshd_config.d/10-kaia-lab.conf <<'CONF'
Match User kaia
    AuthorizedKeysFile /etc/kaia-lab/authorized_keys
    AuthenticationMethods publickey
    ForceCommand /usr/local/bin/lab-run
    DisableForwarding yes
    PermitTTY no
    PermitUserRC no
Match all
CONF
sshd -t
systemctl reload ssh

# No network for her account: only the answers to the desktop's own connection.
cat > /etc/kaia-lab/net.nft <<CONF
table inet kaia_lab
delete table inet kaia_lab
table inet kaia_lab {
    chain out {
        type filter hook output priority filter; policy accept;
        meta skuid $uid oifname != "lo" ct state new reject
    }
}
CONF
cat > /etc/systemd/system/kaia-lab-net.service <<'CONF'
[Unit]
Description=Kaia's lab: her account opens no network connection
Before=network-pre.target ssh.service
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/kaia-lab/net.nft

[Install]
WantedBy=multi-user.target
RequiredBy=ssh.service
CONF

# A ceiling for everything she runs at once, and nothing left behind.
install -d "/etc/systemd/system/user-$uid.slice.d" /etc/systemd/logind.conf.d
printf '[Slice]\nCPUQuota=200%%\nTasksMax=64\nMemoryMax=450M\n' > "/etc/systemd/system/user-$uid.slice.d/kaia-lab.conf"
printf '[Login]\nKillUserProcesses=yes\nKillOnlyUsers=kaia\n' > /etc/systemd/logind.conf.d/kaia-lab.conf
for f in /etc/cron.deny /etc/at.deny; do grep -qx kaia "$f" 2>/dev/null || echo kaia >> "$f"; done
systemctl daemon-reload
systemctl enable --quiet kaia-lab-net.service
systemctl restart kaia-lab-net.service

echo "Ready: level $level. Reboot once so every limit is in place."
grep -qw memory /sys/fs/cgroup/cgroup.controllers 2>/dev/null ||
    echo "Memory is capped per program only: add cgroup_enable=memory to /boot/firmware/cmdline.txt to cap the account."
