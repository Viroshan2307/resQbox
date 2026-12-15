/*
 * resQbox crash detector, C++ port of resqbox/detection.py (line for line).
 *
 * Plain C++ with no Arduino calls, so the same file runs on the ESP32 and in
 * the host test (firmware/test/test_detector.cpp), which replays the CSV
 * traces in tests/data through this code and through the Python detector and
 * checks that both give the same answer.
 *
 * Three checks: impact (|a| over a threshold for >= 20 ms), rollover (gravity
 * tilt past 60 deg held 1.5 s, only if the vehicle was moving), sudden stop
 * (GPS speed from > 20 to < 3 km/h within 4 s). Two of three within 5 s, or
 * one very severe impact, means CRASH.
 *
 * Thresholds are DESIGN TARGETS, not validated on a real vehicle. The bench
 * profile (lower g and speeds) is for toy-car tests and the Wokwi simulator.
 */
#ifndef RESQBOX_DETECTOR_H
#define RESQBOX_DETECTOR_H

#include <math.h>
#include <stdint.h>

#ifndef RQ_F_IMPACT          /* same values as resqbox_protocol.h */
#define RQ_F_IMPACT      0x01
#define RQ_F_ROLLOVER    0x02
#define RQ_F_SUDDEN_STOP 0x04
#endif

struct RqDetectorConfig {
    int    sample_hz          = 100;
    double impact_g           = 4.0;   // |a| at or above this counts as an impact...
    int    impact_min_samples = 2;     // ...if it lasts at least this many samples
    double severe_impact_g    = 12.0;  // one check alone is enough above this
    double rollover_deg       = 60.0;
    double rollover_hold_s    = 1.5;
    double motion_floor_kmh   = 10.0;
    double motion_lookback_s  = 10.0;
    double tilt_lpf_alpha     = 0.05;
    double stop_from_kmh      = 20.0;
    double stop_to_kmh        = 3.0;
    double stop_within_s      = 4.0;
    double vote_window_s      = 5.0;
    int    votes_needed       = 2;

    static RqDetectorConfig bench() {           // DetectorConfig.bench() in Python
        RqDetectorConfig c;
        c.impact_g = 1.8; c.severe_impact_g = 6.0;
        c.stop_from_kmh = 4.0; c.stop_to_kmh = 0.8; c.motion_floor_kmh = 2.0;
        return c;
    }
};

struct RqCrashEvent {
    double  t;                 // time the vote passed (s)
    bool    has_impact_t;
    double  impact_t;
    uint8_t flags;             // RQ_F_IMPACT | RQ_F_ROLLOVER | RQ_F_SUDDEN_STOP
    double  peak_g;
    double  tilt_deg;
    double  speed_before_kmh;
    double  min_speed_after_kmh;
    int detect_ms() const {
        double start = has_impact_t ? impact_t : t;
        int ms = (int)((t - start) * 1000.0);
        return ms < 0 ? 0 : ms;
    }
};

class RqCrashDetector {
public:
    static const int GPS_N = 20;   // int(max(stop_within_s, motion_lookback_s)) + 10 with the defaults

    explicit RqCrashDetector(const RqDetectorConfig &c = RqDetectorConfig()) : cfg(c) { reset(); }

    void reset() {
        gps_len = gps_head = 0;
        grav[0] = 0; grav[1] = 0; grav[2] = 1;
        over_count = 0;
        has_tilt_since = false; tilt_since = 0;
        has_impact = has_rollover = has_stop = false;
        last_impact_t = last_rollover_t = last_stop_t = 0;
        peak_g = 0; peak_t = -1e9; max_g = 0; tilt_deg = 0;
        fired = false;
    }

    /* One GPS fix (1 Hz): t in s, speed in km/h. */
    void update_gps(double t, double speed_kmh) {
        gps_push(t, speed_kmh);
        if (speed_kmh <= cfg.stop_to_kmh) {
            for (int i = 0; i < gps_len; i++) {
                double t0, v0; gps_at(i, t0, v0);
                if (v0 >= cfg.stop_from_kmh && t - t0 <= cfg.stop_within_s) {
                    has_stop = true; last_stop_t = t;
                    break;
                }
            }
        }
    }

    /* One IMU sample (100 Hz), in g, vehicle frame (x forward, y left, z up).
     * Returns true and fills *evt when the vote passes (once per reset). */
    bool update(double t, double ax, double ay, double az, RqCrashEvent *evt) {
        double mag = sqrt(ax * ax + ay * ay + az * az);

        // 1. impact
        if (mag >= cfg.impact_g) {
            over_count++;
            if (over_count == cfg.impact_min_samples) {
                has_impact = true;
                last_impact_t = t - (double)(cfg.impact_min_samples - 1) / cfg.sample_hz;
            }
        } else {
            over_count = 0;
        }
        if (mag > max_g) max_g = mag;
        if (mag > peak_g || t - peak_t > cfg.vote_window_s) { peak_g = mag; peak_t = t; }

        // 2. rollover: low-passed gravity direction vs. the vehicle z axis
        if (mag < 2.0) {
            double a = cfg.tilt_lpf_alpha, v[3] = {ax, ay, az};
            for (int i = 0; i < 3; i++) grav[i] = grav[i] + a * (v[i] - grav[i]);
        }
        double gn = sqrt(grav[0] * grav[0] + grav[1] * grav[1] + grav[2] * grav[2]);
        if (gn == 0) gn = 1.0;
        double c = grav[2] / gn;
        if (c > 1.0) c = 1.0;
        if (c < -1.0) c = -1.0;
        tilt_deg = acos(c) * 180.0 / M_PI;
        if (tilt_deg >= cfg.rollover_deg) {
            if (!has_tilt_since) { has_tilt_since = true; tilt_since = t; }
            else if (t - tilt_since >= cfg.rollover_hold_s && was_moving(tilt_since)) {
                has_rollover = true; last_rollover_t = t;
            }
        } else {
            has_tilt_since = false;
        }

        if (fired) return false;
        return vote(t, evt);
    }

    RqDetectorConfig cfg;
    double peak_g, max_g, tilt_deg;
    bool fired;
    bool has_impact, has_rollover, has_stop;
    double last_impact_t, last_rollover_t, last_stop_t;

private:
    double gps_t[GPS_N], gps_v[GPS_N];
    int gps_len, gps_head;
    double grav[3];
    int over_count;
    bool has_tilt_since; double tilt_since;
    double peak_t;

    void gps_push(double t, double v) {
        int idx = (gps_head + gps_len) % GPS_N;
        if (gps_len == GPS_N) { gps_head = (gps_head + 1) % GPS_N; idx = (gps_head + GPS_N - 1) % GPS_N; }
        else gps_len++;
        gps_t[idx] = t; gps_v[idx] = v;
    }
    void gps_at(int i, double &t, double &v) const {   // i = 0 is the oldest
        int k = (gps_head + i) % GPS_N; t = gps_t[k]; v = gps_v[k];
    }

    /* A parked car does not roll over by itself (a box knocked onto its side does
     * tilt). Require motion before the tilt began; no GPS fix in the window = allow. */
    bool was_moving(double t_tilt) const {
        bool any = false; double mx = 0;
        for (int i = 0; i < gps_len; i++) {
            double tg, v; gps_at(i, tg, v);
            if (t_tilt - cfg.motion_lookback_s <= tg && tg <= t_tilt) {
                if (!any || v > mx) mx = v;
                any = true;
            }
        }
        return !any || mx >= cfg.motion_floor_kmh;
    }

    bool recent(bool has, double t_evt, double now) const { return has && now - t_evt <= cfg.vote_window_s; }

    bool vote(double now, RqCrashEvent *evt) {
        uint8_t flags = 0;
        if (recent(has_impact, last_impact_t, now))     flags |= RQ_F_IMPACT;
        if (recent(has_rollover, last_rollover_t, now)) flags |= RQ_F_ROLLOVER;
        if (recent(has_stop, last_stop_t, now))         flags |= RQ_F_SUDDEN_STOP;
        int votes = (flags & 1) + ((flags >> 1) & 1) + ((flags >> 2) & 1);
        bool severe = (flags & RQ_F_IMPACT) && peak_g >= cfg.severe_impact_g;
        if (votes < cfg.votes_needed && !severe) return false;
        fired = true;
        if (evt) {
            // speed before the impact: max of fixes up to the impact (all fixes if none)
            bool any_before = false, any = false; double before = 0, all = 0;
            for (int i = 0; i < gps_len; i++) {
                double tg, v; gps_at(i, tg, v);
                if (!any || v > all) all = v;
                any = true;
                if (!has_impact || tg <= last_impact_t) {
                    if (!any_before || v > before) before = v;
                    any_before = true;
                }
            }
            double after = 0; bool any_after = false;
            for (int i = gps_len > 3 ? gps_len - 3 : 0; i < gps_len; i++) {
                double tg, v; gps_at(i, tg, v);
                if (!any_after || v < after) after = v;
                any_after = true;
            }
            evt->t = now;
            evt->has_impact_t = (flags & RQ_F_IMPACT) != 0;
            evt->impact_t = last_impact_t;
            evt->flags = flags;
            evt->peak_g = round(peak_g * 100.0) / 100.0;
            evt->tilt_deg = round(tilt_deg * 10.0) / 10.0;
            evt->speed_before_kmh = any_before ? before : (any ? all : 0.0);
            evt->min_speed_after_kmh = any_after ? after : 0.0;
        }
        return true;
    }
};

/* Buzzer + LED countdown: the driver can cancel, otherwise it expires and the alert goes out. */
enum RqCancelState { RQ_COUNTING, RQ_CANCELLED, RQ_EXPIRED };

struct RqCancelWindow {
    double started_at = 0, seconds = 15.0;
    RqCancelState state = RQ_EXPIRED;
    void start(double now, double secs = 15.0) { started_at = now; seconds = secs; state = RQ_COUNTING; }
    double remaining(double now) const { double r = started_at + seconds - now; return r > 0 ? r : 0; }
    bool cancel(double now) {
        if (state == RQ_COUNTING && now < started_at + seconds) { state = RQ_CANCELLED; return true; }
        return false;
    }
    RqCancelState tick(double now) {
        if (state == RQ_COUNTING && now >= started_at + seconds) state = RQ_EXPIRED;
        return state;
    }
};

#endif
