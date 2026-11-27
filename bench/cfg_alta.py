"""Da de alta placas nuevas en la tabla config, copiando la fila de una placa de
referencia y asignando a cada una puertos UDP y TCP propios (el siguiente libre
por encima del máximo de la tabla). Una placa que ya tiene fila no se toca.

Uso: cfg_alta.py MAC_REFERENCIA MAC [MAC ...]
     Las MAC son las Bluetooth (en mayúsculas, con dos puntos).

Imprime al final la línea GENERICAS="..." para pegar en placas.conf.
Corre en la Pi con ~/bench/venv.
"""
import os
import re
import sys

import psycopg2

sys.path.insert(0, os.path.expanduser("~/Nebula-edge/raspberry/server"))
from system import database_dsn  # noqa: E402

MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
COLUMNS = ("protocol_conf", "acc_sampling", "gyro_sensibility", "bme688_sampling",
           "send_interval_s", "sleep_time_s", "sleep_window_size", "mqtt_broker",
           "model_version", "infer_source")


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    ref, macs = sys.argv[1], sys.argv[2:]
    for m in [ref] + macs:
        if not MAC_RE.match(m):
            sys.exit(f"MAC inválida: {m!r} (mayúsculas y dos puntos)")

    con = psycopg2.connect(database_dsn())
    con.autocommit = True
    cur = con.cursor()
    cur.execute(f"SELECT {', '.join(COLUMNS)} FROM nebulaedge_schema.config WHERE id_device=%s", (ref,))
    template = cur.fetchone()
    if template is None:
        sys.exit(f"la placa de referencia {ref} no tiene fila en config")

    cur.execute("SELECT coalesce(max(udp_port), 1233), coalesce(max(tcp_port), 1821), "
                "coalesce(max(config_version), 0) FROM nebulaedge_schema.config")
    udp, tcp, version = cur.fetchone()

    added = []
    for mac in macs:
        cur.execute("SELECT 1 FROM nebulaedge_schema.config WHERE id_device=%s", (mac,))
        if cur.fetchone():
            print(f"  {mac} ya tenía fila: no se toca")
            added.append(mac)
            continue
        udp, tcp, version = udp + 1, tcp + 1, version + 1
        cur.execute(
            f"""INSERT INTO nebulaedge_schema.config
                (id_device, config_version, udp_port, tcp_port, {', '.join(COLUMNS)})
                VALUES (%s, %s, %s, %s, {', '.join(['%s'] * len(COLUMNS))})""",
            (mac, version, udp, tcp, *template))
        print(f"  {mac} alta: v{version} udp={udp} tcp={tcp}")
        added.append(mac)

    print(f'\nGENERICAS="{" ".join(added)}"')


if __name__ == "__main__":
    main()
