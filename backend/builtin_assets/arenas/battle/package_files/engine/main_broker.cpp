
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <string>
#include <vector>

#include "defs.hpp"
#include "json.hpp"
#include "scenario.hpp"
#include "sim.hpp"

using namespace war;

static uint32_t rd_u32(const char* p) { uint32_t v; std::memcpy(&v, p, 4); return v; }
static uint16_t rd_u16(const char* p) { uint16_t v; std::memcpy(&v, p, 2); return v; }
static int16_t rd_i16(const char* p) { int16_t v; std::memcpy(&v, p, 2); return v; }
static float rd_f32(const char* p) { float v; std::memcpy(&v, p, 4); return v; }

static long long leading_tick(const std::string& s) {
    size_t i = 0;
    while (i < s.size() && (s[i] == ' ' || s[i] == '\t' || s[i] == '\r')) ++i;
    if (i >= s.size() || s[i] < '0' || s[i] > '9') return -1;
    long long v = 0;
    while (i < s.size() && s[i] >= '0' && s[i] <= '9' && v < 100000000) v = v * 10 + (s[i++] - '0');
    if (i < s.size() && s[i] != ' ' && s[i] != '\t' && s[i] != '\r') return -1;
    return v;
}

static std::vector<std::string> split_lines(const std::string& text) {
    std::vector<std::string> lines;
    size_t start = 0;
    while (start < text.size()) {
        size_t nl = text.find('\n', start);
        if (nl == std::string::npos) {
            std::string ln = text.substr(start);
            if (!ln.empty() && ln.back() == '\r') ln.pop_back();
            lines.push_back(std::move(ln));
            break;
        }
        std::string ln = text.substr(start, nl - start);
        if (!ln.empty() && ln.back() == '\r') ln.pop_back();
        lines.push_back(std::move(ln));
        start = nl + 1;
    }
    return lines;
}

// Convert .wrp binary into compact quantized JSON for gzip + Three.js viewer
static std::string wrp_to_compact_json(const std::string& wrp) {
    if (wrp.size() < 11 || std::memcmp(wrp.data(), "WARREPLAY1\n", 11) != 0) return "{}";
    size_t pos = 11;
    std::string meta_json = "{}", rslt_json = "{}";
    std::string frames_json; frames_json.reserve(wrp.size() * 2);
    frames_json = "[";
    std::string events_json = "[";
    bool first_frame = true, first_ev = true;
    char buf[256];
    while (pos + 8 <= wrp.size()) {
        std::string tag(wrp.data() + pos, 4);
        uint32_t len = rd_u32(wrp.data() + pos + 4);
        pos += 8;
        if (pos + len > wrp.size()) break;
        const char* data = wrp.data() + pos;
        if (tag == "META") {
            meta_json.assign(data, len);
        } else if (tag == "RSLT") {
            rslt_json.assign(data, len);
        } else if (tag == "EVNT") {
            if (len > 2) {
                if (!first_ev) events_json += ",";
                events_json.append(data + 1, len - 2);
                first_ev = false;
            }
        } else if (tag == "FRAM" && len >= 8) {
            uint32_t step = rd_u32(data);
            uint32_t cnt = rd_u32(data + 4);
            if (!first_frame) frames_json += ",";
            first_frame = false;
            std::snprintf(buf, sizeof(buf), "{\"s\":%u,\"o\":[", step);
            frames_json += buf;
            bool fo = true;
            for (uint32_t i = 0; i < cnt && 8 + (i + 1) * 32 <= len; ++i) {
                const char* r = data + 8 + i * 32;
                uint32_t id = rd_u32(r);
                uint8_t otype = uint8_t(r[4]);
                uint8_t state = uint8_t(r[5]);
                uint8_t flags = uint8_t(r[6]);
                uint8_t team = uint8_t(r[7]);
                uint16_t hp = rd_u16(r + 8);
                uint16_t aux = rd_u16(r + 10);
                int xi = int(std::lround(rd_f32(r + 12) * 100.0f));
                int yi = int(std::lround(rd_f32(r + 16) * 100.0f));
                int zi = int(std::lround(rd_f32(r + 20) * 100.0f));
                int qx = int(std::lround(double(rd_i16(r + 24)) * 1000.0 / 32767.0));
                int qy = int(std::lround(double(rd_i16(r + 26)) * 1000.0 / 32767.0));
                int qz = int(std::lround(double(rd_i16(r + 28)) * 1000.0 / 32767.0));
                int qw = int(std::lround(double(rd_i16(r + 30)) * 1000.0 / 32767.0));
                if (!fo) frames_json += ",";
                fo = false;
                std::snprintf(buf, sizeof(buf), "[%u,%u,%u,%u,%u,%u,%d,%d,%d,%d,%d,%d,%d,%u]",
                              id, otype, state, flags, team, hp, xi, yi, zi, qx, qy, qz, qw, aux);
                frames_json += buf;
            }
            frames_json += "]}";
        }
        pos += len;
    }
    frames_json += "]";
    events_json += "]";
    return "{\"meta\":" + meta_json + ",\"frames\":" + frames_json + ",\"events\":" + events_json + ",\"result\":" + rslt_json + "}";
}

struct SeatBotState {
    bool used = false;
    bool dead = false;
    std::string status = "ok";
    int dead_step = -1;
    int timeouts = 0;
    int invalid = 0;
};

int main(int argc, char** argv) {
    if (argc < 3 || std::string(argv[1]) != "run") {
        std::fprintf(stderr, "Usage: war_jolt run <scenario.json> [--deploy f]... [--names a,b] [--bot-seats 0,1] [--result out.json] [--replay out.json] [--rec-every K]\n");
        return 2;
    }
    sim_global_init();
    std::string map_path = argv[2];
    std::vector<std::string> deploys, names;
    std::vector<int> bot_seats;
    std::string result_path = "result.json", replay_path;
    int rec_every = 4; // 15 FPS
    for (int i = 3; i < argc; ++i) {
        std::string k = argv[i];
        if (k == "--deploy" && i + 1 < argc) deploys.push_back(argv[++i]);
        else if (k == "--result" && i + 1 < argc) result_path = argv[++i];
        else if (k == "--replay" && i + 1 < argc) replay_path = argv[++i];
        else if (k == "--rec-every" && i + 1 < argc) rec_every = std::atoi(argv[++i]);
        else if (k == "--names" && i + 1 < argc) {
            std::string s = argv[++i];
            size_t b = 0;
            for (;;) {
                size_t e = s.find(',', b);
                names.push_back(s.substr(b, e == std::string::npos ? std::string::npos : e - b));
                if (e == std::string::npos) break;
                b = e + 1;
            }
        } else if (k == "--bot-seats" && i + 1 < argc) {
            std::string s = argv[++i];
            if (!s.empty() && s != "-") {
                size_t b = 0;
                for (;;) {
                    size_t e = s.find(',', b);
                    std::string tok = s.substr(b, e == std::string::npos ? std::string::npos : e - b);
                    if (!tok.empty()) bot_seats.push_back(std::atoi(tok.c_str()));
                    if (e == std::string::npos) break;
                    b = e + 1;
                }
            }
        }
    }

    Scenario sc;
    std::string err = load_scenario(map_path, sc);
    if (!err.empty()) { std::fprintf(stderr, "scenario err: %s\n", err.c_str()); return 2; }
    MatchSetup ms;
    ms.sc = &sc;
    const int nseats = int(sc.seats.size());
    for (int s = 0; s < nseats; ++s) {
        std::string dp = s < int(deploys.size()) ? deploys[size_t(s)] : "-";
        Deploy d = (dp == "-") ? Deploy() : load_deploy(dp, sc, s);
        if (dp == "-") d.errors.push_back("没交布阵");
        ms.deploys.push_back(d);
        ms.names.push_back(s < int(names.size()) ? names[size_t(s)] : ("seat" + std::to_string(s)));
    }
    ms.threads = 1;
    ms.record = !replay_path.empty();
    ms.rec_every = std::max(2, rec_every);
    World w(ms);

    std::vector<SeatBotState> bots(static_cast<size_t>(nseats));
    for (int s : bot_seats) {
        if (s >= 0 && s < nseats) bots[size_t(s)].used = true;
    }

    // 1. Send init_text(s) to each active commander via @@BOT_SEND
    for (int s = 0; s < nseats; ++s) {
        if (!bots[size_t(s)].used) continue;
        auto lines = split_lines(w.init_text(s));
        std::printf("@@BOT_SEND %d %zu\n", s, lines.size());
        for (const auto& ln : lines) {
            std::fwrite(ln.data(), 1, ln.size(), stdout);
            std::fputc('\n', stdout);
        }
    }
    std::fflush(stdout);

    // 2. Main 60Hz simulation loop; query commanders every 6 steps (0.1s) in parallel via @@BOT_REQ_ALL
    while (!w.over()) {
        if (w.decision_step()) {
            std::vector<int> alive;
            for (int s = 0; s < nseats; ++s) {
                if (bots[size_t(s)].used && !bots[size_t(s)].dead) alive.push_back(s);
            }
            if (!alive.empty()) {
                auto obs_lines = split_lines(w.tick_text());
                const int tick = w.step() / DECIDE_EVERY;
                std::printf("@@BOT_REQ_ALL %zu\n", alive.size());
                for (int s : alive) {
                    std::printf("%d %zu\n", s, obs_lines.size());
                    for (const auto& ln : obs_lines) {
                        std::fwrite(ln.data(), 1, ln.size(), stdout);
                        std::fputc('\n', stdout);
                    }
                }
                std::fflush(stdout);

                struct ResBlock { std::string status; std::vector<std::string> lines; };
                std::map<int, ResBlock> replies;
                for (size_t k = 0; k < alive.size(); ++k) {
                    std::string hdr;
                    if (!std::getline(std::cin, hdr)) break;
                    if (!hdr.empty() && hdr.back() == '\r') hdr.pop_back();
                    int rs = -1, nl = 0;
                    char rst[64] = "DEAD";
                    std::sscanf(hdr.c_str(), "@@BOT_RES %d %63s %d", &rs, rst, &nl);
                    ResBlock rb;
                    rb.status = rst;
                    for (int li = 0; li < nl; ++li) {
                        std::string pl;
                        if (!std::getline(std::cin, pl)) break;
                        if (!pl.empty() && pl.back() == '\r') pl.pop_back();
                        rb.lines.push_back(std::move(pl));
                    }
                    if (rs >= 0) replies[rs] = std::move(rb);
                }

                // Apply orders in deterministic seat order
                for (int s : alive) {
                    auto& B = bots[size_t(s)];
                    auto it = replies.find(s);
                    if (it == replies.end() || it->second.status == "DEAD") {
                        B.dead = true; B.status = "crash"; B.dead_step = w.step();
                        w.seat_fault(s, "crash", "commander exited or unavailable", true);
                    } else if (it->second.status == "TIMEOUT") {
                        ++B.timeouts;
                        if (B.timeouts >= 50) {
                            B.dead = true; B.status = "timeout_limit"; B.dead_step = w.step();
                            w.seat_fault(s, "killed", "timeout limit reached", true);
                        } else {
                            w.seat_fault(s, "timeout", "step timeout", false);
                        }
                    } else {
                        std::string matched;
                        for (const auto& ln : it->second.lines) {
                            if (leading_tick(ln) == (long long)tick) { matched = ln; break; }
                        }
                        if (!matched.empty()) {
                            int ignored = 0;
                            std::string e = w.apply_orders(s, matched, ignored);
                            if (!e.empty()) { ++B.invalid; w.seat_fault(s, "invalid", e, false); }
                        } else if (!it->second.lines.empty()) {
                            ++B.invalid;
                            w.seat_fault(s, "invalid", "tick mismatch line", false);
                        }
                    }
                }
            }
        }
        w.do_step();
    }

    // 3. Emit result JSON & compact replay JSON
    std::string extra = "[";
    for (int s = 0; s < nseats; ++s) {
        const auto& B = bots[size_t(s)];
        char b[256];
        if (!B.used) std::snprintf(b, sizeof(b), "%s{\"seat\":%d,\"used\":false}", s ? "," : "", s);
        else std::snprintf(b, sizeof(b), "%s{\"seat\":%d,\"used\":true,\"status\":\"%s\",\"dead_step\":%d,\"timeouts\":%d,\"invalid\":%d}",
                           s ? "," : "", s, B.status.c_str(), B.dead_step, B.timeouts, B.invalid);
        extra += b;
    }
    extra += "]";
    std::string res_json = w.result_json(extra);
    if (FILE* f = std::fopen(result_path.c_str(), "wb")) {
        std::fwrite(res_json.data(), 1, res_json.size(), f);
        std::fclose(f);
    }
    if (!replay_path.empty()) {
        std::string rj = wrp_to_compact_json(w.replay_bytes());
        if (FILE* f = std::fopen(replay_path.c_str(), "wb")) {
            std::fwrite(rj.data(), 1, rj.size(), f);
            std::fclose(f);
        }
    }
    return 0;
}
