import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location("vm_interfaces", Path(__file__).resolve().parents[2] / "images/common/interfaces.py")
interfaces = importlib.util.module_from_spec(spec)
spec.loader.exec_module(interfaces)


class VMInterfacesTest(unittest.TestCase):
    def test_windows_image_uses_utc_rtc_convention(self):
        answer = Path(__file__).resolve().parents[2] / "images/windows-server/packer/autounattend.xml.pkrtpl"
        root = ET.parse(answer).getroot()
        zones = root.findall(".//{urn:schemas-microsoft-com:unattend}TimeZone")
        self.assertEqual([zone.text for zone in zones], ["UTC"])

    def test_windows_releases_are_parameters_of_one_pipeline(self):
        image = Path(__file__).resolve().parents[2] / "images/windows-server"
        manifest = json.loads((image / "versions.json").read_text())
        self.assertIn("${image_name}", (image / "packer/autounattend.xml.pkrtpl").read_text())
        prepare = (image / "packer/scripts/prepare-image.ps1").read_text()
        self.assertNotRegex(prepare, r"2k2\d|windows-server-20\d\d")
        for root in manifest["microsoft_roots"]:
            self.assertRegex(root["sha256"], "^[0-9a-f]{64}$")
        for version, spec in manifest["versions"].items():
            with self.subTest(version=version):
                self.assertRegex(version, "^20[0-9]{2}$")
                self.assertRegex(spec["iso_sha256"], "^[0-9a-f]{64}$")
                self.assertGreater(spec["iso_size"], 1 << 30)
                self.assertTrue(spec["iso_url"].startswith("https://go.microsoft.com/fwlink/"))
                self.assertTrue(spec["sha256_source"].startswith("third-party: "))
                self.assertEqual(spec["image_name"], f"Windows Server {version} SERVERDATACENTER")
                self.assertEqual(spec["virtio_os"], "2k" + version[2:])

    def test_native_control_listeners_are_loopback_only(self):
        args = ["qemu-system-x86_64",
                "-chardev socket,id=monitor0,host=::,port=4000,server=on,wait=off",
                "-chardev socket,id=serial0,host=::,port=5000,server=on,wait=off,telnet=on",
                "-drive", "file=/guest.qcow2"]
        vm = SimpleNamespace(qemu_args=args)
        interfaces.isolate_control_listeners(vm)
        self.assertEqual(vm.qemu_args, [arg.replace("host=::", "host=127.0.0.1") for arg in args])
        self.assertIn("host=::", args[1], "must not mutate input list before validating both controls")
        for broken in (args[:2], args + [args[1]], [arg.replace("host=::,", "") for arg in args]):
            vm = SimpleNamespace(qemu_args=broken)
            with self.assertRaises(ValueError):
                interfaces.isolate_control_listeners(vm)
            self.assertEqual(vm.qemu_args, broken)

    def test_native_count_has_no_default_nic(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(interfaces.declared_nics(), 0)
        for count in (0, 1, 3):
            with patch.dict(os.environ, {"CLAB_INTFS": str(count)}):
                self.assertEqual(interfaces.declared_nics(), count)
                self.assertEqual(interfaces.declared_nics(count), count)
                with self.assertRaises(ValueError):
                    interfaces.declared_nics(count + 1)
        for value in ("-1", "not-a-count"):
            with patch.dict(os.environ, {"CLAB_INTFS": value}):
                with self.assertRaises(ValueError):
                    interfaces.declared_nics()

    def test_zero_and_multiple_declared_interfaces(self):
        for count in (0, 1, 3):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "lo").touch()
                for i in range(1, count + 1):
                    (root / f"eth{i}").touch()
                vm = SimpleNamespace(num_nics=count)
                interfaces.wait_for_interfaces(vm, root, timeout=0)
                self.assertEqual(vm.num_provisioned_nics, count)
                self.assertEqual(vm.highest_provisioned_nic_num, count)

    def test_missing_or_undeclared_interfaces_fail_closed(self):
        for found in ([], ["eth0"], ["eth2"], ["eth1", "eth2"]):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                for name in found:
                    (root / name).touch()
                with self.assertRaises((ValueError, TimeoutError)):
                    interfaces.wait_for_interfaces(SimpleNamespace(num_nics=1), root, timeout=0)

    def test_select_base_qcow2_ignores_overlays_and_rejects_ambiguity(self):
        self.assertEqual(
            interfaces.select_base_qcow2(["ubuntu-overlay.qcow2", "ubuntu.qcow2", "ubuntu-overlay-overlay.qcow2"]),
            "/ubuntu.qcow2",
        )
        for bad in ([], ["ubuntu-overlay.qcow2"], ["a.qcow2", "b.qcow2"]):
            with self.assertRaisesRegex(ValueError, "exactly one"):
                interfaces.select_base_qcow2(bad)

    def test_tune_qemu_drives_accelerates_writable_disks_only(self):
        vm = SimpleNamespace(qemu_args=[
            "qemu-system-x86_64",
            "-drive", "if=ide,file=/guest-overlay.qcow2",
            "-drive", "file=/labcontainers-disks/data.raw,format=raw,if=none,id=d0",
            "-drive", "file=/media.iso,format=raw,if=ide,media=cdrom,readonly=on",
        ])
        interfaces.tune_qemu_drives(vm)
        self.assertEqual(vm.qemu_args, [
            "qemu-system-x86_64",
            "-drive", "if=ide,file=/guest-overlay.qcow2,aio=threads,cache=unsafe",
            "-drive", "file=/labcontainers-disks/data.raw,format=raw,if=none,id=d0,aio=threads,cache=unsafe",
            "-drive", "file=/media.iso,format=raw,if=ide,media=cdrom,readonly=on",
        ])
