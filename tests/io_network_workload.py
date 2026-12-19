"""Controlled guest direct I/O and localhost TCP traffic; no external endpoints."""

import ctypes
import fcntl
import json
import math
import mmap
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path


def disk_stats(path):
    values = [int(value) for value in path.read_text().split()]
    return {"reads_completed": values[0], "sectors_read": values[2],
            "writes_completed": values[4], "sectors_written": values[6]}


def task_io():
    return {key.rstrip(":"): int(value)
            for key, value in (line.split() for line in Path("/proc/self/io").read_text().splitlines())
            if key in ("read_bytes:", "write_bytes:")}


def native_mount():
    rejected = []
    project = Path(__file__).resolve().parents[1]
    for candidate in dict.fromkeys((project, Path("/var/tmp"), Path("/tmp"), Path.home())):
        location = candidate.resolve()
        try:
            result = subprocess.run(
                ["findmnt", "--noheadings", "--output", "SOURCE,FSTYPE,MAJ:MIN", "--target", str(location)],
                check=True, capture_output=True, text=True,
            )
            source, filesystem, device = result.stdout.strip().split()
            major, minor = map(int, device.split(":"))
            backing = Path("/sys/dev/block") / device
            if (filesystem not in {"ext4", "xfs"} or not source.startswith("/dev/") or
                    location.is_relative_to("/mnt") or not backing.joinpath("stat").is_file() or
                    location.stat().st_dev != os.makedev(major, minor)):
                raise ValueError(f"{source} {filesystem} {device} is outside the native block test scope")
            if not os.access(location, os.W_OK):
                raise ValueError("directory is not writable")
            return location, source, filesystem, device, backing.resolve(), rejected
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            rejected.append(f"{location}: {error}")
    raise OSError("no writable native ext4/XFS directory backed by a sysfs block device: " + "; ".join(rejected))


def direct_io(stack):
    location, source, fs_type, device, sysfs, rejected = native_mount()
    directory = stack.enter_context(tempfile.TemporaryDirectory(dir=location, prefix="traceos-direct-"))
    file = Path(directory) / "probe.bin"
    fd = os.open(file, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_DIRECT, 0o600)
    stack.callback(os.close, fd)
    metadata = os.fstat(fd)
    if not (stat.S_ISREG(metadata.st_mode) and f"{os.major(metadata.st_dev)}:{os.minor(metadata.st_dev)}" == device
            and fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_DIRECT):
        raise OSError("workload did not open a native regular O_DIRECT file on the verified device")
    queue = sysfs.parent.joinpath("queue") if sysfs.joinpath("partition").exists() else sysfs.joinpath("queue")
    logical = int(queue.joinpath("logical_block_size").read_text())
    alignment = math.lcm(os.sysconf("SC_PAGE_SIZE"), logical, metadata.st_blksize)
    if not 0 < alignment <= 1024 * 1024:
        raise OSError(f"unexpected direct I/O alignment {alignment}")

    def aligned_buffer():
        allocation = stack.enter_context(mmap.mmap(-1, alignment * 2))
        base = ctypes.addressof(ctypes.c_char.from_buffer(allocation))
        delta = (-base) % alignment
        view = stack.enter_context(memoryview(allocation)[delta:delta + alignment])
        address = ctypes.addressof(ctypes.c_char.from_buffer(view))
        if address % alignment or len(view) != alignment:
            raise OSError("could not establish direct I/O alignment")
        return view, address % alignment

    write_buffer, write_mod = aligned_buffer()
    read_buffer, read_mod = aligned_buffer()
    count = 64
    seed_pattern = b"s" * alignment
    test_pattern = b"x" * alignment
    write_buffer[:] = seed_pattern
    for index in range(count):
        if os.pwrite(fd, write_buffer, index * alignment) != alignment:
            raise OSError("short O_DIRECT preconditioning write")
    os.fsync(fd)
    if os.preadv(fd, [read_buffer], 0) != alignment or read_buffer != seed_pattern:
        raise OSError("O_DIRECT preflight read did not return the seeded block")
    write_buffer[:] = test_pattern

    print("IO_METADATA " + json.dumps({
        "directory": directory, "source": source, "filesystem": fs_type,
        "device": device, "sysfs": str(sysfs), "logical_block_size": logical,
        "alignment": alignment, "write_buffer_mod_alignment": write_mod,
        "read_buffer_mod_alignment": read_mod, "o_direct_verified": True,
        "native_candidates_skipped": rejected,
    }), flush=True)

    def transfer():
        before_device, before_task = disk_stats(sysfs / "stat"), task_io()
        for index in range(count):
            offset = index * alignment
            if os.pwrite(fd, write_buffer, offset) != alignment:
                raise OSError(f"short O_DIRECT write at offset {offset}")
            if os.preadv(fd, [read_buffer], offset) != alignment or read_buffer != test_pattern:
                raise OSError(f"incorrect O_DIRECT read at offset {offset}")
        after_device, after_task = disk_stats(sysfs / "stat"), task_io()
        measurement = {
            "read_return_bytes": count * alignment, "write_return_bytes": count * alignment,
            "read_calls": count, "write_calls": count, "data_verified": True,
            "device_delta": {key: after_device[key] - before_device[key] for key in before_device},
            "task_delta": {key: after_task[key] - before_task[key] for key in before_task},
        }
        print("IO_RESULT " + json.dumps(measurement), flush=True)

    return transfer


def tcp_traffic(stack):
    def conn(sock):
        connection, _ = sock.accept()
        with connection:
            connection.settimeout(4)
            while data := connection.recv(4096):
                connection.sendall(data)

    listener = stack.enter_context(socket.socket())
    listener.settimeout(4)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    server = threading.Thread(target=conn, args=(listener,), daemon=True)
    server.start()
    client = stack.enter_context(socket.create_connection(listener.getsockname(), timeout=4))
    message = b"x" * 256

    def transfer():
        for _ in range(128):
            client.sendall(message)
            remaining = len(message)
            while remaining:
                data = client.recv(remaining)
                if not data:
                    raise OSError("early socket close")
                remaining -= len(data)
        client.shutdown(socket.SHUT_WR)
        server.join(timeout=4)
        if server.is_alive():
            raise TimeoutError("localhost echo server did not exit")

    return transfer


def main():
    with ExitStack() as stack:
        try:
            run = {"block": direct_io, "tcp": tcp_traffic}[sys.argv[1]](stack)
        except (AttributeError, OSError) as error:
            print(f"WORKLOAD_UNAVAILABLE {error}", flush=True)
            return 3
        print(f"READY {os.getpid()}", flush=True)
        if sys.stdin.readline() != "go\n":
            return 1
        run()
        print("DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
