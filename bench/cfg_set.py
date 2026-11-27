"""Cambia la config de una o más placas y sube su config_version (una versión
nueva por placa, máximo de la tabla + 1). Imprime una línea por placa, que el
runner copia a runner.log: "  MAC epoch vN proto=P sleep_time_s=S window=W interval=I".

Uso: cfg_set.py PROTO SLEEP_S WINDOW INTERVAL_S MAC [MAC ...]
     PROTO: 0 MQTT, 1 UDP, 2 TCP, 3 BLE.  SLEEP_S 0 = sin deep sleep.
     INTERVAL_S 0 = sin espera entre paquetes.

Corre en la Pi con ~/bench/venv (psycopg2) y lee el DSN del servidor.
"""
import os
import sys
import time

import psycopg2

sys.path.insert(0, os.path.expanduser("~/Nebula-edge/raspberry/server"))
from system import database_dsn  # noqa: E402

PROTOCOLS = {0, 1, 2, 3}   # INFER (4) no entra en la batería


def main():
    if len(sys.argv) < 6:
        sys.exit(__doc__)
    proto, sleep_s, window, interval = (int(x) for x in sys.argv[1:5])
    macs = sys.argv[5:]
    if proto not in PROTOCOLS:
        sys.exit(f"protocolo {proto} fuera de la batería")
    if sleep_s > 0 and window < 2:
        sys.exit("con deep sleep la ventana tiene que ser 2 o más (ver CLAUDE.md)")

    con = psycopg2.connect(database_dsn())
    con.autocommit = True
    cur = con.cursor()
    for mac in macs:
        cur.execute("SELECT max(config_version) FROM nebulaedge_schema.config")
        v = cur.fetchone()[0] + 1
        cur.execute(
            """UPDATE nebulaedge_schema.config
               SET config_version=%s, protocol_conf=%s, send_interval_s=%s,
                   sleep_time_s=%s, sleep_window_size=%s
               WHERE id_device=%s""",
            (v, proto, interval, sleep_s, window, mac))
        if cur.rowcount != 1:
            print(f"  {mac} SIN FILA en config", flush=True)
            continue
        print(f"  {mac} {time.time():.3f} v{v} proto={proto} sleep_time_s={sleep_s} "
              f"window={window} interval={interval}", flush=True)


if __name__ == "__main__":
    main()
