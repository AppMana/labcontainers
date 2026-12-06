# Ubuntu declared-NIC VM wrapper

The guest is Ubuntu 24.04 running exactly the kernel package pinned in
`kernel.env`, so a lab can boot the kernel its target hosts run. `base.sh`
derives the base disk from a checksummed Ubuntu cloud image: it installs that
`linux-image` and its module packages plus `qemu-guest-agent` and their
dependencies, resolved against the Ubuntu archive snapshot in `kernel.env`,
purges every other kernel, and refuses a disk that would boot anything else.
It needs Docker with network access for the resolve step, `qemu-img`,
`virt-cat`, `virt-customize` and `virt-sparsify`, run with `sudo` on Ubuntu,
whose kernels are not world-readable. To follow a host kernel update, change
`kernel.env`. cloud-images.ubuntu.com prunes old serials; when the one below is
gone, take a current serial and its SHA-256 from that release's `SHA256SUMS`.

The second step packages the disk with the Ubuntu image of a
[vrnetlab](https://github.com/srl-labs/vrnetlab) checkout; run it from that
checkout's root, with its `ubuntu/docker/launch.py` and `common/*.py` copied
into the build context next to the disk.

```sh
release=https://cloud-images.ubuntu.com/releases/noble/release-20261017
curl -fO $release/ubuntu-24.04-server-cloudimg-amd64.img
sudo images/ubuntu-single-nic/base.sh ubuntu-24.04-server-cloudimg-amd64.img \
  04e8f2461a16a44e78a370284471f29616cdd9baf1893df25807b71f985b6c94 /abs/build/noble-qga.qcow2
docker build -f ubuntu/docker/Dockerfile --build-arg IMAGE=noble-qga.qcow2 \
  -t vrnetlab/canonical_ubuntu:noble-qga /abs/build
CGO_ENABLED=0 go build -o images/ubuntu-single-nic/labcontainers-guest ./cmd/labcontainers-guest
docker build --build-context labcontainers-common=images/common -t labcontainers/vm-ubuntu:noble images/ubuntu-single-nic
```

The wrapper has no management NIC. Zero or more Ethernet interfaces are supplied
by the Containerlab topology; commands use QEMU Guest Agent over virtio-serial.
The native `CLAB_INTFS` endpoint count controls NIC count. Endpoints must be
contiguous `eth1` through `ethN`; sparse numbering is rejected because vrnetlab
would otherwise generate undeclared placeholder adapters. `--nics`, if supplied,
must match the topology count. QEMU's implicit NIC is disabled even at zero NICs.
QEMU monitor and serial-console listeners bind only to the wrapper's loopback;
they are not exposed on the simulated data links. QGA uses its Unix socket.
The bundled network policy keeps unmatched topology NICs optional and offline;
tests that need guest networking bind a node-specific cloud-init network config
over `/extra-network.yaml`.

To qualify an explicitly prepared candidate without replacing a shared image:

```sh
LABCONTAINERS_NICS_LIVE_IMAGE=labcontainers/vm-ubuntu:native-nics \
  python -m unittest discover -s python/tests -p test_vm_nics_live.py -v
```

Run from the repository root with the SDK installed and the daemon built. The
test boots zero- and two-NIC VMs, observes guest adapters and IPv4/IPv6 default
routes through QGA, checks the wrapper's actual TCP listener addresses, then
cleans up its sessions. It does not qualify Kubernetes
or the Windows image. The historical directory name remains for compatibility.
