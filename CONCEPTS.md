# TraceOS systems concepts

- A process owns an address space and resources. Threads in the process share the address space but have task-specific scheduling state and switch counters.
- Linux schedules runnable tasks onto CPUs. Context switches occur when execution hands off between tasks. Runnable wait measures time eligible to execute while waiting for a CPU. Sleeping and blocked time have different meaning.
- A system call crosses from userspace into the kernel to request an operation. A syscall count alone is a workload characteristic. Timing and throughput help establish whether it is costly.
- Virtual memory separates address ranges from physical residency. RSS approximates resident pages for a process. Multiple processes can each count a shared resident page.
- eBPF programs run at kernel hook points after verification. Tracepoints expose named instrumentation locations. BPF maps hold bounded state and counters. A ring buffer transports events to userspace and can fill if production outruns consumption.
- Concurrent code can wait for synchronization or runnable CPU time. A futex allows a userspace synchronization primitive to block in the kernel. A futex event cannot, by itself, name a specific high-level lock.
- Disk requests can complete asynchronously and may be issued through caching or kernel workers. Network activity also crosses application, socket and kernel lifetimes. Both create attribution limits.
- Latency percentiles describe a distribution. Tail estimates need sample sizes, stable measurement conditions and awareness of event loss. A regression is a meaningful change across comparable observations, ideally repeated under controlled conditions.
- TraceOS uses ordered maps for deterministic task traversal and hashed report entities for streaming aggregation. Future event windows can use bounded histograms to avoid retaining every duration.
