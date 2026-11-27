"""Tamaño en bytes de cada mensaje: protobuf (schema.proto real) vs JSON.

Genera N mensajes sintéticos por tipo, con valores en los rangos y unidades
que produce el firmware, y mide cada uno en cuatro codificaciones:

  protobuf    : SerializeToString() con el schema_pb2 del servidor, más el byte
                de tipo [PacketType] en los mensajes que lo llevan en el cable:
                desde memoria-v2, todos los de esta tabla (Data_1, Data_2,
                Config, ConfigAck, ModelStatus, ModelChunkRequest, InferResult).
  JSON cJSON  : lo que escribiría cJSON_PrintUnformatted() en el ESP32. cJSON
                guarda todo número como double: un float32 se imprime con
                %1.15g y, si eso no recupera el double, con %1.17g.
  JSON mínimo : cada float32 con la menor cantidad de dígitos que lo recupera
                sin pérdida, sin espacios. Mismos nombres de campo.
  JSON claves cortas : el mínimo con claves de 1 a 3 letras.

El JSON lleva TODOS los campos, también los que valen cero: así los mandaría un
firmware que arma el objeto campo por campo. Protobuf (proto3) omite los ceros.

Uso (desde la raíz del repo):
    raspberry/.venv/bin/python mediciones/tamanos/tamanos.py
    raspberry/.venv/bin/python mediciones/tamanos/tamanos.py --tex anexos/tamanos_mensajes.tex

Escribe resultados.csv junto a este archivo. Con la semilla fija la salida es
la misma en cada corrida.
"""
import argparse
import csv
import json
import random
import statistics
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SCHEMA_DIR = REPO / "raspberry" / "server"

import sys
sys.path.insert(0, str(SCHEMA_DIR))
import schema_pb2 as pb  # noqa: E402

SEED = 20261123
N = 5000
T0 = 1_795_000_000          # ~noviembre de 2026, en segundos desde epoch

rng = random.Random(SEED)


# ------------------------------------------------------------ números float32

def f32(x: float) -> float:
    """Redondea a float32, como queda el valor en el firmware."""
    return struct.unpack("<f", struct.pack("<f", x))[0]


def f32_shortest(x: float) -> str:
    """Menor cantidad de dígitos significativos que recupera el mismo float32."""
    for p in range(1, 10):
        s = "%.*g" % (p, x)
        if f32(float(s)) == x:
            return json.dumps(float(s))
    return json.dumps(x)


def cjson_number(x) -> str:
    """Imita print_number() de cJSON."""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, int):
        return str(x)
    if x == int(x) and abs(x) < 2**53:
        return str(int(x))
    s = "%1.15g" % x
    if float(s) != x:
        s = "%1.17g" % x
    return s


# -------------------------------------------------------------- codificaciones

SHORT_KEYS = {
    "id_device": "id", "config_version_applied": "cv", "time_sent_us": "ts", "seq": "sq",
    "temperature": "t", "press": "p", "hum": "h", "co": "g",
}


def short_key(k: str) -> str:
    return SHORT_KEYS.get(k, "".join(part[0] for part in k.split("_")))


def json_value(v, num) -> str:
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        return "[" + ",".join(num(e) for e in v) + "]"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return num(v)
    return str(v)


def to_json(d: dict, num, short=False) -> str:
    keys, parts = set(), []
    for k, v in d.items():
        key = short_key(k) if short else k
        while key in keys:      # dos campos con la misma abreviatura
            key += "_"
        keys.add(key)
        parts.append(f"{json.dumps(key)}:{json_value(v, num)}")
    return "{" + ",".join(parts) + "}"


# ------------------------------------------------------------------ mensajes

def mac() -> str:
    return "34:85:18:A2:" + ":".join("%02X" % rng.randrange(256) for _ in range(2))


def time_us() -> int:
    return T0 * 1_000_000 + rng.randrange(10**12)


def gen_data_1():
    d = dict(id_device=mac(),
             temperature=f32(rng.uniform(18, 32)),          # °C
             press=rng.randint(99_000, 102_500),            # Pa
             hum=rng.randint(25, 70),                       # %
             co=f32(rng.uniform(5e3, 2e5)),                 # Ω (resistencia de gas cruda)
             config_version_applied=rng.randint(1, 400),
             seq=rng.randint(0, 200_000),
             time_sent_us=time_us())
    return pb.Data_1(**d), d, True


def gen_data_2(with_acc: bool):
    d = dict(id_device=mac())
    for ax in "xyz":                                        # m/s²
        d[f"acc_{ax}"] = f32(rng.gauss(0, 3) + (9.81 if ax == "z" else 0)) if with_acc else 0.0
    for ax in "xyz":                                        # rad/s
        d[f"gyr_{ax}"] = f32(rng.gauss(0, 0.02))
    for ax in "xyz":                                        # µT
        d[f"mag_{ax}"] = f32(rng.uniform(-50, 50))
    d.update(config_version_applied=rng.randint(1, 400),
             seq=rng.randint(0, 200_000),
             time_sent_us=time_us())
    return pb.Data_2(**d), d, True


def gen_config():
    d = dict(id_device=mac(), config_version=rng.randint(1, 400), protocol_conf=rng.randint(0, 4),
             acc_sampling=400, gyro_sensibility=500, bme688_sampling=8, send_interval_s=1,
             sleep_time_s=1, sleep_window_size=10, tcp_port=1819, udp_port=1235,
             host_ip_addr="10.42.0.1",
             ssid="X" * 13, passwd="Y" * 12,    # relleno de largo típico, no son las reales
             mqtt_broker="mqtt://10.42.0.1:1883",
             time_client=T0 + rng.randrange(10**6),
             model_version=0, infer_source=0,
             time_server_us=time_us())
    return pb.Config(**d), d, True


def gen_config_ack():
    d = dict(id_device=mac(), config_version=rng.randint(1, 400), applied=True,
             time_client=T0 + rng.randrange(10**6), model_version_active=0)
    return pb.ConfigAck(**d), d, True


def gen_model_status():
    d = dict(id_device=mac(), model_version=3, state=2, chunks_received=rng.randint(0, 120),
             error=0, config_version_applied=rng.randint(1, 400),
             time_client=T0 + rng.randrange(10**6), model_version_active=3,
             selftest_max_error=f32(rng.uniform(0, 0.01)),
             arena_used_bytes=rng.randint(20_000, 60_000), invoke_us=rng.randint(500, 5000))
    return pb.ModelStatus(**d), d, True


def gen_chunk_request():
    d = dict(id_device=mac(), model_version=3, chunk_index=rng.randint(0, 120))
    return pb.ModelChunkRequest(**d), d, True


def gen_infer_result(c2: bool):
    g = [rng.gammavariate(1, 1) for _ in range(4)]          # Dirichlet(1,1,1,1): 4 clases
    probs = [f32(x / sum(g)) for x in g]
    d = dict(id_device=mac(), request_id=rng.randint(1, 50_000), model_version=3, status=0,
             severity=f32(rng.random()), probs=probs, pred_fault=probs.index(max(probs)),
             feature_us=rng.randint(1000, 20_000) if c2 else 0,
             inference_us=rng.randint(500, 5000),
             config_version_applied=rng.randint(1, 400),
             time_client=T0 + rng.randrange(10**6),
             features=[f32(rng.gauss(0, 5)) for _ in range(20)] if c2 else [],
             input_kind=1 if c2 else 0)
    return pb.InferResult(**d), d, True


# (clave, nombre en la tabla del anexo o None, generador)
CASES = [
    ("data_1", "Data\\_1", gen_data_1),
    # Las dos de Data_2 van en dos líneas para que la tabla quepa en \textwidth.
    ("data_2_acc", "\\makecell[l]{Data\\_2\\\\(con acelerómetro)}", lambda: gen_data_2(True)),
    ("data_2_acc0", "\\makecell[l]{Data\\_2\\\\(acelerómetro en 0)}", lambda: gen_data_2(False)),
    ("config", "Config", gen_config),
    ("config_ack", "ConfigAck", gen_config_ack),
    ("model_status", None, gen_model_status),
    ("model_chunk_request", None, gen_chunk_request),
    ("infer_result_c1", None, lambda: gen_infer_result(False)),
    ("infer_result_c2", None, lambda: gen_infer_result(True)),
]

COLUMNS = ("protobuf", "json_cjson", "json_min", "json_short", "protobuf_zlib", "json_min_zlib")


def measure():
    results = {}
    for key, _, gen in CASES:
        sizes = {c: [] for c in COLUMNS}
        for _ in range(N):
            msg, d, typed = gen()
            raw = msg.SerializeToString()
            type_byte = 1 if typed else 0
            js_min = to_json(d, f32_shortest).encode()
            sizes["protobuf"].append(len(raw) + type_byte)
            sizes["json_cjson"].append(len(to_json(d, cjson_number).encode()))
            sizes["json_min"].append(len(js_min))
            sizes["json_short"].append(len(to_json(d, f32_shortest, short=True).encode()))
            sizes["protobuf_zlib"].append(len(zlib.compress(raw, 9)) + type_byte)
            sizes["json_min_zlib"].append(len(zlib.compress(js_min, 9)))
        results[key] = {c: (min(v), statistics.mean(v), max(v)) for c, v in sizes.items()}
    return results


# ------------------------------------------------------------------- salidas

def write_csv(results, path: Path):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["mensaje"] + [f"{c}_{s}" for c in COLUMNS for s in ("min", "media", "max")])
        for key, _, _ in CASES:
            r = results[key]
            w.writerow([key] + [f"{x:.3f}" if s == 1 else x
                                for c in COLUMNS for s, x in enumerate(r[c])])


def print_table(results):
    print(f"N = {N} mensajes por tipo, semilla {SEED}. Media de bytes.\n")
    print(f"{'mensaje':22s} {'pb':>7s} {'cJSON':>7s} {'mín':>7s} {'corto':>7s} {'mín/pb':>7s} {'corto/pb':>9s}")
    for key, _, _ in CASES:
        r = {c: v[1] for c, v in results[key].items()}
        print(f"{key:22s} {r['protobuf']:7.1f} {r['json_cjson']:7.1f} {r['json_min']:7.1f} "
              f"{r['json_short']:7.1f} {r['json_min']/r['protobuf']:6.2f}x {r['json_short']/r['protobuf']:8.2f}x")


def comma(x: float, decimals: int) -> str:
    return f"{x:.{decimals}f}".replace(".", ",")


TEX_HEAD = r"""% Generado por mediciones/tamanos/tamanos.py (repositorio Nebula-edge).
% No editar los números a mano: volver a correr el script.
% Requiere \usepackage{makecell} en el preámbulo.
\begin{table}[htbp]
  \centering
  \caption{Tamaño promedio por mensaje en protobuf y en JSON equivalente.}
  \label{tab:tamanos_mensajes}
  \begin{tabular}{@{}lrrrrrr@{}}
    \hline
    \textbf{Mensaje}
      & \textbf{\makecell{Protobuf\\(B)}}
      & \textbf{\makecell{JSON\\cJSON\\(B)}}
      & \textbf{\makecell{JSON\\mínimo\\(B)}}
      & \textbf{\makecell{JSON\\claves\\cortas\\(B)}}
      & \textbf{\makecell{Mínimo/\\Protobuf}}
      & \textbf{\makecell{Claves\\cortas/\\Protobuf}} \\
    \hline
"""

TEX_TAIL = r"""    \hline
  \end{tabular}
\end{table}

Se generaron 5000 mensajes sintéticos por tipo, con valores en los rangos y
unidades que entrega el firmware, y cada uno se serializó en protobuf con el
\texttt{schema.proto} que usan el firmware y el servidor, sumando el byte de
tipo que cada mensaje lleva en el cable.
En JSON se usaron los mismos nombres de campo en tres variantes: cJSON
reproduce la salida de \texttt{cJSON\_PrintUnformatted}, que escribe cada
float32 como double con hasta 17 dígitos; mínimo escribe cada float32 con la
menor cantidad de dígitos que lo recupera sin pérdida y sin espacios; y claves
cortas aplica el formato mínimo con nombres de campo de una a tres letras.
"""


def write_tex(results, path: Path):
    rows = []
    for key, label, _ in CASES:
        if label is None:
            continue
        r = {c: v[1] for c, v in results[key].items()}
        cells = [label] + [comma(r[c], 1) for c in ("protobuf", "json_cjson", "json_min", "json_short")]
        cells += [comma(r["json_min"] / r["protobuf"], 2) + r"$\times$",
                  comma(r["json_short"] / r["protobuf"], 2) + r"$\times$"]
        rows.append("    " + " & ".join(cells) + r" \\")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEX_HEAD + "\n".join(rows) + "\n" + TEX_TAIL, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tex", type=Path, help="escribe la tabla del anexo en esta ruta")
    args = ap.parse_args()

    results = measure()
    print_table(results)
    write_csv(results, HERE / "resultados.csv")
    print(f"\nCSV: {HERE / 'resultados.csv'}")
    if args.tex:
        write_tex(results, args.tex)
        print(f"TeX: {args.tex}")


if __name__ == "__main__":
    main()
