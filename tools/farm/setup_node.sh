#!/usr/bin/env bash
# Makes this Raspberry Pi a node of the sheep farm: run ON THE PI, as root, from a
# folder holding this file and farm_run.py. Safe to run again.
#
#   sudo ./setup_node.sh "ssh-ed25519 AAAA… kaia-farm"
#
# It installs Debian's flam3 and makes an account (`farm`) with no password and no
# admin rights, whose key can start farm-run and nothing else.
set -euo pipefail

key=${1:?usage: setup_node.sh "<public key>"}
here=$(cd "$(dirname "$0")" && pwd)
[[ $key =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]] || { echo "that isn't an ed25519 public key" >&2; exit 1; }
[ "$(uname -n)" != kaia ] || { echo "this is the desktop, not a Pi" >&2; exit 1; }
[ "$(id -u)" = 0 ] || { echo "run this with sudo" >&2; exit 1; }

command -v flam3-animate >/dev/null || { apt-get update; apt-get install -y flam3-utils; }
id farm >/dev/null 2>&1 || useradd --create-home --shell /bin/sh farm
passwd --lock farm >/dev/null
chmod 700 /home/farm

install -d -m 755 /etc/kaia-farm
install -m 755 -o root -g root "$here/farm_run.py" /usr/local/bin/farm-run
printf 'restrict %s\n' "$key" > /etc/kaia-farm/authorized_keys
chmod 644 /etc/kaia-farm/authorized_keys

# The key is read from a file the account can't write, and starts one program.
cat > /etc/ssh/sshd_config.d/10-kaia-farm.conf <<'CONF'
Match User farm
    AuthorizedKeysFile /etc/kaia-farm/authorized_keys
    AuthenticationMethods publickey
    ForceCommand /usr/local/bin/farm-run
    DisableForwarding yes
    PermitTTY no
    PermitUserRC no
Match all
CONF
sshd -t
systemctl reload ssh

echo '{"do": "hello"}' | runuser -u farm -- /usr/local/bin/farm-run
echo "Ready. Now run tools/farm/check.py on the desktop."
