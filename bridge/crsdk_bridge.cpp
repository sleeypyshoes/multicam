// multicam-crsdk-bridge
//
// A small helper that connects to ONE Sony camera with Sony's Camera Remote
// SDK and talks to the Python app over stdin/stdout. One process per camera,
// so a crash or hang in one camera can't take down the others.
//
//   stdin  : one JSON object per line (commands, see below)
//   stdout : framed messages: 1 byte type ('J' JSON, 'F' JPEG), u32 BE length, payload
//   stderr : human-readable log lines
//
// Commands:
//   {"cmd":"connect","req":1,"ip":"192.168.1.51","user":"","password":"","fingerprint":"","usb":false,"model":"ILCE-7M4"}
//   {"cmd":"liveview","req":2,"on":true,"fps":30}
//   {"cmd":"set","req":3,"prop":"iso","value":800}
//   {"cmd":"record","req":4,"on":true}
//   {"cmd":"quit"}
// Every command with "req" gets a reply: {"req":N,"ok":true,...} or {"req":N,"ok":false,"error":"..."}
// Unprompted events: {"event":"props","props":{...}}, {"event":"disconnected","reason":"..."}
//
// Builds on Windows and Linux against Camera Remote SDK v2.02: see docs/sony-sdk.md.

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <fcntl.h>
#include <io.h>
#else
#include <arpa/inet.h>
#endif

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <map>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include "CRSDK/CameraRemote_SDK.h"
#include "CRSDK/IDeviceCallback.h"

using namespace SCRSDK;

// --------------------------------------------------------------------------
// Output (thread safe)
// --------------------------------------------------------------------------
static std::mutex g_out;

static void write_msg(char kind, const void* data, uint32_t len) {
    std::lock_guard<std::mutex> lock(g_out);
    unsigned char hdr[5] = {(unsigned char)kind, (unsigned char)(len >> 24), (unsigned char)(len >> 16),
                            (unsigned char)(len >> 8), (unsigned char)len};
    fwrite(hdr, 1, 5, stdout);
    fwrite(data, 1, len, stdout);
    fflush(stdout);
}

static void send_json(const std::string& s) { write_msg('J', s.data(), (uint32_t)s.size()); }

static std::string esc(const std::string& s) {
    std::string o;
    for (char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += c; }
        else if ((unsigned char)c < 0x20) { char b[8]; snprintf(b, sizeof b, "\\u%04x", c); o += b; }
        else o += c;
    }
    return o;
}

static void reply_ok(long req, const std::string& extra = "") {
    send_json("{\"req\":" + std::to_string(req) + ",\"ok\":true" + (extra.empty() ? "" : "," + extra) + "}");
}
static void reply_err(long req, const std::string& msg) {
    send_json("{\"req\":" + std::to_string(req) + ",\"ok\":false,\"error\":\"" + esc(msg) + "\"}");
}

// Sony's text type is wchar_t on Windows and char elsewhere.
static std::string to_utf8(const CrChar* s) {
    if (!s) return "";
#ifdef _WIN32
    int n = WideCharToMultiByte(CP_UTF8, 0, s, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 1) return "";
    std::string out((size_t)n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, s, -1, &out[0], n, nullptr, nullptr);
    out.resize((size_t)n - 1);
    return out;
#else
    return s;
#endif
}
#define LOG(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } while (0)

// --------------------------------------------------------------------------
// Tiny flat-JSON reader (commands are simple one-level objects)
// --------------------------------------------------------------------------
struct Cmd {
    std::map<std::string, std::string> v;
    std::string str(const std::string& k, const std::string& d = "") const { auto i = v.find(k); return i == v.end() ? d : i->second; }
    long long num(const std::string& k, long long d = 0) const { auto i = v.find(k); return i == v.end() ? d : atoll(i->second.c_str()); }
    bool flag(const std::string& k) const { auto i = v.find(k); return i != v.end() && (i->second == "true" || i->second == "1"); }
};

static Cmd parse_cmd(const std::string& line) {
    Cmd c;
    size_t i = 0, n = line.size();
    auto skip = [&] { while (i < n && (isspace((unsigned char)line[i]) || line[i] == ',' || line[i] == '{' || line[i] == '}')) i++; };
    auto read_str = [&]() { std::string s; i++; while (i < n && line[i] != '"') { if (line[i] == '\\' && i + 1 < n) i++; s += line[i++]; } i++; return s; };
    while (true) {
        skip();
        if (i >= n || line[i] != '"') break;
        std::string key = read_str();
        while (i < n && (line[i] == ':' || isspace((unsigned char)line[i]))) i++;
        if (i < n && line[i] == '"') c.v[key] = read_str();
        else { std::string s; while (i < n && line[i] != ',' && line[i] != '}') s += line[i++]; while (!s.empty() && isspace((unsigned char)s.back())) s.pop_back(); c.v[key] = s; }
    }
    return c;
}

// --------------------------------------------------------------------------
// Property mapping: app name <-> SDK property code
// --------------------------------------------------------------------------
struct PropMap { const char* name; CrInt32u code; };
static const PropMap PROPS[] = {
    {"iso", CrDevicePropertyCode::CrDeviceProperty_IsoSensitivity},
    {"shutter", CrDevicePropertyCode::CrDeviceProperty_ShutterSpeed},
    {"aperture", CrDevicePropertyCode::CrDeviceProperty_FNumber},
    {"white_balance", CrDevicePropertyCode::CrDeviceProperty_WhiteBalance},
    {"battery", CrDevicePropertyCode::CrDeviceProperty_BatteryRemain},
    {"recording", CrDevicePropertyCode::CrDeviceProperty_RecordingState},
    // Read only: battery and memory card, for the time-left readouts
    {"battery_level", CrDevicePropertyCode::CrDeviceProperty_BatteryLevel},
    {"battery_unit", CrDevicePropertyCode::CrDeviceProperty_BatteryRemainDisplayUnit},
    {"battery_minutes", CrDevicePropertyCode::CrDeviceProperty_BatteryRemainingInMinutes},
    {"power_source", CrDevicePropertyCode::CrDeviceProperty_PowerSource},
    {"slot1_status", CrDevicePropertyCode::CrDeviceProperty_MediaSLOT1_Status},
    {"slot1_time", CrDevicePropertyCode::CrDeviceProperty_MediaSLOT1_RemainingTime},
    {"slot1_shots", CrDevicePropertyCode::CrDeviceProperty_MediaSLOT1_RemainingNumber},
    {"slot2_status", CrDevicePropertyCode::CrDeviceProperty_MediaSLOT2_Status},
    {"slot2_time", CrDevicePropertyCode::CrDeviceProperty_MediaSLOT2_RemainingTime},
    {"slot2_shots", CrDevicePropertyCode::CrDeviceProperty_MediaSLOT2_RemainingNumber},
};

static long long read_raw(const CrInt8u* p, CrDataType type, size_t idx) {
    switch (type & 0x1FFF) {  // strip array/range flags, keep the sign bit
        case CrDataType_UInt8:  return ((const CrInt8u*)p)[idx];
        case CrDataType_Int8:   return ((const CrInt8*)p)[idx];
        case CrDataType_UInt16: return ((const CrInt16u*)p)[idx];
        case CrDataType_Int16:  return ((const CrInt16*)p)[idx];
        case CrDataType_UInt32: return ((const CrInt32u*)p)[idx];
        case CrDataType_Int32:  return ((const CrInt32*)p)[idx];
        case CrDataType_UInt64: return (long long)((const CrInt64u*)p)[idx];
        default: return 0;
    }
}

static size_t type_size(CrDataType type) {
    switch (type & 0x1FFF) {
        case CrDataType_UInt8: case CrDataType_Int8: return 1;
        case CrDataType_UInt16: case CrDataType_Int16: return 2;
        case CrDataType_UInt32: case CrDataType_Int32: return 4;
        case CrDataType_UInt64: case CrDataType_Int64: return 8;
        default: return 4;
    }
}

// --------------------------------------------------------------------------
// Camera
// --------------------------------------------------------------------------
class Bridge : public IDeviceCallback {
public:
    CrDeviceHandle handle = 0;
    std::atomic<bool> connected{false};
    std::atomic<bool> lv_on{false};
    std::atomic<int> lv_fps{30};
    std::thread lv_thread;
    std::atomic<long> pending_connect_req{-1};
    // Kept until shutdown: Connect() finishes in the background and still uses them.
    ICrCameraObjectInfo* own_info = nullptr;
    ICrEnumCameraObjectInfo* cam_list = nullptr;

    // SDK callbacks only flag that something changed; this thread does the reading.
    // That keeps SDK calls out of SDK callbacks and merges bursts of changes.
    std::thread props_thread;
    std::mutex props_mtx;
    std::condition_variable props_cv;
    bool props_dirty = false, props_stop = false;

    Bridge() {
        props_thread = std::thread([this] {
            std::unique_lock<std::mutex> lock(props_mtx);
            while (true) {
                props_cv.wait(lock, [this] { return props_dirty || props_stop; });
                if (props_stop) return;
                props_dirty = false;
                lock.unlock();
                if (connected) send_props();
                lock.lock();
            }
        });
    }
    void request_props() {
        { std::lock_guard<std::mutex> lock(props_mtx); props_dirty = true; }
        props_cv.notify_one();
    }

    // ----- SDK callbacks ----------------------------------------------------
    void OnConnected(DeviceConnectionVersioin version) override {
        (void)version;
        connected = true;
        LOG("connected");
        long req = pending_connect_req.exchange(-1);
        if (req >= 0) reply_ok(req);
        request_props();
    }
    void OnDisconnected(CrInt32u error) override {
        connected = false;
        LOG("disconnected 0x%X", error);
        send_json("{\"event\":\"disconnected\",\"reason\":\"Camera disconnected (0x" + hex(error) + ")\"}");
    }
    void OnPropertyChanged() override { request_props(); }
    void OnPropertyChangedCodes(CrInt32u num, CrInt32u* codes) override { (void)num; (void)codes; request_props(); }
    void OnLvPropertyChanged() override {}
    void OnLvPropertyChangedCodes(CrInt32u num, CrInt32u* codes) override { (void)num; (void)codes; }
    void OnCompleteDownload(CrChar* filename, CrInt32u type) override { (void)filename; (void)type; }
    void OnNotifyContentsTransfer(CrInt32u notify, CrContentHandle h, CrChar* filename) override { (void)notify; (void)h; (void)filename; }
    void OnWarning(CrInt32u warning) override { LOG("warning 0x%X", warning); }
    void OnWarningExt(CrInt32u warning, CrInt32 p1, CrInt32 p2, CrInt32 p3) override { (void)p1; (void)p2; (void)p3; LOG("warning 0x%X", warning); }
    void OnError(CrInt32u error) override {
        LOG("error 0x%X", error);
        long req = pending_connect_req.exchange(-1);
        if (req >= 0) { reply_err(req, "Connect failed (0x" + hex(error) + "): " + connect_hint(error)); return; }
        send_json("{\"event\":\"error\",\"message\":\"Camera error 0x" + hex(error) + "\"}");
    }

    static std::string hex(CrInt32u v) { char b[16]; snprintf(b, sizeof b, "%X", v); return b; }

    static std::string connect_hint(CrInt32u e) {
        switch (e) {
            case CrError_Connect_TimeOut: return "the camera did not answer. Check its IP address and that PC Remote is on.";
            case CrError_Connect_FailBusy:
            case CrError_Connect_SessionAlreadyOpened: return "the camera is already connected to another app or computer.";
            case CrError_Connect_SSH_ServerConnectFailed: return "the camera did not answer. Check its IP address and Access Authentication setting.";
            case CrError_Connect_SSH_ServerAuthenticationFailed: return "the camera's fingerprint has changed. Remove the camera and add it again.";
            case CrError_Connect_SSH_UserAuthenticationFailed: return "wrong camera user name or password.";
            default: return "check the camera's IP address, that PC Remote is on, and the login details.";
        }
    }

    // ----- properties ---------------------------------------------------------
    void send_props() {
        if (!handle) return;
        CrDeviceProperty* props = nullptr;
        CrInt32 count = 0;
        if (CR_FAILED(GetDeviceProperties(handle, &props, &count)) || !props) return;
        std::ostringstream o;
        o << "{\"event\":\"props\",\"props\":{";
        bool first = true;
        for (CrInt32 i = 0; i < count; i++) {
            const CrDeviceProperty& p = props[i];
            for (const auto& m : PROPS) {
                if (p.GetCode() != m.code) continue;
                if (!first) o << ",";
                first = false;
                o << "\"" << m.name << "\":{\"value\":" << (long long)p.GetCurrentValue()
                  << ",\"writable\":" << (p.IsSetEnableCurrentValue() ? "true" : "false") << ",\"values\":[";
                CrInt8u* vals = p.GetValues();
                CrInt32u size = p.GetValueSize();
                size_t step = type_size(p.GetValueType());
                for (size_t k = 0; vals && step && k < size / step; k++) o << (k ? "," : "") << read_raw(vals, p.GetValueType(), k);
                o << "]}";
            }
        }
        o << "}}";
        ReleaseDeviceProperties(handle, props);
        send_json(o.str());
    }

    bool set_prop(const std::string& name, long long value, std::string& err) {
        for (const auto& m : PROPS) {
            if (name != m.name) continue;
            CrDeviceProperty prop;
            prop.SetCode(m.code);
            prop.SetCurrentValue((CrInt64u)value);
            // Shutter/ISO are 32-bit, F-number/WB 16-bit. Array types, as in Sony's sample app.
            prop.SetValueType(name == "aperture" || name == "white_balance" ? CrDataType_UInt16Array : CrDataType_UInt32Array);
            CrError e = SetDeviceProperty(handle, &prop);
            if (CR_FAILED(e)) { err = "Camera refused " + name + " (0x" + hex(e) + ")"; return false; }
            return true;
        }
        err = "Unknown property " + name;
        return false;
    }

    // ----- live view ------------------------------------------------------------
    void start_liveview() {
        if (lv_on.exchange(true)) return;
        lv_thread = std::thread([this] {
            std::vector<CrInt8u> buf;
            while (lv_on) {
                auto t0 = std::chrono::steady_clock::now();
                if (connected) {
                    CrImageInfo info;
                    if (CR_SUCCEEDED(GetLiveViewImageInfo(handle, &info))) {
                        CrInt32u need = info.GetBufferSize();
                        if (need > buf.size()) buf.resize(need);
                        CrImageDataBlock block;
                        block.SetSize((CrInt32u)buf.size());
                        block.SetData(buf.data());
                        CrError e = GetLiveViewImage(handle, &block);
                        if (CR_SUCCEEDED(e) && block.GetImageSize() > 0) {
                            write_msg('F', block.GetImageData(), block.GetImageSize());
                        }
                    }
                }
                auto frame = std::chrono::milliseconds(1000 / std::max(1, (int)lv_fps));
                std::this_thread::sleep_until(t0 + frame);
            }
        });
    }
    void stop_liveview() {
        if (!lv_on.exchange(false)) return;
        if (lv_thread.joinable()) lv_thread.join();
    }

    // ----- connect ----------------------------------------------------------------
    void connect(const Cmd& c, long req) {
        if (handle || own_info || cam_list) { reply_err(req, "Already connected"); return; }
        ICrCameraObjectInfo* info = nullptr;
        std::string ip = c.str("ip");

        if (!ip.empty() && !c.flag("usb")) {
            in_addr addr{};
            if (inet_pton(AF_INET, ip.c_str(), &addr) != 1) { reply_err(req, "Bad IP address " + ip); return; }
            CrInt8u mac[6] = {0, 0, 0, 0, 0, 0};
            // Model is needed for direct IP connection. Default to the A7 IV.
            CrCameraDeviceModelList model = CrCameraDeviceModelList::CrCameraDeviceModel_ILCE_7M4;
            CrInt32u ssh = c.str("user").empty() ? 0 : 1;
            CrError e = CreateCameraObjectInfoEthernetConnection(&info, model, (CrInt32u)addr.s_addr, mac, ssh);
            if (CR_FAILED(e) || !info) { reply_err(req, "Could not create connection to " + ip); return; }
            own_info = info;
        } else {
            CrError e = EnumCameraObjects(&cam_list, 5);
            if (CR_FAILED(e) || !cam_list || cam_list->GetCount() == 0) {
                if (cam_list) { cam_list->Release(); cam_list = nullptr; }
                reply_err(req, "No Sony camera found"); return; }
            info = const_cast<ICrCameraObjectInfo*>(cam_list->GetCameraObjectInfo(0));
        }

        std::string model = to_utf8(info->GetModel());
        std::string user = c.str("user"), pass = c.str("password"), fp = c.str("fingerprint");
        std::string fp_out;
        if (!user.empty() && fp.empty()) {
            // First connection with SSH: fetch the camera's fingerprint so the app can store it.
            char fpbuf[128] = {0};
            CrInt32u fplen = 0;
            if (CR_SUCCEEDED(GetFingerprint(info, fpbuf, &fplen)) && fplen <= sizeof fpbuf) { fp.assign(fpbuf, fplen); fp_out = fp; }
        }

        pending_connect_req = req;
        CrError e = Connect(info, this, &handle, CrSdkControlMode_Remote, CrReconnecting_ON,
                            user.empty() ? nullptr : user.c_str(), pass.empty() ? nullptr : pass.c_str(),
                            fp.empty() ? nullptr : fp.c_str(), (CrInt32u)fp.size());
        if (CR_FAILED(e)) {
            if (pending_connect_req.exchange(-1) >= 0)
                reply_err(req, "Connect failed (0x" + hex(e) + "): " + connect_hint(e));
            return;
        }
        // OnConnected will send the real reply; include model + fingerprint via a props-less note.
        if (!model.empty() || !fp_out.empty())
            send_json("{\"event\":\"info\",\"model\":\"" + esc(model) + "\",\"fingerprint\":\"" + esc(fp_out) + "\"}");
    }

    void record(bool on, long req) {
        CrError e = SendCommand(handle, CrCommandId::CrCommandId_MovieRecord,
                                on ? CrCommandParam::CrCommandParam_Down : CrCommandParam::CrCommandParam_Up);
        if (CR_FAILED(e)) reply_err(req, "Record command failed (0x" + hex(e) + ")");
        else reply_ok(req);
    }

    void shutdown() {
        stop_liveview();
        { std::lock_guard<std::mutex> lock(props_mtx); props_stop = true; }
        props_cv.notify_one();
        if (props_thread.joinable()) props_thread.join();
        if (handle) { Disconnect(handle); ReleaseDevice(handle); handle = 0; }
        if (own_info) { own_info->Release(); own_info = nullptr; }
        if (cam_list) { cam_list->Release(); cam_list = nullptr; }
    }
};

int main() {
#ifdef _WIN32
    // Without this Windows rewrites every 0x0A byte and corrupts the JPEG frames.
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    if (!Init()) { LOG("Sony SDK Init failed"); return 1; }
    Bridge b;
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        Cmd c = parse_cmd(line);
        long req = (long)c.num("req", 0);
        std::string cmd = c.str("cmd");
        if (cmd == "connect") b.connect(c, req);
        else if (cmd == "liveview") {
            b.lv_fps = (int)c.num("fps", 30);
            if (c.flag("on")) b.start_liveview(); else b.stop_liveview();
            reply_ok(req);
        } else if (cmd == "set") {
            std::string err;
            if (b.set_prop(c.str("prop"), c.num("value"), err)) reply_ok(req); else reply_err(req, err);
        } else if (cmd == "record") b.record(c.flag("on"), req);
        else if (cmd == "props") { b.send_props(); reply_ok(req); }
        else if (cmd == "quit") break;
        else reply_err(req, "Unknown command " + cmd);
    }
    b.shutdown();
    Release();
    return 0;
}
