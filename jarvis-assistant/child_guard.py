import ctypes
import os

_JOB = None


class _Limits(ctypes.Structure):
    _fields_ = [
        ("times", ctypes.c_int64 * 2), ("flags", ctypes.c_uint32), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
        ("active", ctypes.c_uint32), ("affinity", ctypes.c_size_t), ("priority", ctypes.c_uint32), ("scheduling", ctypes.c_uint32),
        ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4),
    ]


def close_with_us(proc) -> bool:
    global _JOB
    if os.name != "nt" or not hasattr(proc, "_handle"):
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    if _JOB is None:
        job = k32.CreateJobObjectW(None, None)
        limits = _Limits(flags=0x2000)
        if not job or not k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            return False
        _JOB = job
    return bool(k32.AssignProcessToJobObject(_JOB, int(proc._handle)))
