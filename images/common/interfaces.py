"""Containerlab endpoint accounting without vrnetlab's management-NIC default."""

import os
from pathlib import Path
import signal
import sys
import time


def select_base_qcow2(entries):
    """Select the single immutable base qcow2, ignoring runtime overlays."""
    bases = [
        name for name in entries
        if name.endswith(".qcow2") and not name.endswith("-overlay.qcow2")
    ]
    if len(bases) != 1:
        raise ValueError(f"expected exactly one base qcow2, found {sorted(bases)}")
    return "/" + bases[0]


def tune_qemu_drives(vm):
    """Use page-cache writeback without host fsync stalls on ephemeral VM drives."""
    updated = list(vm.qemu_args)
    for index, arg in enumerate(updated[:-1]):
        if arg != "-drive":
            continue
        spec = updated[index + 1]
        parts = spec.split(",")
        if any(p.startswith("readonly=") or p == "media=cdrom" or p.startswith("cache=") for p in parts):
            continue
        if not any(p.startswith("aio=") for p in parts):
            parts.append("aio=threads")
        parts.append("cache=unsafe")
        updated[index + 1] = ",".join(parts)
    vm.qemu_args = updated


def install_clean_shutdown(vr):
    """Terminate QEMU cleanly on SIGTERM/SIGINT so qcow2 metadata flushes immediately."""
    def _shutdown(_signum, _frame):
        for vm in getattr(vr, "vms", ()):
            try:
                vm.stop()
            except Exception:
                pass
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)


def isolate_control_listeners(vm):
    """Keep vrnetlab's existing console clients on wrapper loopback only.

    Preserve the upstream command syntax and ports; do not expose QEMU control
    on any simulated endpoint. Fail closed if an upstream change prevents us
    from locating either known TCP control socket.
    """
    arguments = list(vm.qemu_args)
    for identity in ("monitor0", "serial0"):
        matches = [i for i, arg in enumerate(arguments) if f",id={identity}," in arg]
        if len(matches) != 1:
            raise ValueError(f"cannot isolate native QEMU {identity} listener")
        index = matches[0]
        fields = arguments[index].split(",")
        hosts = [i for i, field in enumerate(fields) if field.startswith("host=")]
        if len(hosts) != 1:
            raise ValueError(f"native QEMU {identity} has no unique bind address")
        fields[hosts[0]] = "host=127.0.0.1"
        arguments[index] = ",".join(fields)
    vm.qemu_args = arguments


def declared_nics(requested=None):
    """Use Containerlab's native endpoint count, never an inferred mgmt NIC."""
    count = int(os.environ.get("CLAB_INTFS", "0"))
    if count < 0 or (requested is not None and requested != count):
        raise ValueError("--nics must match the native CLAB_INTFS endpoint count")
    return count


def wait_for_interfaces(vm, root=Path("/sys/class/net"), timeout=120):
    """Wait for exactly eth1..ethN before upstream gen_nics runs.

    Sparse indices would cause vrnetlab to create socket-backed placeholder
    NICs. Reject those rather than introduce undeclared guest adapters.
    """
    expected = {f"eth{i}" for i in range(1, vm.num_nics + 1)}
    deadline = time.monotonic() + timeout
    while True:
        found = {p.name for p in root.glob("eth*")}
        unexpected = found - expected
        if unexpected:
            raise ValueError(f"undeclared or unsupported VM endpoints: {sorted(unexpected)}; expected {sorted(expected)}")
        if found == expected:
            vm.num_provisioned_nics = vm.num_nics
            vm.highest_provisioned_nic_num = vm.num_nics
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(f"declared VM endpoints did not arrive: {sorted(expected - found)}")
        time.sleep(0.1)
