#include <atomic>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <thread>

#include <fcntl.h>
#include <linux/futex.h>
#include <sched.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

namespace {

void traffic(int repetitions)
{
    for (int call = 0; call < repetitions; ++call) {
        if (syscall(SYS_getppid) < 0) {
            std::abort();
        }
    }
    if (repetitions > 200) {
        return;
    }
    if (syscall(SYS_close, -1) != -1 || errno != EBADF) {
        std::abort();
    }

    int futex = 0;
    const timespec delay{0, 2'000'000};
    if (syscall(SYS_futex, &futex, FUTEX_WAIT_PRIVATE, 0, &delay, nullptr, 0) != -1 ||
        errno != ETIMEDOUT) {
        std::abort();
    }
    for (int sleep = 0; sleep < 5; ++sleep) {
        if (syscall(SYS_nanosleep, &delay, nullptr) != 0) {
            std::abort();
        }
    }

    const char byte = 'x';
    auto* file = std::tmpfile();
    if (!file || pwrite(fileno(file), &byte, 1, 0) != 1 || fsync(fileno(file)) != 0 ||
        std::fclose(file) != 0) {
        std::abort();
    }
    int sockets[2]{};
    char received{};
    if (socketpair(AF_UNIX, SOCK_DGRAM, 0, sockets) != 0 ||
        syscall(SYS_sendto, sockets[0], &byte, 1, 0, nullptr, 0) != 1 ||
        syscall(SYS_recvfrom, sockets[1], &received, 1, 0, nullptr, nullptr) != 1 ||
        received != byte) {
        std::abort();
    }
    close(sockets[0]);
    close(sockets[1]);
}

int affinity_path()
{
    cpu_set_t allowed{};
    if (sched_getaffinity(0, sizeof(allowed), &allowed) != 0) {
        return 0;
    }
    int moved = 0;
    for (int cpu = 0; cpu < CPU_SETSIZE && moved < 2; ++cpu) {
        if (CPU_ISSET(cpu, &allowed)) {
            cpu_set_t one{};
            CPU_SET(cpu, &one);
            if (sched_setaffinity(0, sizeof(one), &one) == 0) {
                ++moved;
            }
        }
    }
    return moved == 2;
}

} // namespace

int main()
{
    std::atomic<long> tid{};
    std::atomic<int> repeat{};
    std::atomic<bool> finished{};
    int moved = 0;
    std::jthread worker([&] {
        tid.store(syscall(SYS_gettid));
        tid.notify_one();
        repeat.wait(0);
        if (repeat.load() > 0) {
            traffic(repeat.load());
            if (repeat.load() <= 200) {
                moved = affinity_path();
                std::jthread child([] { sched_yield(); });
            }
        }
        finished.store(true);
        finished.notify_one();
    });
    tid.wait(0);
    std::cout << getpid() << ' ' << tid.load() << ' ' << SYS_getppid << '\n' << std::flush;
    int count = 0;
    if (!(std::cin >> count) || count <= 0) {
        repeat.store(-1);
        repeat.notify_one();
        return 1;
    }
    repeat.store(count);
    repeat.notify_one();
    if (count <= 200) {
        traffic(count);
    }
    finished.wait(false);
    std::cout << "migration=" << moved << '\n';
}
