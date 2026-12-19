#include "wire.hpp"
#include <ctime>
#include <iostream>
#include <thread>
#include <vector>

using namespace demo;
namespace {
int64_t monotonic_ns() {
    timespec t{};
    check(::clock_gettime(CLOCK_MONOTONIC,&t),"monotonic clock");
    return static_cast<int64_t>(t.tv_sec)*1000000000+t.tv_nsec;
}
struct Lane {
    std::vector<int64_t> latencies;
    int failures=0, mismatches=0;
    uint64_t key_mask=0, peer_ack_count=0;
    int deadline_failures=0;
    int64_t failed_elapsed_ns=0, peer_ack_delay_ns=0;
};
uint32_t lookup(int port,uint32_t key,int ack_us,Lane& lane) {
    auto deadline=Clock::now()+1s;
    Fd fd(::socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0));
    auto addr=loopback(port);
    if (::connect(fd.get(),reinterpret_cast<sockaddr*>(&addr),sizeof(addr))<0) {
        if (errno!=EINPROGRESS) check(-1,"connect");
        wait_socket(fd.get(),POLLOUT,deadline);
        int error=0;
        socklen_t n=sizeof(error);
        check(::getsockopt(fd.get(),SOL_SOCKET,SO_ERROR,&error,&n),"connect status");
        if (error) throw std::system_error(error,std::generic_category(),"connect");
    }
    send_frame(fd.get(),request,key,deadline);
    for (uint32_t seq=0;seq<=4;++seq) {
        auto [kind,value]=receive(fd.get(),deadline);
        if (kind==response) return value;
        if (kind!=challenge || value!=seq || seq==4) throw std::runtime_error("invalid server frame");
        auto pause=monotonic_ns();
        std::this_thread::sleep_for(std::chrono::microseconds(ack_us));
        lane.peer_ack_delay_ns+=monotonic_ns()-pause;
        ++lane.peer_ack_count;
        send_frame(fd.get(),acknowledge,seq,deadline);
    }
    throw std::runtime_error("missing reply");
}
int run(int argc,char** argv) {
    Options opts(argc,argv);
    int port=opts.number("--port",0,1,65535);
    int rate=opts.number("--rate",240,1,2000);
    int lanes=opts.number("--concurrency",8,1,32);
    int duration=opts.number("--duration-ms",2000,100,15000);
    int rounds=opts.number("--rounds",48,1,512);
    int ack_us=opts.number("--ack-us",1500,0,10000);
    opts.finish();
    std::array<uint32_t,64> answers{};
    for (size_t k=0;k<answers.size();++k) answers[k]=expected(k,rounds);
    const int slots=(rate*duration+999)/1000;
    const int64_t start=monotonic_ns()+50000000;
    const int64_t end=start+static_cast<int64_t>(duration)*1000000;
    const int64_t lane_period=1000000000LL*lanes/rate;
    std::vector<Lane> samples(lanes);
    std::vector<std::jthread> clients;
    for (int lane=0;lane<lanes;++lane) {
        clients.emplace_back([&,lane] {
            auto& s=samples[lane];
            for (int slot=lane;slot<slots;slot+=lanes) {
                int64_t due=start+static_cast<int64_t>(slot)*1000000000/rate;
                auto now=monotonic_ns();
                if (now<due) std::this_thread::sleep_for(std::chrono::nanoseconds(due-now));
                auto sent=monotonic_ns();
                if (sent>=end || sent-due>=lane_period) continue;
                auto key=static_cast<uint32_t>(slot%64);
                try {
                    if (lookup(port,key,ack_us,s)!=answers[key]) { ++s.mismatches; continue; }
                    s.latencies.push_back(monotonic_ns()-sent);
                    s.key_mask|=uint64_t{1}<<key;
                } catch (const Deadline&) {
                    ++s.deadline_failures;
                    ++s.failures;
                    s.failed_elapsed_ns+=monotonic_ns()-sent;
                } catch (const std::exception&) {
                    ++s.failures;
                    s.failed_elapsed_ns+=monotonic_ns()-sent;
                }
            }
        });
    }
    clients.clear();
    const auto finish=std::max(end,monotonic_ns());
    int failed=0,wrong=0;
    size_t completed=0;
    uint64_t keys=0, ack_count=0;
    int deadlines=0;
    int64_t ack_delay=0, failed_elapsed=0;
    for (const auto& lane:samples) {
        failed+=lane.failures;
        deadlines+=lane.deadline_failures;
        failed_elapsed+=lane.failed_elapsed_ns;
        ack_count+=lane.peer_ack_count;
        ack_delay+=lane.peer_ack_delay_ns;
        wrong+=lane.mismatches;
        completed+=lane.latencies.size();
        keys|=lane.key_mask;
    }
    auto attempted=static_cast<int>(completed)+failed+wrong;
    std::cout<<"{\"clock\":\"CLOCK_MONOTONIC\",\"start_ns\":"<<start<<",\"end_ns\":"<<finish
             <<",\"offered\":"<<slots<<",\"attempted\":"<<attempted<<",\"completed\":"<<completed
             <<",\"failed\":"<<failed+wrong<<",\"wrong_replies\":"<<wrong<<",\"missed_slots\":"<<slots-attempted
             <<",\"deadline_failures\":"<<deadlines<<",\"other_failures\":"<<failed-deadlines
             <<",\"failed_elapsed_ns\":"<<failed_elapsed<<",\"peer_ack_count\":"<<ack_count
             <<",\"peer_ack_delay_ns\":"<<ack_delay
             <<",\"verified_key_mask\":"<<keys<<",\"operations_per_s\":"<<completed*1e9/(finish-start)
             <<",\"request_latencies_ns\":[";
    bool first=true;
    for (const auto& lane:samples) for (auto ns:lane.latencies) {
        if (!first) std::cout<<',';
        std::cout<<ns;
        first=false;
    }
    std::cout<<"]}\n";
    return wrong ? 2 : 0;
}
}
int main(int argc,char** argv) {
    try { return run(argc,argv); }
    catch (const std::exception& e) { std::cerr<<e.what()<<'\n'; return 1; }
}
