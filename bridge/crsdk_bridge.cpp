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
//   {"cmd":"touch","req":5,"x":0.5,"y":0.5}     touch the picture there (0..1), as on the camera's own screen
//   {"cmd":"press","req":6,"button":"s1","on":true}   s1 (half-press), tracking_af_on, cancel_touch
//   {"cmd":"dump","req":7}                      every property the camera has, for working out new settings
//   {"cmd":"quit"}
// Every command with "req" gets a reply: {"req":N,"ok":true,...} or {"req":N,"ok":false,"error":"..."}
// Unprompted events: {"event":"props","props":{...}}, {"event":"disconnected","reason":"..."},
//   {"event":"lens","model":"FE 24-50mm F2.8 G","scale":[[0,19],[65535,4294967295]]}  (focus position, metres x 100)
//   {"event":"boxes","boxes":[{"kind":"focus","state":2,"x":0.4,"y":0.4,"w":0.1,"h":0.1}]}  (0..1, top left)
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
    double real(const std::string& k, double d = 0) const { auto i = v.find(k); return i == v.end() ? d : atof(i->second.c_str()); }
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
#define P(name, sony) {name, CrDevicePropertyCode::CrDeviceProperty_##sony}
static const PropMap PROPS[] = {
    P("iso", IsoSensitivity), P("shutter", ShutterSpeed), P("aperture", FNumber), P("white_balance", WhiteBalance),
    P("kelvin", Colortemp), P("exposure_comp", ExposureBiasCompensation), P("exposure_mode", ExposureProgramMode),
    P("metering", MeteringMode), P("recording", RecordingState), P("priority_key", PriorityKeySettings),
    P("liveview_quality", LiveView_Image_Quality),
    // Read only: battery and memory card, for the time-left readouts
    P("battery", BatteryRemain), P("battery_level", BatteryLevel), P("battery_unit", BatteryRemainDisplayUnit),
    P("battery_minutes", BatteryRemainingInMinutes), P("power_source", PowerSource),
    P("slot1_status", MediaSLOT1_Status), P("slot1_time", MediaSLOT1_RemainingTime),
    P("slot1_shots", MediaSLOT1_RemainingNumber),
    P("slot2_status", MediaSLOT2_Status), P("slot2_time", MediaSLOT2_RemainingTime),
    P("slot2_shots", MediaSLOT2_RemainingNumber),
    // Focus
    P("focus_mode", FocusMode), P("focus_area", FocusArea), P("focus_indication", FocusIndication),
    P("s1", S1), P("subject_recognition", SubjectRecognitionInAF), P("face_eye_af", SubjectRecognitionAF),
    P("recognition_target", RecognitionTarget), P("eye_select", RightLeftEyeSelect),
    P("registered_face_priority", SubjectRecognitionPriorityOnRegisteredFace),
    P("face_frame_display", FaceEyeFrameDisplay),
    P("af_transition_speed", AFTransitionSpeed), P("af_subject_shift", AFSubjShiftSens),
    P("af_tracking_sensitivity", AFTrackingSensitivity), P("af_assist", AFAssist),
    P("af_priority_s", PrioritySetInAF_S), P("af_priority_c", PrioritySetInAF_C),
    P("aperture_drive_af", ApertureDriveInAF), P("af_with_shutter", AFWithShutter), P("pre_af", PreAF),
    P("af_illuminator", AFIlluminator), P("push_af", PushAutoFocus),
    P("near_far", NearFar), P("focus_position", FocusPositionSetting),
    P("focus_position_now", FocusPositionCurrentValue), P("focus_driving", FocusDrivingStatus),
    // The same made for filming; the lens's own table turns it into metres (the "lens" event)
    P("follow_focus", FollowFocusPositionSetting), P("follow_focus_now", FollowFocusPositionCurrentValue),
    P("lens_info", LensInformationEnableStatus),
    P("magnifier", Focus_Magnifier_Setting), P("magnifier_time", FocusMagnificationTime),
    P("magnifier_initial", InitialFocusMagnifier), P("magnifier_af", AFInFocusMagnifier), P("focus_map", FocusMap),
    P("af_position", AF_Area_Position), P("touch_operation", TouchOperation),
    P("touch_function", FunctionOfTouchOperation), P("touch_function_mf", TouchFunctionInMF),
    P("remote_touch_function", FunctionOfRemoteTouchOperation), P("remote_touch", RemoteTouchOperation),
    P("remote_touch_enabled", RemoteTouchOperationEnableStatus),
    P("cancel_touch_enabled", CancelRemoteTouchOperationEnableStatus),
    P("tracking_af_on_enabled", TrackingOnAndAFOnEnableStatus),
    P("focus_tracking_status", FocusTrackingStatus), P("focus_spot_status", FocusTouchSpotStatus),
    // Exposure
    P("ae_lock", AEL), P("wb_lock", AWBL), P("wb_priority", PrioritySetInAWB), P("wb_shift_ab", ColorTuningAB),
    P("wb_shift_gm", ColorTuningGM), P("auto_slow_shutter", AutoSlowShutter),
    P("face_metering", FacePriorityInMultiMetering), P("iso_auto_min", IsoAutoRangeLimitMin),
    P("iso_auto_max", IsoAutoRangeLimitMax),
    // Image
    P("picture_profile", PictureProfile), P("pp_gamma", PictureProfile_Gamma),
    P("pp_colour_mode", PictureProfile_ColorMode), P("log_shooting", LogShootingMode),
    P("log_gamut", LogShootingModeColorGamut),
    P("pp_black_level", PictureProfile_BlackLevel),
    P("pp_black_gamma_range", PictureProfile_BlackGammaRange),
    P("pp_black_gamma_level", PictureProfile_BlackGammaLevel),
    P("pp_knee_mode", PictureProfile_KneeMode),
    P("pp_knee_max_point", PictureProfile_KneeAutoSet_MaxPoint),
    P("pp_knee_sensitivity", PictureProfile_KneeAutoSet_Sensitivity),
    P("pp_knee_point", PictureProfile_KneeManualSet_Point),
    P("pp_knee_slope", PictureProfile_KneeManualSet_Slope),
    P("pp_saturation", PictureProfile_Saturation),
    P("pp_colour_phase", PictureProfile_ColorPhase),
    P("pp_depth_red", PictureProfile_ColorDepthRed),
    P("pp_depth_green", PictureProfile_ColorDepthGreen),
    P("pp_depth_blue", PictureProfile_ColorDepthBlue),
    P("pp_depth_cyan", PictureProfile_ColorDepthCyan),
    P("pp_depth_magenta", PictureProfile_ColorDepthMagenta),
    P("pp_depth_yellow", PictureProfile_ColorDepthYellow),
    P("pp_detail_level", PictureProfile_DetailLevel),
    P("pp_detail_mode", PictureProfile_DetailAdjustMode),
    P("pp_detail_vh", PictureProfile_DetailAdjustVHBalance),
    P("pp_detail_bw", PictureProfile_DetailAdjustBWBalance),
    P("pp_detail_limit", PictureProfile_DetailAdjustLimit),
    P("pp_detail_crispening", PictureProfile_DetailAdjustCrispening),
    P("pp_detail_highlight", PictureProfile_DetailAdjustHiLightDetail),
    P("creative_look", CreativeLook), P("look_contrast", CreativeLook_Contrast),
    P("look_highlights", CreativeLook_Highlights), P("look_shadows", CreativeLook_Shadows),
    P("look_fade", CreativeLook_Fade), P("look_saturation", CreativeLook_Saturation),
    P("look_sharpness", CreativeLook_Sharpness), P("look_clarity", CreativeLook_Clarity), P("dro", DRO),
    P("soft_skin", SoftSkinEffect), P("lens_shading", LensCompensationShading),
    P("lens_chromatic", LensCompensationChromaticAberration), P("lens_distortion", LensCompensationDistortion),
    P("lens_breathing", LensCompensationBreathing), P("gamma_assist", GammaDisplayAssist),
    P("gamma_assist_type", GammaDisplayAssistType),
    // Movie
    P("movie_format", Movie_File_Format), P("movie_frame_rate", Movie_Recording_FrameRateSetting),
    P("movie_setting", Movie_Recording_Setting), P("steadyshot", Movie_ImageStabilizationSteadyShot),
    P("aps_c", APS_C_S35), P("sq_record_rate", SQRecordingFrameRateSetting), P("sq_frame_rate", SQFrameRate),
    P("movie_media", Movie_RecordingMedia), P("auto_switch_media", AutoSwitchMedia),
    P("proxy_recording", RecorderControlProxySetting), P("proxy_format", Movie_ProxyFileFormat),
    P("audio_recording", AudioRecording), P("audio_level", AudioInputMasterLevel), P("wind_noise", WindNoiseReduct),
    P("timecode_run", TimeCodeRun), P("timecode_make", TimeCodeMake), P("userbit_time", UserBitTimeRec),
    // Other
    P("hdmi_resolution", Movie_HDMIOutputResolution), P("hdmi_info", MonitoringOutputDisplayHDMI),
    P("hdmi_timecode", Movie_HDMIOutputTimeCode), P("hdmi_audio", Movie_HDMIOutputAudioCH),
    P("hdmi_rec_media", Movie_HDMIOutputRecMedia), P("hdmi_control", ControlForHDMI),
    P("auto_power_off_temp", AutoPowerOffTemperature), P("overheating", DeviceOverheatingState),
    P("body_lock", BodyKeyLock), P("beeps", AudioSignals), P("usb_power", USBPowerSupply),
    P("zoom_setting", Zoom_Setting), P("display_mode", DispMode), P("finder_monitor", SelectFinderMonitor),
    P("grid_lines", GridLineDisplay), P("grid_type", GridLineType), P("screen_counter", TCUBDisplaySetting),
};
#undef P

static long long read_raw(const CrInt8u* p, CrDataType type, size_t idx) {
    switch (type & 0x1FFF) {  // strip array/range flags, keep the sign bit
        case CrDataType_UInt8:  return ((const CrInt8u*)p)[idx];
        case CrDataType_Int8:   return ((const CrInt8*)p)[idx];
        case CrDataType_UInt16: return ((const CrInt16u*)p)[idx];
        case CrDataType_Int16:  return ((const CrInt16*)p)[idx];
        case CrDataType_UInt32: return ((const CrInt32u*)p)[idx];
        case CrDataType_Int32:  return ((const CrInt32*)p)[idx];
        case CrDataType_UInt64: case CrDataType_Int64: return (long long)((const CrInt64u*)p)[idx];
        default: return 0;
    }
}

// The current value comes as 64 unsigned bits: give negative numbers (exposure compensation) their sign back.
static long long signed_value(CrInt64u v, CrDataType type) {
    switch (type & 0x1FFF) {
        case CrDataType_Int8:  return (CrInt8)v;
        case CrDataType_Int16: return (CrInt16)v;
        case CrDataType_Int32: return (CrInt32)v;
        default: return (long long)v;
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
    // The lens's distance table: asked for when the camera offers it, read when a warning says it's there
    std::atomic<bool> lens_ask{true}, lens_ready{false};
    std::string last_lens;

    Bridge() {
        props_thread = std::thread([this] {
            std::unique_lock<std::mutex> lock(props_mtx);
            while (true) {
                props_cv.wait(lock, [this] { return props_dirty || props_stop; });
                if (props_stop) return;
                props_dirty = false;
                lock.unlock();
                if (connected) { send_props(); send_lens(); }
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
        lens_ask = true;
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
    void OnWarning(CrInt32u warning) override {
        LOG("warning 0x%X", warning);
        if (warning == CrWarning_LensInformationChanged) lens_ask = true;
        else if (warning == CrWarning_RequestLensInformation_Result_Success) lens_ready = true;
        else return;
        request_props();
    }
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
            case CrError_Connect_ConnectIP: return "the camera may already be connected to another device. If not, check that PC Remote is on and its IP address.";
            case CrError_Connect_FailBusy:
            case CrError_Connect_SessionAlreadyOpened: return "the camera is already connected to another app or computer.";
            case CrError_Connect_SSH_ServerConnectFailed: return "the camera did not answer. Check its IP address and Access Authentication setting.";
            case CrError_Connect_SSH_ServerAuthenticationFailed: return "the camera's fingerprint has changed. Remove the camera and add it again.";
            case CrError_Connect_SSH_UserAuthenticationFailed: return "wrong camera user name or password.";
            default: return "check the camera's IP address, that PC Remote is on, and the login details.";
        }
    }

    // ----- properties ---------------------------------------------------------
    std::mutex types_mtx;
    std::map<std::string, CrDataType> types;   // each property's type as the camera gave it, for setting it
    std::string last_props;                    // so an unchanged list isn't sent again

    static void write_values(std::ostream& o, const CrInt8u* vals, CrInt32u size, CrDataType type) {
        size_t step = type_size(type);
        for (size_t k = 0; vals && k < size / step; k++) o << (k ? "," : "") << read_raw(vals, type, k);
    }

    static void write_prop(std::ostream& o, const CrDeviceProperty& p) {
        CrDataType type = p.GetValueType();
        o << "{\"value\":" << signed_value(p.GetCurrentValue(), type)
          << ",\"writable\":" << (p.IsSetEnableCurrentValue() ? "true" : "false")
          << ",\"range\":" << ((type & CrDataType_RangeBit) && !(type & CrDataType_ArrayBit) ? "true" : "false")
          << ",\"values\":[";
        // What can be set now, if the camera lists that apart from every value it could show
        if (p.GetSetValueSize() && p.GetSetValues()) write_values(o, p.GetSetValues(), p.GetSetValueSize(), type);
        else write_values(o, p.GetValues(), p.GetValueSize(), type);
        o << "]}";
    }

    std::string lens_name;    // guarded by types_mtx
    bool lens_offered = false;

    // Which lens is on, and its distances: {"event":"lens","model":"...","scale":[[position, metres x 100],...]}
    void send_lens() {
        std::string name;
        bool offered;
        { std::lock_guard<std::mutex> lock(types_mtx); name = lens_name; offered = lens_offered; }
        if (offered && lens_ask.exchange(false)) {
            CrError e = RequestLensInformation(handle);
            if (CR_FAILED(e)) LOG("no lens information (0x%X)", e);
        }
        if (!offered) lens_ask = true;      // the lens came off, or photo mode: ask again when it's back
        if (offered && lens_ready.exchange(false)) {
            CrLensInformation* list = nullptr;
            CrInt32u num = 0;
            CrError e = GetLensInformation(handle, &list, &num);
            std::ostringstream s;
            bool first = true;
            for (CrInt32u i = 0; CR_SUCCEEDED(e) && list && i < num; i++) {
                if (list[i].type != CrLensInformationType_Meter) continue;
                s << (first ? "" : ",") << "[" << list[i].normalizedValue << "," << list[i].focusPosition << "]";
                first = false;
            }
            if (list) ReleaseLensInformation(handle, list);
            lens_scale = s.str();
        }
        std::string msg = "{\"event\":\"lens\",\"model\":\"" + esc(name) + "\",\"scale\":[" + (offered ? lens_scale : "") + "]}";
        if (msg != last_lens) { last_lens = msg; send_json(msg); }
    }
    std::string lens_scale;

    // A text property: its length first, then the characters
    static std::string read_text(const CrDeviceProperty& p) {
        const CrInt16u* s = p.GetCurrentStr();
        std::string out;
        for (CrInt16u i = 1; s && i <= s[0] && s[i]; i++) out += s[i] >= 0x20 && s[i] < 0x7F ? (char)s[i] : '?';
        return out;
    }

    void send_props(bool always = false) {
        if (!handle) return;
        CrDeviceProperty* props = nullptr;
        CrInt32 count = 0;
        if (CR_FAILED(GetDeviceProperties(handle, &props, &count)) || !props) return;
        std::ostringstream o;
        o << "{\"event\":\"props\",\"props\":{";
        bool first = true;
        {
            std::lock_guard<std::mutex> lock(types_mtx);
            lens_name.clear();
            lens_offered = false;
            for (CrInt32 i = 0; i < count; i++) {
                if (props[i].GetCode() == CrDevicePropertyCode::CrDeviceProperty_LensModelName) lens_name = read_text(props[i]);
                if (props[i].GetCode() == CrDevicePropertyCode::CrDeviceProperty_LensInformationEnableStatus)
                    lens_offered = props[i].GetCurrentValue() == CrLensInformation_Enable;
                for (const auto& m : PROPS) {
                    if (props[i].GetCode() != m.code) continue;
                    types[m.name] = props[i].GetValueType();
                    if (props[i].GetPropertyEnableFlag() == CrEnableValue_NotSupported) break;
                    o << (first ? "" : ",") << "\"" << m.name << "\":";
                    write_prop(o, props[i]);
                    first = false;
                    break;
                }
            }
        }
        o << "}}";
        ReleaseDeviceProperties(handle, props);
        {
            std::lock_guard<std::mutex> lock(types_mtx);
            if (!always && o.str() == last_props) return;
            last_props = o.str();
        }
        send_json(o.str());
    }

    void dump(long req) {
        CrDeviceProperty* props = nullptr;
        CrInt32 count = 0;
        CrError e = GetDeviceProperties(handle, &props, &count);
        if (CR_FAILED(e) || !props) { reply_err(req, "Could not read the properties (0x" + hex(e) + ")"); return; }
        std::ostringstream o;
        o << "\"all\":{";
        for (CrInt32 i = 0; i < count; i++) {
            o << (i ? "," : "") << "\"" << props[i].GetCode() << "\":";
            write_prop(o, props[i]);
        }
        o << "}";
        ReleaseDeviceProperties(handle, props);
        reply_ok(req, o.str());
    }

    bool set_prop(const std::string& name, long long value, std::string& err) {
        if (!connected) { err = "Camera not connected"; return false; }
        for (const auto& m : PROPS) {
            if (name != m.name) continue;
            CrDataType type = CrDataType_Undefined;
            {
                std::lock_guard<std::mutex> lock(types_mtx);
                auto t = types.find(name);
                if (t != types.end()) type = t->second;
            }
            // These read back as something else than what they are set with
            if (name == "near_far") type = CrDataType_Int16;
            if (name == "remote_touch" || name == "af_position") type = CrDataType_UInt32;
            if (type == CrDataType_Undefined) { err = "This camera doesn't have " + name; return false; }
            CrDeviceProperty prop;
            prop.SetCode(m.code);
            prop.SetCurrentValue((CrInt64u)value);
            prop.SetValueType(type);
            CrError e = SetDeviceProperty(handle, &prop);
            if (CR_FAILED(e)) { err = "Camera refused " + name + " (0x" + hex(e) + ")"; return false; }
            return true;
        }
        err = "Unknown property " + name;
        return false;
    }

    // ----- focus -----------------------------------------------------------------
    std::atomic<bool> s1_held{false};

    void press(const std::string& button, bool on, long req) {
        if (!connected) { reply_err(req, "Camera not connected"); return; }
        CrError e;
        if (button == "s1") {
            CrDeviceProperty prop;
            prop.SetCode(CrDevicePropertyCode::CrDeviceProperty_S1);
            prop.SetCurrentValue(on ? CrLockIndicator::CrLockIndicator_Locked : CrLockIndicator::CrLockIndicator_Unlocked);
            prop.SetValueType(CrDataType_UInt16);
            e = SetDeviceProperty(handle, &prop);
            if (CR_SUCCEEDED(e)) s1_held = on;
        } else if (button == "tracking_af_on" || button == "cancel_touch") {
            e = SendCommand(handle, button == "cancel_touch" ? CrCommandId::CrCommandId_CancelRemoteTouchOperation
                                                             : CrCommandId::CrCommandId_TrackingOnAndAFOn,
                            on ? CrCommandParam::CrCommandParam_Down : CrCommandParam::CrCommandParam_Up);
        } else { reply_err(req, "Unknown button " + button); return; }
        if (CR_FAILED(e)) reply_err(req, "Camera refused " + button + " (0x" + hex(e) + ")");
        else reply_ok(req);
    }

    void touch(double x, double y, long req) {
        // Sony's touch grid is 640 x 480 whatever the picture's shape
        long long px = std::min(639LL, std::max(0LL, (long long)(x * 640)));
        long long py = std::min(479LL, std::max(0LL, (long long)(y * 480)));
        std::string err;
        if (set_prop("remote_touch", (px << 16) | py, err)) reply_ok(req); else reply_err(req, err);
    }

    std::string last_boxes;

    template <class T> static void write_boxes(std::ostream& o, bool& first, const char* kind, CrLiveViewProperty& p) {
        const T* f = (const T*)p.GetValue();
        for (size_t i = 0; f && i < p.GetValueSize() / sizeof(T); i++) {
            if (!f[i].xDenominator || !f[i].yDenominator || !f[i].width || !f[i].height) continue;
            double w = (double)f[i].width / f[i].xDenominator, h = (double)f[i].height / f[i].yDenominator;
            double x = (double)f[i].xNumerator / f[i].xDenominator - w / 2;
            double y = (double)f[i].yNumerator / f[i].yDenominator - h / 2;
            char b[200];
            snprintf(b, sizeof b, "%s{\"kind\":\"%s\",\"type\":%u,\"state\":%u,\"x\":%.4f,\"y\":%.4f,\"w\":%.4f,\"h\":%.4f}",
                     first ? "" : ",", kind, (unsigned)f[i].type, (unsigned)f[i].state, x, y, w, h);
            o << b;
            first = false;
        }
    }

    // The focus, face and tracking frames the camera draws on its own screen
    void send_boxes() {
        CrLiveViewProperty* props = nullptr;
        CrInt32 count = 0;
        if (CR_FAILED(GetLiveViewProperties(handle, &props, &count)) || !props) return;
        std::ostringstream o;
        o << "{\"event\":\"boxes\",\"boxes\":[";
        bool first = true;
        for (CrInt32 i = 0; i < count; i++) {
            switch (props[i].GetFrameInfoType()) {
                case CrFrameInfoType_FocusFrameInfo: write_boxes<CrFocusFrameInfo>(o, first, "focus", props[i]); break;
                case CrFrameInfoType_FaceFrameInfo: write_boxes<CrFaceFrameInfo>(o, first, "face", props[i]); break;
                case CrFrameInfoType_TrackingFrameInfo: write_boxes<CrTrackingFrameInfo>(o, first, "tracking", props[i]); break;
                default: break;
            }
        }
        o << "]}";
        ReleaseLiveViewProperties(handle, props);
        if (o.str() == last_boxes) return;
        last_boxes = o.str();
        send_json(last_boxes);
    }

    // ----- live view ------------------------------------------------------------
    void start_liveview() {
        if (lv_on.exchange(true)) return;
        lv_thread = std::thread([this] {
            std::vector<CrInt8u> buf;
            auto boxes_at = std::chrono::steady_clock::now();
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
                if (connected && t0 >= boxes_at) {
                    send_boxes();
                    boxes_at = t0 + std::chrono::milliseconds(100);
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
            // The SDK's own search knows the real model and whether the camera wants a login.
            if (CR_SUCCEEDED(EnumCameraObjects(&cam_list, 3)) && cam_list) {
                for (CrInt32u i = 0; i < cam_list->GetCount() && !info; i++) {
                    auto* o = const_cast<ICrCameraObjectInfo*>(cam_list->GetCameraObjectInfo(i));
                    if (o && to_utf8(o->GetIPAddressChar()) == ip) info = o;
                }
            }
            if (info) {
                LOG("found %s at %s, login %s", to_utf8(info->GetModel()).c_str(), ip.c_str(),
                    info->GetSSHsupport() ? "needed" : "off");
                if (info->GetSSHsupport() == CrSSHsupport_ON && (c.str("user").empty() || c.str("password").empty())) {
                    reply_err(req, "This camera needs its user name and password (Access Authentication is on). "
                                   "On the camera: MENU > Network > Network Option > Access Authen. Settings > "
                                   "Access Authen. Info. Type them into this camera's settings here.");
                    return;
                }
            } else {
                // Not announced (another subnet, or multicast blocked): go straight to the address.
                CrInt8u mac[6] = {0, 0, 0, 0, 0, 0};
                CrCameraDeviceModelList model = CrCameraDeviceModelList::CrCameraDeviceModel_ILCE_7M4;
                CrInt32u ssh = c.str("user").empty() ? 0 : 1;
                CrError e = CreateCameraObjectInfoEthernetConnection(&info, model, (CrInt32u)addr.s_addr, mac, ssh);
                if (CR_FAILED(e) || !info) { reply_err(req, "Could not create connection to " + ip); return; }
                own_info = info;
            }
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
            CrError fe = GetFingerprint(info, fpbuf, &fplen);
            LOG("camera fingerprint: 0x%X, %u characters", (unsigned)fe, (unsigned)fplen);
            if (CR_FAILED(fe) || fplen == 0 || fplen > sizeof fpbuf) {
                reply_err(req, "Couldn't start a secure connection to the camera (0x" + hex(fe) + "). Turn the camera "
                               "off and on, and check that no other app is connected to it.");
                return;
            }
            fp.assign(fpbuf, fplen);
            fp_out = fp;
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
        if (s1_held && connected) press("s1", false, 0);   // never leave the camera half-pressed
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
        else if (cmd == "props") { b.send_props(true); reply_ok(req); }
        else if (cmd == "touch") b.touch(c.real("x", 0.5), c.real("y", 0.5), req);
        else if (cmd == "press") b.press(c.str("button"), c.flag("on"), req);
        else if (cmd == "dump") b.dump(req);
        else if (cmd == "quit") break;
        else reply_err(req, "Unknown command " + cmd);
    }
    b.shutdown();
    Release();
    return 0;
}
