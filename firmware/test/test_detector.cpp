/* Host build of the firmware crash detector (firmware/wokwi/detector.h).
 * Reads a sensor trace CSV (kind,t,a,b,c as in tests/data) and prints the
 * detector's verdict as one JSON line. tests/test_firmware_detector.py runs
 * every trace through this and through resqbox/detection.py and compares.
 *
 *   g++ -std=c++11 -O2 -o test_detector test_detector.cpp
 *   ./test_detector ../../tests/data/sim_frontal_crash.csv [bench]
 */
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <algorithm>
#include "../wokwi/detector.h"

struct Row { double t, a, b, c; };

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: %s trace.csv [bench]\n", argv[0]); return 2; }
    FILE *f = fopen(argv[1], "r");
    if (!f) { perror(argv[1]); return 2; }
    std::vector<Row> imu, gps;
    char line[256];
    while (fgets(line, sizeof line, f)) {
        char kind[8] = {0};
        double t = 0, a = 0, b = 0, c = 0;
        char *p = strchr(line, ',');
        if (!p) continue;
        size_t n = (size_t)(p - line);
        if (n >= sizeof kind) continue;
        memcpy(kind, line, n);
        char *q = p + 1;
        t = strtod(q, &q); if (*q == ',') q++;
        a = strtod(q, &q); if (*q == ',') q++;
        b = strtod(q, &q); if (*q == ',') q++;
        c = strtod(q, &q);
        if (!strcmp(kind, "imu")) imu.push_back({t, a, b, c});
        else if (!strcmp(kind, "gps")) gps.push_back({t, a, 0, 0});
    }
    fclose(f);
    std::stable_sort(gps.begin(), gps.end(), [](const Row &x, const Row &y) { return x.t < y.t; });

    RqCrashDetector det(argc > 2 && !strcmp(argv[2], "bench") ? RqDetectorConfig::bench() : RqDetectorConfig());
    size_t gi = 0;
    RqCrashEvent e;
    for (const Row &s : imu) {          // same interleaving as resqbox.sensors.replay()
        while (gi < gps.size() && gps[gi].t <= s.t) { det.update_gps(gps[gi].t, gps[gi].a); gi++; }
        if (det.update(s.t, s.a, s.b, s.c, &e)) {
            printf("{\"fired\": true, \"t\": %.3f, \"flags\": %d, \"peak_g\": %.2f, \"tilt_deg\": %.1f, "
                   "\"speed_before_kmh\": %.2f, \"min_speed_after_kmh\": %.2f, \"detect_ms\": %d}\n",
                   e.t, e.flags, e.peak_g, e.tilt_deg, e.speed_before_kmh, e.min_speed_after_kmh, e.detect_ms());
            return 0;
        }
    }
    printf("{\"fired\": false, \"max_g\": %.2f, \"tilt_deg\": %.1f}\n", det.max_g, det.tilt_deg);
    return 0;
}
