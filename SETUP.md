# Historical WSL2 setup

- Windows host inspection: Windows 11 26H2 x64, build 26300.10251, 16 GiB RAM, and 21.9 GiB free on C: at initial inspection.
- Linux: Ubuntu 26.04.1 LTS under distro Ubuntu-26.04, kernel 6.18.58.1-microsoft-standard-WSL2. The WSL2 kernel was verified from Ubuntu.
- Workspace: the Windows checkout and its WSL mount. Git initialized.
- GCC C and G++ C++ programs compiled and ran via CMake and Make. GDB launched. Python virtual environment and pip worked. Node.js and npm ran a local test.
- Kernel BTF: readable and parsed by bpftool (6037569 bytes).
- Kernel BPF feature probe: completed.
- BPF compilation: passed (Clang BPF ELF and GCC-linked libbpf loader).
- BPF runtime: passed (libbpf loaded and attached the program, and the map recorded three test syscalls).
- FastAPI and React versions are left to the project dependency manifests. No project implementation was created.

## Package versions

~~~text
bpftool	7.7.0+7.0.0-48.48
clang	1:21.1.6-71
cmake	4.2.3-2ubuntu2
g++	4:15.2.0-5ubuntu1
gcc	4:15.2.0-5ubuntu1
gdb	17.1-2ubuntu1
git	1:2.53.0-1ubuntu1.2
libbpf-dev	1:1.6.3-1ubuntu1
libc6-dev	2.43-2ubuntu2.8
libelf-dev	0.194-4
llvm	1:21.1.6-71
make	4.4.1-3
nodejs	22.22.1+dfsg+~cs22.19.15-1ubuntu1
npm	9.2.0~ds3-1
pkgconf	2.5.1-4
python3	3.14.3-0ubuntu2
python3-pip	25.1.1+dfsg-1ubuntu2
python3-venv	3.14.3-0ubuntu2
zlib1g-dev	1:1.3.dfsg+really1.3.1-1ubuntu3.2
~~~

## Tracepoints and runtime output

~~~text
Tracepoints available: 2376
Tracepoint syscalls:sys_enter_getpid: available
Tracepoint sched:sched_switch: available
Tracepoint sched:sched_wakeup: available
Expected one tracepoint hit, observed 0
~~~

## BPF program and map types

~~~text
Scanning eBPF program types...
eBPF program_type socket_filter is available
eBPF program_type kprobe is available
eBPF program_type sched_cls is available
eBPF program_type sched_act is available
eBPF program_type tracepoint is available
eBPF program_type xdp is available
eBPF program_type perf_event is available
eBPF program_type cgroup_skb is available
eBPF program_type cgroup_sock is available
eBPF program_type lwt_in is available
eBPF program_type lwt_out is available
eBPF program_type lwt_xmit is available
eBPF program_type sock_ops is available
eBPF program_type sk_skb is available
eBPF program_type cgroup_device is available
eBPF program_type sk_msg is available
eBPF program_type raw_tracepoint is available
eBPF program_type cgroup_sock_addr is available
eBPF program_type lwt_seg6local is available
eBPF program_type lirc_mode2 is NOT available
eBPF program_type sk_reuseport is available
eBPF program_type flow_dissector is available
eBPF program_type cgroup_sysctl is available
eBPF program_type raw_tracepoint_writable is available
eBPF program_type cgroup_sockopt is available
eBPF program_type tracing is available
eBPF program_type struct_ops is available
eBPF program_type ext is available
eBPF program_type lsm is available
eBPF program_type sk_lookup is available
eBPF program_type syscall is available
eBPF program_type netfilter is available

Scanning eBPF map types...
eBPF map_type hash is available
eBPF map_type array is available
eBPF map_type prog_array is available
eBPF map_type perf_event_array is available
eBPF map_type percpu_hash is available
eBPF map_type percpu_array is available
eBPF map_type stack_trace is available
eBPF map_type cgroup_array is available
eBPF map_type lru_hash is available
eBPF map_type lru_percpu_hash is available
eBPF map_type lpm_trie is available
eBPF map_type array_of_maps is available
eBPF map_type hash_of_maps is available
eBPF map_type devmap is available
eBPF map_type sockmap is available
eBPF map_type cpumap is available
eBPF map_type xskmap is available
eBPF map_type sockhash is available
eBPF map_type cgroup_storage is available
eBPF map_type reuseport_sockarray is available
eBPF map_type percpu_cgroup_storage is available
eBPF map_type queue is available
eBPF map_type stack is available
eBPF map_type sk_storage is available
eBPF map_type devmap_hash is available
eBPF map_type struct_ops is available
eBPF map_type ringbuf is available
eBPF map_type inode_storage is available
eBPF map_type task_storage is available
eBPF map_type bloom_filter is available
eBPF map_type user_ringbuf is available
eBPF map_type cgrp_storage is available
eBPF map_type arena is available
eBPF map_type insn_array is NOT available

~~~

Full setup log: traceos-setup.oumTZR.log

## Resume development

~~~powershell
wsl.exe --distribution Ubuntu-26.04
~~~

Linux-native storage under ~/projects can reduce CMake, Git and npm I/O overhead when using WSL tools.

## Follow-up tracepoint test

The initial program loaded and attached, but its PID-filtered map stayed at zero. The follow-up matched only the test process by its temporary task name.

~~~text
PASS: BPF loaded, attached, and counted exactly three getpid calls from the test process
~~~

Follow-up log: traceos-ebpf.85jD7V.log
