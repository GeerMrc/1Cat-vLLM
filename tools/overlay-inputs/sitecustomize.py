# sitecustomize.py — backport os.memfd_create + MFD flags for conda pythons
# built against old sysroots (1Cat-vLLM shared_host arenas require them).
import os

if not hasattr(os, "memfd_create"):
    import ctypes

    _libc = ctypes.CDLL(None, use_errno=True)
    _SYS_memfd_create = 319  # x86_64

    def _memfd_create(name, flags):
        if isinstance(name, str):
            name = name.encode("utf-8", "surrogateescape")
        fd = _libc.syscall(
            _SYS_memfd_create, ctypes.c_char_p(name), ctypes.c_uint(flags)
        )
        if fd < 0:
            errno = ctypes.get_errno()
            raise OSError(errno, os.strerror(errno))
        return fd

    os.memfd_create = _memfd_create
    os.MFD_CLOEXEC = 0x0001
    os.MFD_ALLOW_SEALING = 0x0002
