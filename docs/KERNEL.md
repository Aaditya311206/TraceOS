# TraceOS kernel capture

Build with `-DTRACEOS_EBPF=ON`. The build generates `vmlinux.h` from the target BTF using bpftool and compiles separate scheduler and syscall CO-RE objects. Runtime access requires authorized BPF attach privileges. Only pass tasks you are authorized to profile.

~~~bash
traceos doctor
sudo /path/to/build/traceos kernel --pid 1234 --duration 5 > kernel.ndjson
sudo /path/to/build/traceos kernel --pid 1234 --tid 1250 --family syscalls --duration 5
~~~

`--pid` accepts a thread-group leader and can be repeated. Without `--tid`, all threads of the selected leaders are eligible, including new threads. With one or more `--tid` options, only those thread identities are eligible. The collector checks the active PID namespace through CO-RE reads of `struct pid`; it checks leader and explicitly selected thread start times against procfs. The current implementation skips tasks in nested PID namespaces and rejects nonzero time namespace boottime offsets. Procfs start times have clock-tick granularity; extremely rapid reuse within one tick is indistinguishable at selection time. Pairing state uses the kernel's full task start timestamp.

`kernel_probe` records attach outcomes per hook. `kernel_family` records whether the corresponding stream was activated. The scheduler family requires the switch hook. Wakeup, migration and exit hooks are optional. The syscall family requires both entry and exit. If the selected family cannot attach, run `traceos profile` for the verified procfs path. Kernel captures use a separate schema from procfs reports.

| Event | Measurement |
| --- | --- |
| `wake` | A selected task was woken. Detail 1 means a new task wakeup. |
| `runnable` | Elapsed time from an observed wakeup (detail 1) or runnable switch-out (detail 2) to dispatch. |
| `on_cpu` | Elapsed time between dispatch and switch-out or task exit. Interrupt and guest scheduling effects can affect wall-clock intervals. |
| `migrate` | The destination CPU is in detail. The event CPU is where the hook ran. |
| `syscall` | Completed syscall number, elapsed monotonic time and positive kernel error code if present. Success return values and syscall arguments are excluded. |
| `task_exit` | Exit hook for a selected thread. |

Each event has monotonic nanoseconds, namespace-local TGID/TID and a task start timestamp. Family ring buffers have independent ordering. Merge by timestamp for cross-family analysis. Pairing maps are bounded to 8,192 entries per map. Each family uses a 1 MiB ring. Final records distinguish ring reservation drops, map update failures, unpaired syscall exits and received records. Syscall summaries hold the first 1,024 syscall numbers and cover only received completions. Initial and final intervals can be incomplete. Kernel internal syscall restart returns can appear as errors. Category names reflect the native ABI.

File, socket and futex classifications reflect syscall behavior only. File API time includes caching and other kernel work. Socket API time does not establish network RTT. Futex duration does not establish a contended userspace lock. Separate block request and TCP probes are described below. Independent lock attribution remains open.

The live verification batch saves raw captures, attach diagnostics, loss counts, and checks that the exact attached program IDs are gone after cleanup. It uses a controlled workload for lifecycle, CPU migration where supported, syscall latency and count, non-target exclusion, and a stalled consumer to exercise ring loss.

- [Linux libbpf and CO-RE overview](https://www.kernel.org/doc/html/v6.15/bpf/libbpf/libbpf_overview.html)
- [Linux 6.18 scheduler hook declarations](https://github.com/torvalds/linux/blob/v6.18/include/trace/events/sched.h)
- [Linux procfs start-time conversion](https://github.com/torvalds/linux/blob/v6.18/fs/proc/array.c)

## Block requests and TCP observations

Select `--family block` or `--family tcp` to test them independently. `--family all` attempts the legacy and new families. A failed load or required attachment leaves its family inactive while other families can run. Use the emitted family and hook records, libbpf stderr, and the process exit status to distinguish availability from an empty capture.

The block probe records the selected task executing `submit_bio`. It only associates reads and writes with issued requests that contain exactly that one bio. It verifies the bio and its submission identity again at terminal request completion. Completion in an IRQ or worker retains the original recorded submitter. Partial completions do not end the interval. A reissue replaces the start of the service interval. The interval excludes pre-dispatch queue time and can include guest virtual-device scheduling. Merged or replacement bios, unknown submitters, buffered writeback and asynchronous work submitted by another task can be omitted. This is attribution to a selected Linux submission context and does not identify the originating application I/O in those other cases. Pointer values, disk sectors and filenames never leave the BPF maps.

The TCP probes sample the socket's smoothed RTT and cumulative retransmission counter at entry to `tcp_sendmsg` and `tcp_recvmsg` in an eligible task. `srtt_ns` is null when the kernel has no positive estimate. These are per-call observations of kernel socket state. Repeated observations of a socket's cumulative retransmission counter must never be summed as a retransmission count. They do not measure request latency, give packet-level histories, or measure all sockets. No payloads, addresses, endpoints or socket identifiers are emitted.

The new families depend on CO-RE, kernel BTF function attachment for fentry, and the block request tracepoints for block I/O. Ubuntu on WSL2 can expose guest virtual block traffic for its Linux filesystem. Windows-mounted paths may use a different backend and are outside this direct-I/O validation. Guest block service time does not isolate the physical SSD, and localhost TCP RTT does not describe the external network. The independent live tests exercise both new domains, and separate continuously drained workload runs record per-family emitted, received, ring drops and state failures without induced backpressure.

- [Linux block tracepoint definitions](https://github.com/torvalds/linux/blob/v6.18/include/trace/events/block.h)
- [Linux block completion implementation](https://github.com/torvalds/linux/blob/v6.18/block/blk-mq.c)
- [Linux TCP socket field documentation](https://www.kernel.org/doc/html/latest/networking/net_cachelines/tcp_sock.html)

## Diagnosing an empty block stream

The standalone WSL2 test previously attached all four required hooks and emitted zero records. The original temporary directory was not checked for a native filesystem or a backing device. Use the block-only verification batch to compare the old `/tmp` mount with the new file's mount and device.

The block diagnostic record has selection-scoped counters. `submit_selected` and `submit_saved` distinguish authorized task context from successful provenance storage. `queue_matched` checks the same bio reached the block queue. Queue and issue counters ending in `selected_without_origin` report an eligible execution context without exact stored provenance. These contexts never produce latency observations. Matched merged requests are excluded. A paired requeue clears the prior dispatch when the optional hook is present, and any subsequent issue replaces the dispatch state. A partial completion stays open. The final completion must still agree with the bio and its submission generation. Asynchronous completion in another task retains the proven identity. Worker-initiated or replacement bios with no matching submission remain unattributed.

The native workload reports mount type, device, memory alignment, file flags, returned bytes, readback, per-task byte accounting and guest-device counters. Device statistics cover the entire device and are only corroboration that the workload reached a block layer. Only the matching bio provides process attribution. Empty streams and unavailable capabilities do not yield zero latency measurements. Guest device service time does not establish physical SSD time.

## Verified block attribution boundary

The corrected WSL2 guest run used native ext4 on `/dev/sdd`, aligned O_DIRECT, and 64 selected reads plus 64 selected writes. All six hooks attached and 128 selected requests passed exact bio submit, queue, issue and completion tracking. The selected capture had 256 emitted and received records, no identity mismatches or loss, and verified program release. Request activity from the unselected control was excluded. This demonstrates guest virtual-device service time for attributable single-bio requests. Buffered writeback, merged or remapped requests, and I/O initiated by another task still fall outside that claim.

Milestone 3 consumes both original schema 1 and captures with verified clock provenance. The kernel collector adds clock fields to its header and a monotonic end timestamp to its trailer. The probe algorithms and measurement meanings are unchanged. [Aggregation and normalized telemetry](AGGREGATION.md)

## Stacked devices and original-bio latency

The request metric starts at `block_rq_issue` and ends at the final matching `block_rq_complete`. On supported kernels TraceOS also follows two exact allocation relationships. The return value of `bio_alloc_clone` identifies the child of its source bio. For a dm-crypt buffer, the return value of `crypt_alloc_buffer` identifies the child of the call's `io->base_bio`. The block trailer counts the relationships recorded at each hook and completions reached through a descendant. Upstream implementations document these relationships. [Device-mapper](https://github.com/torvalds/linux/blob/v7.0/drivers/md/dm.c) and [dm-crypt](https://github.com/torvalds/linux/blob/v7.0/drivers/md/dm-crypt.c)

The child inherits the selected submitter, root bio address and submission timestamp. Issue and completion both require a live matching root generation and a request with exactly one bio. Requeue invalidates dispatch. Init, uninit and put discard cached addresses. An early put can reduce coverage. Unobserved transformations, merged requests, asynchronous writeback without a selected submission and missing hooks can also leave underlying request latency unavailable. Same device, sector, size, time or current worker identity cannot establish lineage. Optional allocation hooks require compatible BTF signatures. The collector logs hook availability and can fall back to direct matching.

The additional raw event `original_bio_complete` measures the elapsed monotonic time from the selected `submit_bio` to `block_bio_complete` for that exact original read or write bio. It retains the submission identity and final block status. The kernel emits the completion tracepoint after the bio's remaining-count and integrity checks. Entry to `bio_endio` alone can occur earlier on a chained bio. The interval includes time in the logical stack, queuing, lower devices and completion processing up to the tracepoint. Aggregates expose its histogram under `original_bio.submit_to_completion_latency`. Request service histograms, storage diagnoses and regression witnesses continue to use qualified request completions. An empty request histogram has no measured service latency even when original-bio observations are present. [Linux bio completion](https://github.com/torvalds/linux/blob/v7.0/block/bio.c)

A bio that reaches a blk-mq device directly, such as ext4 on an NVMe partition, has no `block_bio_complete` event. The kernel has already traced its request completion and clears the flag that would trigger it. TraceOS then ends the interval at `bio_endio`. It does this only when the completed request carried exactly that bio and all of its submitted bytes, no chained completion is outstanding, and no integrity payload can defer the result. The hook that claims the submission first reports it, so a bio never produces two events.

The block layer splits a bio that exceeds the device's transfer limit. Such a bio has request completions but no original-bio event, because its parts can finish in either order and only some orders are observable. Compare `submit_saved` with `observed_original_bio_completions` to see how many submissions this affects. [Recorded counts](../VALIDATION.md#original-bio-completion-on-plain-nvme)
