#include "wire.hpp"
#include <fcntl.h>
#include <sched.h>
#include <sys/syscall.h>
#include <atomic>
#include <csignal>
#include <iostream>
#include <mutex>
#include <optional>
#include <thread>
#include <vector>

using namespace demo;
namespace {
volatile std::sig_atomic_t interrupted=0;
void stop(int) { interrupted=1; }

class Table {
    std::array<Page,64> data_;
    std::optional<Fd> disk_;
    static void exact(ssize_t rc) {
        if (rc<0) check(-1,"direct I/O");
        if (rc!=static_cast<ssize_t>(sizeof(Page))) throw std::runtime_error("short direct I/O");
    }
public:
    Table(bool use_disk,const std::string& directory) {
        if (use_disk) disk_.emplace(::open(directory.c_str(),O_TMPFILE|O_DIRECT|O_RDWR|O_CLOEXEC,0600));
        for (size_t k=0;k<data_.size();++k) {
            data_[k]=page(k);
            if (disk_) exact(::pwrite(disk_->get(),&data_[k],sizeof(Page),k*sizeof(Page)));
        }
        if (disk_) {
            check(::fsync(disk_->get()),"sync fixture");
            for (size_t k=0;k<data_.size();++k) {
                Page readback;
                read(k,readback);
                if (readback.words!=data_[k].words) throw std::runtime_error("direct readback mismatch");
                data_[k]=readback;
            }
        }
    }
    const Page& cached(uint32_t key) const { return data_.at(key); }
    void read(uint32_t key,Page& p) const {
        exact(::pread(disk_.value().get(),&p,sizeof(p),key*sizeof(Page)));
    }
};

struct Server {
    const std::string scenario;
    const bool inefficient;
    const int rounds;
    const int yield_every;
    const pid_t pid=getpid();
    Table table;
    std::mutex critical;
    std::atomic<unsigned long> completed{0}, failures{0};
    std::atomic<bool> storage_error{false};

    Server(std::string mode,bool bad,int reps,int cadence,const std::string& directory)
        : scenario(std::move(mode)),inefficient(bad),rounds(reps),yield_every(cadence),table(scenario=="disk",directory) {}

    void serve(int fd) {
        const auto deadline=Clock::now()+1500ms;
        const auto [kind,key]=receive(fd,deadline);
        if (kind!=request || key>=64) throw std::runtime_error("invalid request");
        if (scenario=="network" && inefficient) {
            for (uint32_t seq=0;seq<4;++seq) {
                send_frame(fd,challenge,seq,deadline);
                if (receive(fd,deadline)!=Frame{acknowledge,seq}) throw std::runtime_error("bad peer reply");
            }
        }
        if (scenario=="syscall") {
            const int checks=inefficient ? 96 : 1;
            for (int i=0;i<checks;++i)
                if (::syscall(SYS_getpid)!=pid) throw std::runtime_error("process identity changed");
        }
        uint32_t result=2166136261U;
        {
            std::unique_lock guard(critical,std::defer_lock);
            if (scenario=="lock" && inefficient) guard.lock();
            if (scenario=="lock") std::this_thread::sleep_for(6ms);
            Page buf;
            const Page* input=&table.cached(key);
            for (int i=0;i<rounds;++i) {
                if (scenario=="disk" && inefficient) {
                    try { table.read(key,buf); }
                    catch (const std::exception&) { storage_error=true; throw; }
                    input=&buf;
                }
                result=fold(*input,result);
                if (scenario=="schedule" && inefficient && (i+1)%yield_every==0) ::sched_yield();
            }
        }
        send_frame(fd,response,result,deadline);
        ++completed;
    }
};
int run(int argc,char** argv) {
    Options opts(argc,argv);
    auto scenario=opts.take("--scenario","cpu");
    auto variant=opts.take("--variant","corrected");
    const int workers=opts.number("--workers",4,1,32);
    const int port=opts.number("--port",0,0,65535);
    const int rounds=opts.number("--rounds",48,1,512);
    const int cadence=opts.number("--yield-every",1,1,512);
    const int lifetime=opts.number("--lifetime",60,1,600);
    const auto dir=opts.take("--data-dir","/var/tmp");
    opts.finish();
    const std::array<std::string,6> names{"cpu","lock","syscall","disk","schedule","network"};
    if (std::find(names.begin(),names.end(),scenario)==names.end() ||
        (variant!="corrected" && variant!="inefficient")) throw std::invalid_argument("unknown scenario or variant");
    Server server(scenario,variant=="inefficient",rounds,cadence,dir);
    Fd listener(::socket(AF_INET,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0));
    auto addr=loopback(port);
    check(::bind(listener.get(),reinterpret_cast<sockaddr*>(&addr),sizeof(addr)),"bind loopback");
    check(::listen(listener.get(),64),"listen");
    socklen_t len=sizeof(addr);
    check(::getsockname(listener.get(),reinterpret_cast<sockaddr*>(&addr),&len),"getsockname");
    std::signal(SIGTERM,stop);
    std::signal(SIGINT,stop);
    std::atomic<bool> broken=false;
    std::vector<std::jthread> pool;
    for (int i=0;i<workers;++i) {
        pool.emplace_back([&](std::stop_token token) {
            while (!token.stop_requested() && !broken.load()) {
                pollfd poller{listener.get(),POLLIN,0};
                int ready=::poll(&poller,1,50);
                if (ready==0 || (ready<0 && errno==EINTR)) continue;
                if (ready<0) { broken=true; break; }
                int client=::accept4(listener.get(),nullptr,nullptr,SOCK_CLOEXEC|SOCK_NONBLOCK);
                if (client<0) {
                    if (errno==EAGAIN || errno==EWOULDBLOCK || errno==EINTR || errno==ECONNABORTED) continue;
                    broken=true;
                    break;
                }
                Fd connection(client);
                try { server.serve(connection.get()); }
                catch (const std::exception& e) {
                    if (server.failures.fetch_add(1)<3) std::cerr<<e.what()<<'\n';
                }
            }
        });
    }
    const int rivals=scenario=="cpu" && server.inefficient ? 3 : (scenario=="schedule" ? 1 : 0);
    for (int i=0;i<rivals;++i) {
        pool.emplace_back([](std::stop_token token) {
            std::atomic<uint32_t> sink{0};
            uint32_t value=1;
            while (!token.stop_requested()) {
                for (int n=0;n<1024;++n) value=value*1664525U+1013904223U;
                sink.store(value,std::memory_order_relaxed);
            }
        });
    }
    std::cout<<"{\"port\":"<<ntohs(addr.sin_port)<<",\"pid\":"<<server.pid<<"}"<<std::endl;
    auto end=Clock::now()+std::chrono::seconds(lifetime);
    while (!interrupted && !broken.load() && Clock::now()<end) std::this_thread::sleep_for(20ms);
    for (auto& t:pool) t.request_stop();
    pool.clear();
    std::cout<<"{\"completed\":"<<server.completed.load()<<",\"failed\":"<<server.failures.load()<<"}\n";
    return broken || server.storage_error ? 1 : 0;
}
}
int main(int argc,char** argv) {
    try { return run(argc,argv); }
    catch (const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
