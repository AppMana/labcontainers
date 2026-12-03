#!/usr/bin/env python3
"""Launch a vrnetlab Ubuntu VM with declared NICs and serial QGA control."""
import argparse
import importlib.util
import logging
import os
from pathlib import Path
import subprocess
from interfaces import (
    declared_nics,
    install_clean_shutdown,
    isolate_control_listeners,
    select_base_qcow2,
    tune_qemu_drives,
    wait_for_interfaces,
)

spec = importlib.util.spec_from_file_location("ubuntu_launcher", "/launch.py")
ubuntu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ubuntu)


class DeclaredNICs(ubuntu.Ubuntu_vm):
    def __init__(self, hostname, username, password, connection_mode, nics):
        # Select the immutable base disk directly instead of Ubuntu_vm's
        # unfiltered os.listdir('/') scan, which can pick *-overlay.qcow2 on
        # restart and silently create a nested *-overlay-overlay.qcow2.
        self.mgmt_udp_ports = []
        disk_image = select_base_qcow2(os.listdir("/"))
        ubuntu.vrnetlab.VM.__init__(self, username, password, disk_image=disk_image, ram=512)
        self.mgmt_tcp_ports = self.mgmt_tcp_ports + [6443]
        self.mgmt_udp_ports = self.mgmt_udp_ports + [51820]
        self.num_nics = nics
        self.hostname = hostname
        self.conn_mode = connection_mode
        self.nic_type = "virtio-net-pci"
        self.image_name = "cloud_init.iso"
        self.create_boot_image()
        self.qemu_args.extend(["-cdrom", "/" + self.image_name])
        if "ADD_DISK" in os.environ:
            self.add_disk(os.getenv("ADD_DISK"))
        isolate_control_listeners(self)
        self.qemu_args.extend([
            "-chardev", "socket,path=/run/labcontainers-qga.sock,server=on,wait=off,id=qga0",
            "-device", "virtio-serial-pci,id=serial1",
            "-device", "virtserialport,chardev=qga0,name=org.qemu.guest_agent.0",
        ])
        for index, disk in enumerate(sorted(Path("/labcontainers-disks").glob("*.raw"))):
            drive = f"labcontainers_disk_{index}"
            serial = "lc-" + disk.stem[:16]
            self.qemu_args.extend([
                "-drive", f"file={disk},format=raw,if=none,id={drive}",
                "-device", f"virtio-blk-pci,drive={drive},serial={serial}",
            ])
        tune_qemu_drives(self)

    def gen_mgmt(self):
        # Also suppress QEMU's default NIC when there are zero data endpoints.
        return ["-nic", "none"]

    def nic_provision_delay(self):
        wait_for_interfaces(self)


class LabVM(ubuntu.vrnetlab.VR):
    def __init__(self, hostname, username, password, connection_mode, nics):
        super().__init__(username, password)
        self.vms = [DeclaredNICs(hostname, username, password, connection_mode, nics)]


if __name__ == "__main__":
    # This wrapper deliberately removes vrnetlab's implicit management NIC. Tell
    # vrnetlab that every provisioned interface is topology-owned so it does not
    # wait forever for a nonexistent Docker management interface.
    os.environ.setdefault("VR_MGMT_IS_A_LINK", "true")
    parser = argparse.ArgumentParser()
    parser.add_argument("--hostname", default="ubuntu")
    parser.add_argument("--username", default="sysadmin")
    parser.add_argument("--password", default="sysadmin")
    parser.add_argument("--connection-mode", default="tc")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--nics", type=int, default=None)
    args = parser.parse_args()
    nics = declared_nics(args.nics)
    logging.basicConfig(level=logging.DEBUG if args.trace else logging.INFO)
    subprocess.Popen(["/labcontainers-guest", "serve"])
    reset = Path("/labcontainers-reset-instance")
    if reset.exists():
        for disk in Path("/").glob("*-overlay.qcow2"):
            disk.unlink()
        reset.unlink()
    vr = LabVM(args.hostname, args.username, args.password, args.connection_mode, nics)
    install_clean_shutdown(vr)
    vr.start()
