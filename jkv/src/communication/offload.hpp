#pragma once
// Opt-in, read-only after initialization. Cooperative scheduling at GET boundaries.
// All sockets, the ready list and the LWW store are owned by this thread.
#include <algorithm>
#include <ctime>
#include <sstream>
#include <stdexcept>
#include <vector>
#include "zmq_server.h"

extern "C" uint32_t t4_work(uint32_t count, uint32_t x);

namespace offload {
constexpr size_t batch = 32, backlog = batch / 2;

inline int64_t cpu_ns() {
    timespec t{};
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t)) throw std::runtime_error("cpu clock");
    return int64_t(t.tv_sec) * 1000000000 + t.tv_nsec;
}

struct Task {
    Request req;
    int64_t dispatch = 0, compute = 0, d = 0, overhead = 0;
    unsigned depth = 0, loops = 0;
    uint32_t state = 0;
    std::string next;
    std::vector<std::pair<std::string,ValueWithVersion_t>> reads;
    bool eligible = false;

    bool parse() {
        if (req.reqtype()!=Request::FUNC) return true;
        eligible = req.key()=="asfp";
        if (!eligible && req.key()!="walk" && req.key()!="calibrate" && req.key()!="scan") return false;
        std::istringstream in(req.payload().value());
        std::string extra;
        return (in >> next >> depth >> loops >> state >> d >> overhead) && !(in >> extra)
            && next.rfind("ring-",0)==0 && depth>0 && depth<=16 && loops<=500000
            && d>0 && d<=100000000 && overhead>=0 && overhead<=100000000;
    }

    bool pushable() const {
        // Keep S if c < n*D - (D+I). Only old, unfinished invocations qualify.
        return eligible && !reads.empty() && reads.size()<depth &&
               compute >= (static_cast<int64_t>(reads.size())-1)*d-overhead;
    }

    void reply(zmq::socket_t& tx, bool push, size_t old, size_t fresh,
               int64_t prior, int64_t poll) const {
        Response out;
        zmqutil::build_response(out,Response::FUNC,req.key(),std::nullopt,true,req.client_id());
        out.mutable_payload()->set_value(fmt::format("{} {} {} {} {} {} {} {} {}",
            push?"push":"done",next,state,reads.size(),compute,old,fresh,prior,poll));
        if (push) {
            for (const auto& [key,v] : reads) {
                auto* entry = out.add_update_set();
                entry->set_key(key);
                entry->set_value(v.first);
                entry->set_version(v.second);
            }
        }
        zmqutil::send_msg(out,tx);
    }

    // A quantum consists of one dependent GET and genuine arithmetic.
    bool advance(AbstractKVStore& store, zmq::socket_t& tx) {
        bool ok = false;
        if (req.reqtype()==Request::FUNC && req.key()!="calibrate") {
            auto v = store.get(next,ok);
            if (!ok || v.first.size()!=100 || v.second!=1) throw std::runtime_error("ring");
            reads.emplace_back(next,std::move(v));
            auto t = cpu_ns();
            // In the optional scan, the first value encodes the total list length.
            // The caller supplies an upper bound only, never the observed length.
            if (reads.size()==1 && req.key()=="scan") {
                unsigned length = reads.front().second.first[9]-'0';
                if (!length || length>depth) throw std::runtime_error("invalid scan length");
                depth = length;
            }
            next = reads.back().second.first.substr(0,9);
            state = t4_work(loops,state ^ static_cast<uint32_t>(std::stoul(next.substr(5))));
            compute += cpu_ns()-t;
            if (reads.size()<depth) return false;
            reply(tx,false,0,0,0,0);
            return true;
        }
        Response out;
        const auto t = cpu_ns();
        if (req.reqtype()==Request::GET) {
            auto val = store.get(req.key(),ok);
            zmqutil::build_response(out,Response::GET,req.key(),val,ok,req.client_id());
        } else if (req.reqtype()==Request::PUT && req.key().rfind("ring-",0)==0) {
            ok = store.put(req.key(),{req.payload().value(),req.payload().version()});
            zmqutil::build_response(out,Response::PUT,req.key(),std::nullopt,ok,req.client_id());
        } else if (req.reqtype()==Request::FUNC && req.key()=="calibrate") {
            zmqutil::build_response(out,Response::FUNC,req.key(),std::nullopt,true,req.client_id());
        } else throw std::runtime_error("unsupported request in offload study");
        // GET and no-op invocation share the dispatch and reply construction timer.
        auto elapsed = dispatch+cpu_ns()-t;
        out.add_update_set()->set_version(elapsed);
        zmqutil::send_msg(out,tx);
        return true;
    }
};

inline void serve(AbstractKVStore& store, zmq::socket_t& rx, zmq::socket_t& tx) {
    std::vector<Task> ready;
    int64_t prior = 0;
    for (;;) {
        const auto old = ready.size();
        const auto t = cpu_ns();
        for (size_t i=0; i<batch; ++i) {
            zmq::message_t msg;
            const auto before = cpu_ns();
            if (!rx.recv(msg,ready.empty()?zmq::recv_flags::none:zmq::recv_flags::dontwait)) break;
            ready.emplace_back();
            auto& task = ready.back();
            if (!task.req.ParseFromArray(msg.data(),msg.size()) || !task.parse())
                throw std::runtime_error("invalid offload RPC");
            task.dispatch = cpu_ns()-before;
        }
        const auto poll = cpu_ns()-t;
        const auto fresh = ready.size()-old;
        const bool overloaded = old>=backlog && fresh>=backlog && prior>poll;
        std::vector<Task> next;
        next.reserve(ready.size());
        const auto service = cpu_ns();
        for (size_t i=0; i<ready.size(); ++i) {
            auto& task = ready[i];
            if (overloaded && i<old && task.pushable()) {
                task.reply(tx,true,old,fresh,prior,poll);
            } else if (!task.advance(store,tx)) {
                next.push_back(std::move(task));
            }
        }
        prior = cpu_ns()-service;
        ready.swap(next);
    }
}
} // namespace offload
