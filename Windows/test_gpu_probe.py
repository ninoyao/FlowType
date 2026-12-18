"""Test installer selection without importing a CUDA runtime or querying real devices."""
import ctypes as ct
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import gpu_probe


def fake_driver(major=7, minor=5, version=12080, memory=4608 * 2**20):
    def output(*values):
        def write(*args):
            for pointer, value in zip(args, values):
                ct.cast(pointer, ct.POINTER(type(value)))[0] = value
            return 0
        return write

    driver = Mock()
    driver.cuInit.return_value = 0
    driver.cuDriverGetVersion.side_effect = output(ct.c_int(version))
    driver.cuDeviceGet.side_effect = output(ct.c_int(42))
    driver.cuDeviceComputeCapability.side_effect = output(ct.c_int(major), ct.c_int(minor))
    driver.cuDeviceTotalMem_v2.side_effect = output(ct.c_size_t(memory))
    return driver


class ProbeTests(unittest.TestCase):
    def run_probe(self, driver, expected=1):
        out = io.StringIO()
        with patch.object(gpu_probe.sysconfig, "get_platform", return_value="win-amd64"), \
                patch.object(ct, "WinDLL", create=True, return_value=driver) as load, redirect_stdout(out):
            if driver is None:
                load.side_effect = OSError("DLL not found")
            self.assertEqual(gpu_probe.main(), expected)
        load.assert_called_once_with("nvcuda.dll", winmode=0x800)
        self.assertEqual(len(out.getvalue().splitlines()), 1)
        self.assertTrue(out.getvalue().startswith("CPU" if expected else "CUDA"))
        return out.getvalue()

    def test_exact_thresholds_and_default_device(self):
        driver = fake_driver()
        self.assertIn("4608 MiB", self.run_probe(driver, 0))
        self.assertEqual(driver.cuDeviceGet.call_args.args[-1], 0)
        self.assertEqual(driver.cuDeviceComputeCapability.call_args.args[-1], 42)
        self.assertEqual(driver.cuDeviceTotalMem_v2.call_args.args[-1], 42)

    def test_supported_families_and_minor_revisions(self):
        for major, minor in ((7, 5), (8, 0), (8, 9), (9, 0), (10, 3), (12, 0), (12, 1)):
            with self.subTest(major=major, minor=minor):
                self.run_probe(fake_driver(major, minor, version=13000), 0)
        for major, minor in ((6, 1), (7, 4), (11, 0), (13, 0), (0, 0)):
            with self.subTest(major=major, minor=minor):
                self.run_probe(fake_driver(major, minor))

    def test_old_driver_or_insufficient_memory(self):
        self.assertIn("12.8", self.run_probe(fake_driver(version=12079)))
        self.assertIn("4607 MiB", self.run_probe(fake_driver(memory=4608 * 2**20 - 1)))

    def test_driver_failures_default_to_cpu(self):
        for symbol in ("cuInit", "cuDriverGetVersion", "cuDeviceGet", "cuDeviceComputeCapability",
                       "cuDeviceTotalMem_v2"):
            with self.subTest(symbol=symbol):
                driver = fake_driver()
                getattr(driver, symbol).side_effect = None
                getattr(driver, symbol).return_value = 1
                self.run_probe(driver)
        self.assertIn("unavailable", self.run_probe(None))

    def test_unsupported_platform_skips_driver(self):
        with patch.object(gpu_probe.sysconfig, "get_platform", return_value="win-arm64"), \
                patch.object(ct, "WinDLL", create=True) as load, redirect_stdout(io.StringIO()):
            self.assertEqual(gpu_probe.main(), 1)
        load.assert_not_called()
