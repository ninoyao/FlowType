"""Installation probe for the pinned PyTorch cu128 wheel. Uses only the system driver."""
import ctypes as ct
import sysconfig


# CUDA cubins cover newer minor revisions within their major architecture.
MIN_MINOR = {7: 5, 8: 0, 9: 0, 10: 0, 12: 0}
MIN_MIB = 4608


def probe(driver):
    integer = ct.POINTER(ct.c_int)
    version, device, major, minor = (ct.c_int() for _ in range(4))
    memory = ct.c_size_t()

    def call(fn, types, *args):
        fn.argtypes = types
        fn.restype = ct.c_int
        return fn(*args)

    if call(driver.cuInit, [ct.c_uint], 0):
        return False, "CUDA initialization failed or no NVIDIA GPU is visible"
    if call(driver.cuDriverGetVersion, [integer], ct.byref(version)) or version.value < 12080:
        return False, "driver support for CUDA 12.8 or later is required"
    # Match the recognizer's default CUDA device. A different card may not be usable.
    if call(driver.cuDeviceGet, [integer, ct.c_int], ct.byref(device), 0):
        return False, "no visible CUDA device 0"
    if call(driver.cuDeviceComputeCapability, [integer, integer, ct.c_int],
            ct.byref(major), ct.byref(minor), device.value):
        return False, "cannot determine GPU compute capability"
    capability = f"{major.value}.{minor.value}"
    if major.value not in MIN_MINOR or minor.value < MIN_MINOR[major.value]:
        return False, f"unsupported GPU compute capability {capability}"
    if call(driver.cuDeviceTotalMem_v2, [ct.POINTER(ct.c_size_t), ct.c_int], ct.byref(memory), device.value):
        return False, "cannot determine GPU memory"
    # Runtime checks free memory separately before loading the model.
    mib = memory.value // 2**20
    if mib < MIN_MIB:
        return False, f"GPU has {mib} MiB total memory, requires at least {MIN_MIB} MiB"
    return True, f"GPU compute capability {capability}, {mib} MiB total memory"


def main():
    try:
        if sysconfig.get_platform() != "win-amd64":
            eligible, reason = False, "CUDA installation requires Windows x64"
        else:
            eligible, reason = probe(ct.WinDLL("nvcuda.dll", winmode=0x800))  # System32 only
    except Exception:
        eligible, reason = False, "NVIDIA driver unavailable or CUDA probe failed"
    print("CUDA" if eligible else "CPU", "-", reason)
    return 0 if eligible else 1


if __name__ == "__main__":
    raise SystemExit(main())
