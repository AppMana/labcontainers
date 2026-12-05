# Windows Server test images

One pipeline builds every Windows Server release listed in `versions.json`.
Adding a release means adding an entry there: its evaluation ISO link, size,
SHA256, the `install.wim` image to install, and the virtio-win driver
directory. The Packer template, answer files, provisioning scripts and
Dockerfiles are shared.

Images are built locally from Microsoft's evaluation media. The repository does
not redistribute Windows. Packer installs current updates, signed virtio
drivers, QEMU Guest Agent, and build-time WinRM, then generalizes and compacts
the qcow2. Labcontainers creates a disposable copy-on-write overlay per VM.

```sh
make build
python3 -I images/windows-server/build.py build 2025       # or 2022
python3 -I images/windows-server/build.py qualify 2022 2025 # build, then boot each
```

`build` prints the tag, image ID and Windows build as JSON. The default tag is
`labcontainers/windows-server-<release>:<CurrentBuild>.<UBR>-<revision>`, for
example `labcontainers/windows-server-2025:26100.32522-0123456789ab`. Labels
record the release, build, ISO SHA256, virtio-win version and source revision.
`qualify` runs `TestLiveWindows` against each new image, checks that the
guest reports the build Packer recorded, and logs its filter driver versions.
`make windows-images` does both releases.

## Media and verification

Media is cached under `$LABCONTAINERS_CACHE` (default
`~/.cache/labcontainers`). `build.py media <release>` downloads the ISO over
HTTPS from the Evaluation Center link, or copies an existing file given with
`--from`, and accepts it only if all of these hold:

- its size and SHA256 match `versions.json`. Microsoft publishes no hash for
  evaluation ISOs, so the pinned SHA256 is third-party-derived: it is
  independently published by rgl/windows-vagrant (commit cited in
  `versions.json`) and was reproduced by downloading from Microsoft;
- the selected `install.wim` image has the pinned name and version, so the
  unattend file installs the intended edition;
- `setup.exe`, `bootmgr.efi`, `efi/boot/bootx64.efi`, and `ntoskrnl.exe`,
  `winload.efi`, `ci.dll` and the servicing stack's `TrustedInstaller.exe` from
  that image carry valid Authenticode signatures chaining to Microsoft Root
  Certificate Authority 2010 or 2011, pinned by SHA256. Each signature is
  checked at its RFC 3161 timestamp, with revocation checked against the CRLs
  the certificates name. Unsigned or untimestamped files fail.

The checks run in `media/`, a pinned Debian toolbox with `osslsigncode`,
`7zip` and `wimtools`, so the host needs only Docker for them. The result is
recorded next to the ISO and reused until the pin or the toolbox changes.
virtio-win is pinned by a locally computed SHA256 because its publisher lists
only RPM checksums; Windows verifies each driver's signature when `pnputil`
installs it.

The build password comes from `LABCONTAINERS_WINDOWS_PASSWORD`. Without it a
random password is generated once and kept in the cache with mode 0600. Runtime
control uses QGA, not the password.

## Runtime

New images use UTC, matching QEMU's default UTC RTC. An older image configured
for Pacific local hardware time booted seven hours ahead in an isolated live
test, despite having the correct Windows kernel. Changing the runtime wrapper
does not repair that guest setting: rebuild the image or explicitly set its
time zone and synchronize its clock through QGA before starting Kubernetes.
Do not add an NTP/management network to hide the clock mismatch.

The design follows the useful parts of Google's image pipeline: bake drivers
and guest control into a generalized base, keep instance identity and test
configuration in first-boot bootstrap, and use an out-of-band guest agent for
lifecycle and diagnostics.

The runtime VM has no implicit management NIC. QGA travels over virtio-serial;
all Ethernet adapters are created from topology links. Labcontainers data disks
are attached as VirtIO block devices and remain independent of the disposable
OS overlay, so disk-persistence and machine-replacement tests use the same API
as Linux VMs.

NIC count comes from Containerlab's native `CLAB_INTFS`, including zero. Use
contiguous `eth1` through `ethN` endpoints; sparse numbering is rejected rather
than letting vrnetlab add placeholder adapters. Optional `--nics` must match
that count. QEMU's default NIC is explicitly disabled.
Monitor and serial-console listeners bind only to wrapper loopback, not the
simulated data endpoints. QGA uses the serial channel and a wrapper Unix socket.

To update only the launcher/control layer of an existing prepared image, build
from an explicit base without rerunning Packer (commands from repository root):

```sh
CGO_ENABLED=0 go build -o images/windows-server/labcontainers-guest ./cmd/labcontainers-guest
docker build -f images/windows-server/Dockerfile.runtime \
  --build-context labcontainers-common=images/common \
  --build-arg BASE_IMAGE=YOUR_PREPARED_WINDOWS_IMAGE \
  -t labcontainers/windows-server-2025:native-nics images/windows-server
LABCONTAINERS_WINDOWS_NICS_LIVE_IMAGE=labcontainers/windows-server-2025:native-nics \
  python -m unittest discover -s python/tests -p test_vm_nics_live.py -v
```

Use a separate candidate tag and record the base image's immutable identity.
`Dockerfile.runtime` intentionally has no default base image; it does not patch
the Windows kernel or installed guest software. The opt-in test observes
hardware adapters and both address families' default routes through QGA with
zero and two declared NICs, and verifies actual wrapper TCP listener addresses.
This is VM isolation qualification, not proof of
working Calico or Kubernetes pod networking.

Project-specific layers remain in their owning repositories. Pass their
PowerShell entry points through Packer's `provisioning_scripts` variable to bake
Kubernetes, Calico, storage, or cloud-provider prerequisites after the shared
VirtIO/QGA layer. This keeps the generic image reusable without copying
provisioning logic back into Labcontainers.
