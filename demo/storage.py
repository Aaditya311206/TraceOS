"""Check the exact disposable direct-I/O fixture used by the Linux server."""
import errno
import mmap
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests"))
from io_network_workload import native_mount


class StorageUnavailable(RuntimeError):
    pass


def storage():
    try:
        location,device,fs,major_minor,_,_ = native_mount()
    except OSError as exc:
        raise StorageUnavailable(str(exc)) from exc
    try:
        fd = os.open(location,os.O_TMPFILE | os.O_DIRECT | os.O_RDWR,0o600)
        try:
            with mmap.mmap(-1,4096) as buf:
                marker = b"t"*4096
                buf[:]=marker
                if os.pwrite(fd,buf,0)!=4096:
                    raise OSError("short direct fixture write")
                os.fsync(fd)
                buf[:]=bytes(4096)
                if os.preadv(fd,[buf],0)!=4096 or buf[:]!=marker:
                    raise OSError("direct fixture readback mismatch")
        finally:
            os.close(fd)
    except OSError as exc:
        if exc.errno in (errno.EINVAL,errno.EOPNOTSUPP,errno.ENOSYS):
            raise StorageUnavailable(f"{device} {fs}: anonymous 4096-byte O_DIRECT fixture: {exc}") from exc
        raise
    return location,dict(device=device,filesystem=fs,major_minor=major_minor,page_bytes=4096)
