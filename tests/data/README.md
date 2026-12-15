Put recorded sensor traces from the real board here (Phase 1), one CSV per run:

    kind,t,a,b,c
    imu,0.000,0.0123,-0.0040,0.9981     # t in s; ax, ay, az in g (x forward, y left, z up)
    gps,0.000,42.10,,                   # t in s; speed in km/h

Name them `crash_*.csv` or `nocrash_*.csv`. `resqbox.sensors.load_csv()` reads them,
and `python scripts/export_traces.py` writes the simulated scenarios in the same format.
