#!/bin/sh
# Derive the Ubuntu VM base disk from an Ubuntu 24.04 cloud image.
#
# usage: base.sh INPUT.img INPUT_SHA256 OUTPUT.qcow2
#
# The guest boots exactly the kernel package named in kernel.env, with its
# matching module packages and nothing else from the linux-* family, plus
# qemu-guest-agent and their dependencies. apt resolves the packages the image
# lacks in an Ubuntu container that carries the image's own dpkg status,
# against the archive snapshot named in kernel.env (fetched over HTTPS, hence
# the container's own ca-certificates), so every dependency comes
# from signed indexes at a fixed point in time; the disk is then customized
# without network.
set -eu

if [ "$#" -ne 3 ]; then
  echo "usage: $0 INPUT.img INPUT_SHA256 OUTPUT.qcow2" >&2
  exit 2
fi
input=$(realpath -- "$1")
expected=$2
output=$(realpath -m -- "$3")
. "$(dirname -- "$0")/kernel.env"
resolver=ubuntu@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
printf '%s  %s\n' "$expected" "$input" | sha256sum -c -
test ! -e "$output" || { echo "$output exists" >&2; exit 2; }

work=$(mktemp -d "$(dirname -- "$output")/base.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
trap 'exit 1' HUP INT TERM
qemu-img convert -O qcow2 "$input" "$work/disk.qcow2"
mkdir "$work/debs"
virt-cat -a "$work/disk.qcow2" /var/lib/dpkg/status >"$work/status"

install="linux-image-$KERNEL_ABI=$KERNEL_VERSION linux-modules-$KERNEL_ABI=$KERNEL_VERSION qemu-guest-agent"
docker run --rm --platform linux/amd64 --mount "type=bind,src=$work,dst=/w" "$resolver" sh -euc "
  apt-get update -o APT::Update::Error-Mode=any
  apt-get install -y --no-install-recommends ca-certificates
  cp /w/status /var/lib/dpkg/status
  apt-get update --snapshot $ARCHIVE_SNAPSHOT -o APT::Update::Error-Mode=any
  apt-get install -y --download-only --no-install-recommends --snapshot $ARCHIVE_SNAPSHOT -o Dir::Cache::archives=/w/debs $install
  chown -R ${SUDO_UID:-$(id -u)}:${SUDO_GID:-$(id -g)} /w/debs"
ls "$work/debs"/*.deb

# Every kernel-family package dpkg knows in any state but not-installed,
# except the ones kernel.env names.
others="dpkg-query -W -f '\${db:Status-Abbrev} \${Package}\n' | awk '\$1 !~ /^.n/ && \$2 ~ /^linux-(image|modules|main-modules|headers|tools|cloud-tools|virtual|generic|signed|kvm)/ {print \$2}' | { grep -vx -e linux-image-$KERNEL_ABI -e linux-modules-$KERNEL_ABI -e 'linux-main-modules-.*-$KERNEL_ABI' || true; }"
installed="dpkg-query -W -f '\${db:Status-Abbrev} \${Package} \${Version}\n'"

virt-customize --no-network -a "$work/disk.qcow2" \
  --copy-in "$work/debs:/var/tmp" \
  --run-command 'DEBIAN_FRONTEND=noninteractive dpkg -i /var/tmp/debs/*.deb' \
  --run-command "DEBIAN_FRONTEND=noninteractive apt-get -y purge \$($others)" \
  --run-command 'rm -rf /var/tmp/debs /var/lib/apt/lists/* /var/cache/apt/*.bin' \
  --run-command "test -z \"\$($others)\"" \
  --run-command "test \"\$(ls /lib/modules)\" = $KERNEL_ABI" \
  --run-command "test \"\$(ls /boot/vmlinuz-*)\" = /boot/vmlinuz-$KERNEL_ABI" \
  --run-command "test \"\$(grep -o 'vmlinuz-[^ ]*' /boot/grub/grub.cfg | sort -u)\" = vmlinuz-$KERNEL_ABI" \
  --run-command "$installed linux-image-$KERNEL_ABI linux-modules-$KERNEL_ABI | awk '\$1 != \"ii\" || \$3 != \"$KERNEL_VERSION\" {exit 1}'" \
  --run-command "$installed 'linux-main-modules-*-$KERNEL_ABI' | awk '\$1 != \"ii\" || \$3 != \"$KERNEL_VERSION\" {exit 1}'" \
  --run-command "$installed qemu-guest-agent btrfs-progs xfsprogs | awk '\$1 != \"ii\" {exit 1}'"

virt-sparsify --compress "$work/disk.qcow2" "$output"
qemu-img check "$output"
sha256sum "$output"
