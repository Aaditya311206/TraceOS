/* SPDX-License-Identifier: GPL-2.0-only */
#include "vmlinux.h"
#include <bpf/bpf_core_read.h>
#include <bpf/bpf_helpers.h>
#include "traceos/kernel_event.h"

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 256);
    __type(key, struct traceos_key);
    __type(value, struct traceos_selection);
} selected SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 1);
    __type(key, unsigned int);
    __type(value, struct traceos_config);
} configuration SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, TRACEOS_COUNT);
    __type(key, unsigned int);
    __type(value, unsigned long long);
} counters SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 1 << 20);
} events SEC(".maps");

struct identity {
    struct traceos_key key;
    unsigned long long start_ns;
};

struct measurement {
    unsigned long long start_ns;
    unsigned long long at_ns;
    int detail;
};

static __always_inline void increment(unsigned int kind)
{
    unsigned long long *counter = bpf_map_lookup_elem(&counters, &kind);
    if (counter)
        __sync_fetch_and_add(counter, 1);
}

static __always_inline unsigned int visible_pid(struct task_struct *task, unsigned long long namespace_inode)
{
    struct pid *pid = BPF_CORE_READ(task, thread_pid);
    if (!pid)
        return 0;
    unsigned int level = BPF_CORE_READ(pid, level);
    if (level > 32)
        return 0;
    struct upid *entry = (void *)((char *)pid + bpf_core_field_offset(struct pid, numbers)
                                  + level * bpf_core_type_size(struct upid));
    struct pid_namespace *ns = BPF_CORE_READ(entry, ns);
    if (!ns || BPF_CORE_READ(ns, ns.inum) != namespace_inode)
        return 0;
    int nr = BPF_CORE_READ(entry, nr);
    return nr > 0 ? (unsigned int)nr : 0;
}

static __always_inline int lookup(struct task_struct *task, struct identity *id)
{
    unsigned int zero = 0;
    struct traceos_config *config = bpf_map_lookup_elem(&configuration, &zero);
    if (!config || !config->enabled || !task)
        return 0;
    unsigned long long tick = config->nanoseconds_per_tick;
    if (!tick)
        return 0;
    struct task_struct *leader = BPF_CORE_READ(task, group_leader);
    if (!leader)
        return 0;

    id->key.tgid = visible_pid(leader, config->namespace_inode);
    if (!id->key.tgid)
        return 0;
    struct traceos_key key = { .tgid = id->key.tgid };
    if (config->by_thread) {
        id->key.tid = visible_pid(task, config->namespace_inode);
        if (!id->key.tid)
            return 0;
        key.tid = id->key.tid;
    }
    struct traceos_selection *target = bpf_map_lookup_elem(&selected, &key);
    if (!target)
        return 0;
    if (BPF_CORE_READ(leader, start_boottime) / tick != target->leader_ticks)
        return 0;
    if (!config->by_thread) {
        id->key.tid = visible_pid(task, config->namespace_inode);
        if (!id->key.tid)
            return 0;
    }
    id->start_ns = BPF_CORE_READ(task, start_boottime);
    return id->start_ns && (!config->by_thread || id->start_ns / tick == target->task_ticks);
}

static __always_inline void emit(const struct identity *id, unsigned int kind,
                                 unsigned long long now, unsigned long long duration,
                                 int detail, int error_number)
{
    struct traceos_event *event = bpf_ringbuf_reserve(&events, sizeof(*event), 0);
    if (!event) {
        increment(TRACEOS_RING_DROPS);
        return;
    }
    *event = (struct traceos_event){
        .ts_ns = now, .duration_ns = duration, .task_start_ns = id->start_ns,
        .tgid = id->key.tgid, .tid = id->key.tid, .cpu = bpf_get_smp_processor_id(),
        .kind = kind, .detail = detail, .error_number = error_number,
    };
    bpf_ringbuf_submit(event, 0);
    increment(TRACEOS_EMITTED);
}

#if TRACEOS_SCHEDULER || TRACEOS_SYSCALLS
static __always_inline void remember(void *map, const struct identity *id,
                                     unsigned long long now, int detail)
{
    struct measurement value = {.start_ns = id->start_ns, .at_ns = now, .detail = detail};
    if (bpf_map_update_elem(map, &id->key, &value, BPF_ANY))
        increment(TRACEOS_STATE_FAILURES);
}

static __always_inline int take(void *map, const struct identity *id, struct measurement *out)
{
    struct measurement *entry = bpf_map_lookup_elem(map, &id->key);
    if (!entry)
        return 0;
    *out = *entry;
    bpf_map_delete_elem(map, &id->key);
    return out->start_ns == id->start_ns;
}

#define MEASUREMENT_MAP(name) \
    struct { \
        __uint(type, BPF_MAP_TYPE_HASH); \
        __uint(max_entries, 8192); \
        __type(key, struct traceos_key); \
        __type(value, struct measurement); \
    } name SEC(".maps")

#endif

#if TRACEOS_SCHEDULER
MEASUREMENT_MAP(runnable);
MEASUREMENT_MAP(on_cpu);

static __always_inline int wake(struct task_struct *task, int is_new)
{
    struct identity id = {};
    if (lookup(task, &id)) {
        unsigned long long now = bpf_ktime_get_ns();
        remember(&runnable, &id, now, 1);
        emit(&id, TRACEOS_WAKE, now, 0, is_new, 0);
    }
    return 0;
}

SEC("raw_tp/sched_wakeup")
int sched_wake(struct bpf_raw_tracepoint_args *ctx)
{
    return wake((void *)ctx->args[0], 0);
}

SEC("raw_tp/sched_wakeup_new")
int sched_wake_new(struct bpf_raw_tracepoint_args *ctx)
{
    return wake((void *)ctx->args[0], 1);
}

SEC("raw_tp/sched_switch")
int sched_switch(struct bpf_raw_tracepoint_args *ctx)
{
    unsigned long long now = bpf_ktime_get_ns();
    struct identity previous = {}, next = {};
    struct measurement value = {};
    if (lookup((void *)ctx->args[1], &previous)) {
        if (take(&on_cpu, &previous, &value) && now >= value.at_ns)
            emit(&previous, TRACEOS_ON_CPU, now, now - value.at_ns, 0, 0);
        if (ctx->args[0] || !((unsigned int)ctx->args[3]))
            remember(&runnable, &previous, now, 2);
    }
    if (lookup((void *)ctx->args[2], &next)) {
        if (take(&runnable, &next, &value) && now >= value.at_ns)
            emit(&next, TRACEOS_RUNNABLE, now, now - value.at_ns, value.detail, 0);
        remember(&on_cpu, &next, now, 0);
    }
    return 0;
}

SEC("raw_tp/sched_migrate_task")
int sched_migrate(struct bpf_raw_tracepoint_args *ctx)
{
    struct identity id = {};
    if (lookup((void *)ctx->args[0], &id))
        emit(&id, TRACEOS_MIGRATE, bpf_ktime_get_ns(), 0, (int)ctx->args[1], 0);
    return 0;
}

SEC("raw_tp/sched_process_exit")
int sched_exit(struct bpf_raw_tracepoint_args *ctx)
{
    struct identity id = {};
    if (lookup((void *)ctx->args[0], &id)) {
        struct measurement value = {};
        unsigned long long now = bpf_ktime_get_ns();
        bpf_map_delete_elem(&runnable, &id.key);
        if (take(&on_cpu, &id, &value) && now >= value.at_ns)
            emit(&id, TRACEOS_ON_CPU, now, now - value.at_ns, 0, 0);
        emit(&id, TRACEOS_TASK_EXIT, now, 0, 0, 0);
    }
    return 0;
}

#elif TRACEOS_SYSCALLS
MEASUREMENT_MAP(inflight);

/* sys_exit executes on one CPU. Read the per-CPU maxima only after detaching. */
struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, 1);
    __type(key, unsigned int);
    __type(value, unsigned long long);
} unmatched_time SEC(".maps");

SEC("raw_tp/sys_enter")
int syscall_enter(struct bpf_raw_tracepoint_args *ctx)
{
    struct identity id = {};
    int number = (int)ctx->args[1];
    if (number >= 0 && lookup((void *)bpf_get_current_task(), &id)) {
        increment(TRACEOS_SYSCALL_ENTRIES);
        remember(&inflight, &id, bpf_ktime_get_ns(), number);
    }
    return 0;
}

SEC("raw_tp/sys_exit")
int syscall_exit(struct bpf_raw_tracepoint_args *ctx)
{
    struct identity id = {};
    if (lookup((void *)bpf_get_current_task(), &id)) {
        struct measurement value = {};
        unsigned long long now = bpf_ktime_get_ns();
        if (!take(&inflight, &id, &value) || now < value.at_ns) {
            unsigned int zero = 0;
            unsigned long long *last = bpf_map_lookup_elem(&unmatched_time, &zero);
            if (last)
                *last = now;
            else
                increment(TRACEOS_STATE_FAILURES);
            increment(TRACEOS_UNPAIRED_EXITS);
            return 0;
        }
        long result = (long)ctx->args[1];
        int error = result < 0 && result >= -4095 ? (int)-result : 0;
        emit(&id, TRACEOS_SYSCALL, now, now - value.at_ns, value.detail, error);
    }
    return 0;
}

SEC("raw_tp/sched_process_exit")
int syscall_cleanup(struct bpf_raw_tracepoint_args *ctx)
{
    struct identity id = {};
    if (lookup((void *)ctx->args[0], &id))
        bpf_map_delete_elem(&inflight, &id.key);
    return 0;
}
#elif TRACEOS_BLOCK
struct {
    __uint(type, BPF_MAP_TYPE_PERCPU_ARRAY);
    __uint(max_entries, TRACEOS_BLOCK_DIAG_COUNT);
    __type(key, unsigned int);
    __type(value, unsigned long long);
} block_diagnostics SEC(".maps");

static __always_inline void block_count(unsigned int kind)
{
    unsigned long long *counter = bpf_map_lookup_elem(&block_diagnostics, &kind);
    if (counter)
        __sync_fetch_and_add(counter, 1);
}

struct bio_origin {
    unsigned long long root_key;
    unsigned int operation;
    unsigned int lifetimes;
    unsigned int submitted_bytes;
    unsigned int direct_complete;
    struct identity id;
    unsigned long long submitted_at;
};

struct block_dispatch {
    unsigned long long bio_key;
    unsigned long long submitted_at;
    unsigned long long issued_at;
    unsigned int operation;
};

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 8192);
    __type(key, unsigned long long);
    __type(value, struct bio_origin);
} origins SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 8192);
    __type(key, unsigned long long);
    __type(value, struct block_dispatch);
} dispatches SEC(".maps");

/* Only live, explicitly observed object relationships can carry a submitter. */
static __always_inline struct bio_origin *live_origin(unsigned long long key)
{
    struct bio_origin *origin = bpf_map_lookup_elem(&origins, &key);
    if (!origin || origin->root_key == key)
        return origin;
    struct bio_origin *root = bpf_map_lookup_elem(&origins, &origin->root_key);
    if (!root || root->root_key != origin->root_key || root->submitted_at != origin->submitted_at)
        return 0;
    return origin;
}

static __always_inline int link_child(unsigned long long parent, unsigned long long child,
                                      unsigned int counter)
{
    if (!child || child == parent)
        return 0;
    struct bio_origin *origin = live_origin(parent);
    if (!origin || !origin->lifetimes)
        return 0;
    struct bio_origin copy = *origin;
    if (bpf_map_update_elem(&origins, &child, &copy, BPF_NOEXIST))
        increment(TRACEOS_STATE_FAILURES);
    else
        block_count(counter);
    return 0;
}

SEC("fexit/bio_alloc_clone")
int block_clone(unsigned long long *ctx)
{
    return link_child(ctx[1], ctx[4], TRACEOS_BLOCK_DIAG_CLONE_LINKED);
}

struct dm_crypt_io___traceos {
    struct bio *base_bio;
} __attribute__((preserve_access_index));

SEC("fexit/crypt_alloc_buffer")
int block_crypt_buffer(unsigned long long *ctx)
{
    struct dm_crypt_io___traceos *io = (void *)ctx[0];
    return link_child((unsigned long long)BPF_CORE_READ(io, base_bio), ctx[2],
                      TRACEOS_BLOCK_DIAG_CRYPT_BUFFER_LINKED);
}

SEC("fentry/bio_init")
int block_bio_init(unsigned long long *ctx)
{
    unsigned long long key = ctx[0];
    bpf_map_delete_elem(&origins, &key);
    return 0;
}

SEC("fentry/bio_uninit")
int block_bio_uninit(unsigned long long *ctx)
{
    unsigned long long key = ctx[0];
    bpf_map_delete_elem(&origins, &key);
    return 0;
}

// Drop provenance even on an early put. A live object may lose coverage,
// but an aborted child must never leave an owner on a recycled address.
SEC("fentry/bio_put")
int block_bio_put(unsigned long long *ctx)
{
    unsigned long long key = ctx[0];
    bpf_map_delete_elem(&origins, &key);
    return 0;
}

/* Both paths must claim the same live submission before reporting it. */
static __always_inline int finish_original(unsigned long long key, struct bio_origin *origin)
{
    if (!origin || !origin->lifetimes || origin->root_key != key)
        return 0;
    struct bio_origin value = *origin;
    if (bpf_map_delete_elem(&origins, &key))
        return 0;
    unsigned long long now = bpf_ktime_get_ns();
    if (value.operation <= 1 && now > value.submitted_at) {
        unsigned char status = 0;
        if (BPF_CORE_READ_INTO(&status, (struct bio *)key, bi_status)) {
            increment(TRACEOS_STATE_FAILURES);
            return 0;
        }
        emit(&value.id, TRACEOS_ORIGINAL_BIO_COMPLETE, now, now - value.submitted_at,
             value.operation, status);
    }
    return 0;
}

SEC("raw_tp/block_bio_complete")
int block_original_complete(struct bpf_raw_tracepoint_args *ctx)
{
    unsigned long long key = ctx->args[1];
    return finish_original(key, bpf_map_lookup_elem(&origins, &key));
}

SEC("fentry/submit_bio")
int block_submit(unsigned long long *ctx)
{
    unsigned long long key = ctx[0];
    if (!key)
        return 0;

    bpf_map_delete_elem(&origins, &key);
    struct bio_origin origin = {.root_key = key};
    if (!lookup((void *)bpf_get_current_task(), &origin.id))
        return 0;
    block_count(TRACEOS_BLOCK_DIAG_SUBMIT_SELECTED);
    unsigned int zero = 0;
    struct traceos_config *config = bpf_map_lookup_elem(&configuration, &zero);
    origin.lifetimes = config && config->block_lifetimes;
    origin.operation = BPF_CORE_READ((struct bio *)key, bi_opf) & 255;
    origin.submitted_at = bpf_ktime_get_ns();
    origin.submitted_bytes = BPF_CORE_READ((struct bio *)key, bi_iter.bi_size);
    if (bpf_map_update_elem(&origins, &key, &origin, BPF_ANY))
        increment(TRACEOS_STATE_FAILURES);
    else
        block_count(TRACEOS_BLOCK_DIAG_SUBMIT_SAVED);
    return 0;
}

SEC("raw_tp/block_bio_queue")
int block_bio_queue(struct bpf_raw_tracepoint_args *ctx)
{
    unsigned long long key = ctx->args[0];
    if (bpf_map_lookup_elem(&origins, &key)) {
        block_count(TRACEOS_BLOCK_DIAG_QUEUE_MATCHED);
    } else {
        struct identity id = {};
        if (lookup((void *)bpf_get_current_task(), &id))
            block_count(TRACEOS_BLOCK_DIAG_QUEUE_SELECTED_WITHOUT_ORIGIN);
    }
    return 0;
}

/* bi_integrity is optional in the target kernel's struct bio. */
struct bio___traceos_integrity {
    struct bio_integrity_payload *bi_integrity;
} __attribute__((preserve_access_index));

static __always_inline int direct_end_ready(struct bio *bio)
{
    /* A chained BIO can enter bio_endio more than once. Integrity
     * verification can also defer completion beyond this call. */
    if (BPF_CORE_READ(bio, __bi_remaining.counter) != 1)
        return 0;
    struct bio___traceos_integrity *view = (void *)bio;
    if (bpf_core_field_exists(view->bi_integrity)) {
        struct bio_integrity_payload *payload = 0;
        if (BPF_CORE_READ_INTO(&payload, view, bi_integrity) || payload)
            return 0;
    }
    return 1;
}

SEC("fentry/bio_endio")
int block_bio_end(unsigned long long *ctx)
{
    unsigned long long key = ctx[0];
    struct bio_origin *origin = bpf_map_lookup_elem(&origins, &key);
    if (origin) {
        if (origin->root_key == key)
            block_count(TRACEOS_BLOCK_DIAG_BIO_END_MATCHED);
        if (!origin->lifetimes || origin->root_key != key)
            bpf_map_delete_elem(&origins, &key);
        /* blk-mq can clear BIO_TRACE_COMPLETION before bio_endio.
         * Only a fully paired, direct root can use this fallback. */
        else if (origin->direct_complete && direct_end_ready((struct bio *)key))
            return finish_original(key, origin);
    }
    return 0;
}

SEC("raw_tp/block_rq_issue")
int block_issue(struct bpf_raw_tracepoint_args *ctx)
{
    unsigned long long request_key = ctx->args[0];
    struct request *request = (void *)request_key;
    if (bpf_map_lookup_elem(&dispatches, &request_key))
        bpf_map_delete_elem(&dispatches, &request_key);
    struct bio *bio = BPF_CORE_READ(request, bio);
    unsigned long long bio_key = (unsigned long long)bio;
    struct bio_origin *origin = live_origin(bio_key);
    unsigned long long tail = (unsigned long long)BPF_CORE_READ(request, biotail);
    if (bio_key != tail &&
        (origin || bpf_map_lookup_elem(&origins, &tail))) {
        block_count(TRACEOS_BLOCK_DIAG_ISSUE_MERGED_SELECTED);
        return 0;
    }
    if (!origin) {
        struct identity id = {};
        if (lookup((void *)bpf_get_current_task(), &id))
            block_count(TRACEOS_BLOCK_DIAG_ISSUE_SELECTED_WITHOUT_ORIGIN);
        return 0;
    }
    if (!bio || bio_key != tail)
        return 0;
    unsigned int operation = BPF_CORE_READ(request, cmd_flags) & 255;
    if (operation > 1) {
        block_count(TRACEOS_BLOCK_DIAG_ISSUE_OTHER_OP);
        return 0;
    }
    struct block_dispatch value = {
        .bio_key = bio_key, .submitted_at = origin->submitted_at,
        .issued_at = bpf_ktime_get_ns(), .operation = operation,
    };
    if (bpf_map_update_elem(&dispatches, &request_key, &value, BPF_ANY)) {
        increment(TRACEOS_STATE_FAILURES);
        return 0;
    }
    block_count(TRACEOS_BLOCK_DIAG_ISSUE_PAIRED);
    emit(&origin->id, TRACEOS_BLOCK_ISSUE, value.issued_at, 0, operation, 0);
    return 0;
}

SEC("raw_tp/block_rq_requeue")
int block_requeue(struct bpf_raw_tracepoint_args *ctx)
{
    unsigned long long key = ctx->args[0];
    if (bpf_map_delete_elem(&dispatches, &key) == 0)
        block_count(TRACEOS_BLOCK_DIAG_REQUEUE_PAIRED);
    return 0;
}

SEC("raw_tp/block_rq_complete")
int block_complete(struct bpf_raw_tracepoint_args *ctx)
{
    unsigned long long request_key = ctx->args[0];
    struct request *request = (void *)request_key;
    struct block_dispatch *stored = bpf_map_lookup_elem(&dispatches, &request_key);
    if (!stored)
        return 0;
    if ((unsigned int)ctx->args[2] < BPF_CORE_READ(request, __data_len)) {
        block_count(TRACEOS_BLOCK_DIAG_COMPLETE_PARTIAL);
        return 0;
    }
    struct block_dispatch value = *stored;
    bpf_map_delete_elem(&dispatches, &request_key);
    struct bio *bio = BPF_CORE_READ(request, bio);
    if ((unsigned long long)bio != value.bio_key || bio != BPF_CORE_READ(request, biotail)) {
        block_count(TRACEOS_BLOCK_DIAG_COMPLETE_IDENTITY_MISMATCH);
        return 0;
    }
    struct bio_origin *origin = live_origin(value.bio_key);
    unsigned long long now = bpf_ktime_get_ns();
    if (!origin || origin->submitted_at != value.submitted_at || now < value.issued_at) {
        block_count(TRACEOS_BLOCK_DIAG_COMPLETE_IDENTITY_MISMATCH);
        return 0;
    }
    if (origin->root_key != value.bio_key)
        block_count(TRACEOS_BLOCK_DIAG_DESCENDANT_PAIRED);
    else if (origin->lifetimes && origin->operation == value.operation &&
             origin->submitted_bytes && origin->submitted_bytes == (unsigned int)ctx->args[2] &&
             origin->submitted_bytes == BPF_CORE_READ(request, __data_len))
        origin->direct_complete = 1;
    block_count(TRACEOS_BLOCK_DIAG_COMPLETE_PAIRED);
    emit(&origin->id, TRACEOS_BLOCK_COMPLETE, now, now - value.issued_at,
         value.operation, (int)ctx->args[1]);
    return 0;
}

#elif TRACEOS_TCP
static __always_inline int tcp_activity(struct tcp_sock *socket, int direction)
{
    struct identity id = {};
    if (socket && lookup((void *)bpf_get_current_task(), &id)) {
        unsigned int srtt_us = BPF_CORE_READ(socket, srtt_us) >> 3;
        unsigned int retransmits = BPF_CORE_READ(socket, total_retrans);
        emit(&id, TRACEOS_TCP_ACTIVITY, bpf_ktime_get_ns(), (unsigned long long)srtt_us * 1000,
             direction, (int)retransmits);
    }
    return 0;
}

SEC("fentry/tcp_sendmsg")
int tcp_send(unsigned long long *ctx)
{
    return tcp_activity((void *)ctx[0], 1);
}

SEC("fentry/tcp_recvmsg")
int tcp_receive(unsigned long long *ctx)
{
    return tcp_activity((void *)ctx[0], 2);
}

#endif

char LICENSE[] SEC("license") = "GPL";
