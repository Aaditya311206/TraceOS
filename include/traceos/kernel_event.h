/* SPDX-License-Identifier: MIT */
#ifndef TRACEOS_KERNEL_EVENT_H
#define TRACEOS_KERNEL_EVENT_H

enum traceos_kind {
    TRACEOS_WAKE = 1,
    TRACEOS_RUNNABLE,
    TRACEOS_ON_CPU,
    TRACEOS_MIGRATE,
    TRACEOS_SYSCALL,
    TRACEOS_TASK_EXIT,
    TRACEOS_BLOCK_ISSUE,
    TRACEOS_BLOCK_COMPLETE,
    TRACEOS_TCP_ACTIVITY,
    TRACEOS_ORIGINAL_BIO_COMPLETE,
};

enum traceos_counter {
    TRACEOS_EMITTED,
    TRACEOS_RING_DROPS,
    TRACEOS_STATE_FAILURES,
    TRACEOS_SYSCALL_ENTRIES,
    TRACEOS_UNPAIRED_EXITS,
    TRACEOS_COUNT,
};

enum traceos_block_diagnostic {
    TRACEOS_BLOCK_DIAG_SUBMIT_SELECTED,
    TRACEOS_BLOCK_DIAG_SUBMIT_SAVED,
    TRACEOS_BLOCK_DIAG_QUEUE_MATCHED,
    TRACEOS_BLOCK_DIAG_QUEUE_SELECTED_WITHOUT_ORIGIN,
    TRACEOS_BLOCK_DIAG_ISSUE_SELECTED_WITHOUT_ORIGIN,
    TRACEOS_BLOCK_DIAG_ISSUE_MERGED_SELECTED,
    TRACEOS_BLOCK_DIAG_ISSUE_OTHER_OP,
    TRACEOS_BLOCK_DIAG_ISSUE_PAIRED,
    TRACEOS_BLOCK_DIAG_REQUEUE_PAIRED,
    TRACEOS_BLOCK_DIAG_COMPLETE_PARTIAL,
    TRACEOS_BLOCK_DIAG_COMPLETE_IDENTITY_MISMATCH,
    TRACEOS_BLOCK_DIAG_COMPLETE_PAIRED,
    TRACEOS_BLOCK_DIAG_BIO_END_MATCHED,
    TRACEOS_BLOCK_DIAG_CLONE_LINKED,
    TRACEOS_BLOCK_DIAG_CRYPT_BUFFER_LINKED,
    TRACEOS_BLOCK_DIAG_DESCENDANT_PAIRED,
    TRACEOS_BLOCK_DIAG_COUNT,
};

struct traceos_key {
    unsigned int tgid;
    unsigned int tid;
};

struct traceos_selection {
    unsigned long long leader_ticks;
    unsigned long long task_ticks;
};

struct traceos_config {
    unsigned long long namespace_inode;
    unsigned long long nanoseconds_per_tick;
    unsigned int by_thread;
    unsigned int enabled;
    unsigned int block_lifetimes;
};

struct traceos_event {
    unsigned long long ts_ns;
    unsigned long long duration_ns;
    unsigned long long task_start_ns;
    unsigned int tgid;
    unsigned int tid;
    unsigned int cpu;
    unsigned int kind;
    int detail;
    int error_number;
};

#ifdef __cplusplus
static_assert(sizeof(traceos_event) == 48);
#else
_Static_assert(sizeof(struct traceos_event) == 48, "unexpected ring event ABI");
#endif

#endif
