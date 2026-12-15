/*
 * GPS sim: a Wokwi custom chip that stands in for the NEO-6M GPS module.
 *
 * Wokwi has no GPS part, so this chip does what the NEO-6M does on its TX
 * pin: one $GPRMC and one $GPGGA NMEA sentence per second at 9600 baud. The
 * firmware parses them with TinyGPS++ exactly as it will on the real module.
 *
 * The "vehicle" drives along the Namakkal - Kolli Hills ghat road (the same
 * road as the web simulation, into its no-network ghat section) at the speed
 * set with the "Vehicle speed" slider. Drag the slider to 0 quickly to make a
 * sudden stop. Set "GPS fix" to 0 to simulate a lost fix (tunnel, antenna).
 * The UTC date is left empty: the simulator has no wall clock, so the
 * firmware takes the time from the network instead.
 *
 * The #ifndef ARDUINO guard keeps this file out of the ESP32 build: the Arduino
 * IDE compiles every .c file in the sketch folder, Wokwi builds it as a chip.
 */
#ifndef ARDUINO
#include "wokwi-api.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#define RQ_PI 3.14159265358979323846

static const double ROUTE[][2] = {
    {11.247354, 78.261221},
    {11.250887, 78.260916},
    {11.254202, 78.261653},
    {11.253275, 78.265009},
    {11.251440, 78.268103},
    {11.250834, 78.271431},
    {11.254258, 78.271922},
    {11.257790, 78.271619},
    {11.260977, 78.272549},
    {11.259893, 78.275890},
    {11.258063, 78.278986},
    {11.257683, 78.282277},
    {11.261161, 78.282623},
    {11.264694, 78.282324},
    {11.267731, 78.283451},
    {11.266510, 78.286771},
    {11.264687, 78.289870},
    {11.264567, 78.293078},
    {11.268065, 78.293322},
    {11.271598, 78.293031},
    {11.274467, 78.294356},
    {11.273127, 78.297651},
    {11.271313, 78.300756},
    {11.271456, 78.303866},
    {11.274968, 78.304020},
    {11.278502, 78.303740},
    {11.281184, 78.305263},
    {11.279742, 78.308531},
    {11.277941, 78.311643},
    {11.278350, 78.314643},
    {11.281872, 78.314717}

};
#define ROUTE_N ((int)(sizeof(ROUTE) / sizeof(ROUTE[0])))

typedef struct {
  uart_dev_t uart;
  uint32_t speed_attr, fix_attr;
  double s_km;          /* distance along the route */
  int dir;              /* +1 towards the hills, -1 back */
  uint32_t seconds;
} chip_state_t;

static double dist_km(const double *a, const double *b) {
  double k = RQ_PI / 180.0;
  double dlat = (b[0] - a[0]) * k, dlon = (b[1] - a[1]) * k;
  double h = sin(dlat / 2) * sin(dlat / 2) + cos(a[0] * k) * cos(b[0] * k) * sin(dlon / 2) * sin(dlon / 2);
  return 2 * 6371.0 * asin(sqrt(h));
}

static double route_len(void) {
  double s = 0;
  for (int i = 1; i < ROUTE_N; i++) s += dist_km(ROUTE[i - 1], ROUTE[i]);
  return s;
}

static void point_at(double s, double *lat, double *lon, double *course) {
  for (int i = 1; i < ROUTE_N; i++) {
    double seg = dist_km(ROUTE[i - 1], ROUTE[i]);
    if (s <= seg || i == ROUTE_N - 1) {
      double f = seg > 0 ? s / seg : 0;
      if (f > 1) f = 1;
      *lat = ROUTE[i - 1][0] + f * (ROUTE[i][0] - ROUTE[i - 1][0]);
      *lon = ROUTE[i - 1][1] + f * (ROUTE[i][1] - ROUTE[i - 1][1]);
      double y = sin((ROUTE[i][1] - ROUTE[i - 1][1]) * RQ_PI / 180) * cos(ROUTE[i][0] * RQ_PI / 180);
      double x = cos(ROUTE[i - 1][0] * RQ_PI / 180) * sin(ROUTE[i][0] * RQ_PI / 180) -
                 sin(ROUTE[i - 1][0] * RQ_PI / 180) * cos(ROUTE[i][0] * RQ_PI / 180) *
                 cos((ROUTE[i][1] - ROUTE[i - 1][1]) * RQ_PI / 180);
      *course = fmod(atan2(y, x) * 180 / RQ_PI + 360, 360);
      return;
    }
    s -= seg;
  }
}

/* degrees -> NMEA ddmm.mmmmm / dddmm.mmmmm */
static void nmea_coord(char *out, double deg, int lon) {
  double a = fabs(deg);
  int d = (int)a;
  double m = (a - d) * 60.0;
  if (lon) sprintf(out, "%03d%08.5f", d, m);
  else sprintf(out, "%02d%08.5f", d, m);
}

/* Both sentences of a second go out in one UART write (a write must finish before the next starts). */
static char out_buf[256];
static int out_len;

static void add_sentence(const char *body) {
  uint8_t cs = 0;
  for (const char *p = body; *p; p++) cs ^= (uint8_t)*p;
  out_len += snprintf(out_buf + out_len, sizeof out_buf - out_len, "$%s*%02X\r\n", body, cs);
}

static void on_second(void *user_data) {
  chip_state_t *chip = (chip_state_t *)user_data;
  double kmh = attr_read_float(chip->speed_attr);
  int fix = attr_read_float(chip->fix_attr) >= 0.5;
  double len = route_len();

  chip->s_km += chip->dir * kmh / 3600.0;
  if (chip->s_km >= len) { chip->s_km = len; chip->dir = -1; }
  if (chip->s_km <= 0) { chip->s_km = 0; chip->dir = 1; }
  double lat, lon, course;
  point_at(chip->s_km, &lat, &lon, &course);
  if (chip->dir < 0) course = fmod(course + 180, 360);

  uint32_t t = chip->seconds++;
  char hms[16], la[20], lo[20];
  sprintf(hms, "%02u%02u%02u.00", (unsigned)(t / 3600 % 24), (unsigned)(t / 60 % 60), (unsigned)(t % 60));
  nmea_coord(la, lat, 0);
  nmea_coord(lo, lon, 1);
  static char body[112];
  out_len = 0;
  if (fix) {
    snprintf(body, sizeof body, "GPRMC,%s,A,%s,%c,%s,%c,%.2f,%.1f,,,,A", hms, la, lat >= 0 ? 'N' : 'S',
             lo, lon >= 0 ? 'E' : 'W', kmh / 1.852, course);
    add_sentence(body);
    snprintf(body, sizeof body, "GPGGA,%s,%s,%c,%s,%c,1,08,0.9,1050.0,M,-86.0,M,,", hms, la, lat >= 0 ? 'N' : 'S',
             lo, lon >= 0 ? 'E' : 'W');
    add_sentence(body);
  } else {
    snprintf(body, sizeof body, "GPRMC,%s,V,,,,,,,,,,N", hms);
    add_sentence(body);
    snprintf(body, sizeof body, "GPGGA,%s,,,,,0,00,99.9,,,,,,", hms);
    add_sentence(body);
  }
  uart_write(chip->uart, (uint8_t *)out_buf, (uint32_t)out_len);
}

void chip_init(void) {
  chip_state_t *chip = malloc(sizeof(chip_state_t));
  memset(chip, 0, sizeof *chip);
  chip->dir = 1;
  chip->speed_attr = attr_init_float("speed", 40.0);
  chip->fix_attr = attr_init_float("fix", 1.0);
  const uart_config_t uart_config = {
    .tx = pin_init("TX", INPUT_PULLUP),
    .rx = pin_init("RX", INPUT),
    .baud_rate = 9600,
    .rx_data = NULL,
    .write_done = NULL,
    .user_data = chip,
  };
  chip->uart = uart_init(&uart_config);
  const timer_config_t timer_config = { .callback = on_second, .user_data = chip };
  timer_t timer = timer_init(&timer_config);
  timer_start(timer, 1000000, true);
  printf("GPS sim ready: NMEA at 9600 baud, 1 Hz\n");
}

#endif /* ARDUINO */
