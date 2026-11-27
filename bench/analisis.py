#!/usr/bin/env python3
"""Análisis de la batería oficial v2 (bitácora §9.2).

Uso:
  analisis.py DIRECTORIO_DEL_BLOQUE          -> DIRECTORIO/resumen.csv y resumen.txt
  analisis.py --reps DIR_REP1 DIR_REP2 ...   -> mediana e IQR entre repeticiones

DIRECTORIO_DEL_BLOQUE es el que deja bateria_runner.sh: runner.log, ap.log y
export/ (data_1.csv.gz, data_2.csv.gz, server.log.gz).

Por corrida (par INICIO/FIN de runner.log), placa y flujo, sobre el régimen
(desde REGIMEN, o INICIO + 3 min si no hay marca, hasta FIN):
  perdidos    saltos de seq (un seq que baja corta el tramo: es un reinicio)
  latencia    time_server - time_sent, relativa al mínimo de la placa en la
              corrida: cancela el desfase del reloj (ver §6.6). Mediana y p95, ms
  jitter      variación entre paquetes consecutivos de esa latencia (estilo
              RFC 3550): media y p95 de |L[i] - L[i-1]|, ms
  tasa        paquetes/s recibidos en el régimen
  transición  s desde INICIO hasta el primer paquete con la versión nueva
  rssi        media de "signal" del AP para esa placa (MAC WiFi = Bluetooth - 2)
En las corridas E5 además descompone el cambio con el log del servidor:
  t_push      cambio en la base -> "Cambio de protocolo" (detección y empuje)
  t_ack       empuje -> "ACK ... recibido"
  t_reapertura ACK -> primer paquete con la versión nueva
"""
import collections
import csv
import gzip
import os
import re
import statistics as st
import sys
from datetime import datetime, timezone

MARGEN_S = 180


# ------------------------------------------------------------------ lectura
def leer_runner(path):
    runs, cur = [], None
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"(\d+) INICIO (\S+) (.*)", line)
        if m:
            params = dict(re.findall(r"(\w+)=(\S+)", m[3]))
            cur = dict(start=int(m[1]), name=m[2], params=params, versions={}, regimen=None, eventos=[])
            runs.append(cur)
            continue
        if cur is None or "end" in cur:
            continue
        m = re.match(r"\s+(\S+) ([\d.]+) v(\d+) ", line)
        if m:
            cur["versions"][m[1]] = (int(m[3]), float(m[2]))
            continue
        m = re.match(r"(\d+) REGIMEN ", line)
        if m:
            cur["regimen"] = int(m[1]); continue
        m = re.match(r"(\d+) (EVENTO\S*|CAMBIO|ESTACIONA) ?(.*)", line)
        if m:
            cur["eventos"].append((int(m[1]), m[2], m[3].strip())); continue
        m = re.match(r"(\d+) FIN (\S+)", line)
        if m and m[2] == cur["name"]:
            cur["end"] = int(m[1])
    return [r for r in runs if "end" in r]


def leer_datos(path):
    by_dev = collections.defaultdict(list)
    if not os.path.exists(path):
        return by_dev
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for row in csv.reader(f):
            if len(row) < 5 or not row[3]:
                continue
            dev, ts, tsent, seq, ver = row[:5]
            by_dev[dev].append((float(ts), float(tsent) if tsent else None, int(seq), int(ver or 0)))
    for v in by_dev.values():
        v.sort()
    return by_dev


def mac_wifi_a_bt(mac):
    n = int(mac.replace(":", ""), 16) + 2
    return ":".join(f"{(n >> s) & 255:02X}" for s in range(40, -1, -8))


def leer_ap(path):
    """{mac_bt: [(t, signal_dBm, tx_retries, tx_failed)]}"""
    out = collections.defaultdict(list)
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="replace"):
        parts = line.strip().split(";")
        if len(parts) < 3 or "=" in parts[1]:
            continue
        t, mac = float(parts[0]), parts[1].upper()
        kv = dict(p.split("=", 1) for p in parts[2:] if "=" in p)
        sig = re.match(r"\s*(-?\d+)", kv.get("signal", ""))
        if sig:
            out[mac_wifi_a_bt(mac)].append((t, int(sig[1]), int(kv.get("tx retries", 0) or 0),
                                            int(kv.get("tx failed", 0) or 0)))
    return out


def leer_server_log(path):
    """[(epoch, texto)] del log del servidor exportado con `docker logs -t`."""
    out = []
    if not os.path.exists(path):
        return out
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)\d*Z (.*)", line)
            if m:
                t = datetime.strptime(m[1][:26], "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc)
                out.append((t.timestamp(), m[2]))
    return out


# ----------------------------------------------------------------- métricas
def p95(xs):
    xs = sorted(xs)
    return xs[int(0.95 * (len(xs) - 1))] if xs else None


def med(xs):
    return st.median(xs) if xs else None


def flujo(rows, t0, t1, ver_min):
    """Métricas de un flujo de una placa en [t0, t1)."""
    reg = [r for r in rows if t0 <= r[0] < t1 and r[3] >= ver_min]
    seqs = [r[2] for r in reg]
    perdidos, reinicios, tramo = 0, 0, []
    for s in seqs + [None]:
        if s is None or (tramo and s < tramo[-1]):
            if tramo:
                u = sorted(set(tramo))
                perdidos += (u[-1] - u[0] + 1) - len(u)
            if s is not None:
                reinicios += 1
            tramo = []
        if s is not None:
            tramo.append(s)
    lat = [r[0] - r[1] for r in reg if r[1]]
    rel = [(x - min(lat)) * 1000 for x in lat] if lat else []
    jit = [abs(b - a) for a, b in zip(rel, rel[1:])]
    dur = max(t1 - t0, 1)
    return dict(recibidos=len(set(seqs)), perdidos=perdidos, duplicados=len(seqs) - len(set(seqs)),
                reinicios=reinicios, lat_med=med(rel), lat_p95=p95(rel),
                jit_media=(sum(jit) / len(jit)) if jit else None, jit_p95=p95(jit),
                tasa=len(seqs) / dur)


def descomponer_cambio(run, d1, server_log):
    """t_push, t_ack y t_reapertura por placa, para las corridas con cambio de config."""
    out = {}
    for dev, (ver, t_cfg) in run["versions"].items():
        push = next((t for t, s in server_log if t >= t_cfg and dev in s and "Cambio de protocolo" in s), None)
        ack = next((t for t, s in server_log if push and t >= push and dev in s and "ACK" in s
                    and f"v{ver}" in s), None)
        first = next((r[0] for r in d1.get(dev, []) if r[0] >= t_cfg and r[3] >= ver), None)
        out[dev] = dict(t_push=(push - t_cfg) if push else None,
                        t_ack=(ack - push) if (ack and push) else None,
                        t_reapertura=(first - ack) if (first and ack) else None,
                        t_total=(first - t_cfg) if first else None)
    return out


# ------------------------------------------------------------------- bloque
COLS = ["corrida", "proto", "sleep", "window", "interval", "n_config", "n_placas", "flujo",
        "recibidos", "perdidos", "perdida_pct", "duplicados", "reinicios",
        "lat_med_ms", "lat_p95_ms", "jit_media_ms", "jit_p95_ms", "tasa_pkt_s",
        "transicion_s", "rssi_dbm", "tx_retries", "t_push_s", "t_ack_s", "t_reapertura_s", "t_total_s"]


def analizar_bloque(d):
    runs = leer_runner(os.path.join(d, "runner.log"))
    ex = os.path.join(d, "export")
    d1, d2 = leer_datos(os.path.join(ex, "data_1.csv.gz")), leer_datos(os.path.join(ex, "data_2.csv.gz"))
    ap = leer_ap(os.path.join(d, "ap.log"))
    slog = leer_server_log(os.path.join(ex, "server.log.gz"))
    filas = []
    for run in runs:
        t0 = run["regimen"] or run["start"] + MARGEN_S
        t1 = run["end"]
        p = run["params"]
        cambio = descomponer_cambio(run, d1, slog) if run["versions"] else {}
        for nombre, data in (("D1", d1), ("D2", d2)):
            por_placa = {}
            for dev, rows in data.items():
                ver = run["versions"].get(dev, (0, 0))[0]
                m = flujo(rows, t0, t1, ver)
                if m["recibidos"]:
                    por_placa[dev] = m
            if not por_placa:
                continue
            rec = sum(m["recibidos"] for m in por_placa.values())
            per = sum(m["perdidos"] for m in por_placa.values())
            trans = []
            for dev, (ver, _) in run["versions"].items():
                first = next((r[0] for r in data.get(dev, []) if r[0] >= run["start"] and r[3] >= ver), None)
                if first:
                    trans.append(first - run["start"])
            rssi = [s for dev in por_placa for (t, s, _, _) in ap.get(dev, []) if t0 <= t < t1]
            retr = []
            for dev in por_placa:
                muestras = [(t, r) for (t, _, r, _) in ap.get(dev, []) if t0 <= t < t1]
                if len(muestras) > 1:
                    retr.append(muestras[-1][1] - muestras[0][1])
            vals = lambda k: [m[k] for m in por_placa.values() if m[k] is not None]
            cv = lambda k: [c[k] for c in cambio.values() if c[k] is not None]
            filas.append(dict(
                corrida=run["name"], proto=p.get("proto"), sleep=p.get("sleep"), window=p.get("window"),
                interval=p.get("interval"), n_config=p.get("n"), n_placas=len(por_placa), flujo=nombre,
                recibidos=rec, perdidos=per, perdida_pct=round(100 * per / (rec + per), 3) if rec + per else 0,
                duplicados=sum(vals("duplicados")), reinicios=sum(vals("reinicios")),
                lat_med_ms=med(vals("lat_med")), lat_p95_ms=med(vals("lat_p95")),
                jit_media_ms=med(vals("jit_media")), jit_p95_ms=med(vals("jit_p95")),
                tasa_pkt_s=round(sum(vals("tasa")), 3), transicion_s=med(trans),
                rssi_dbm=round(st.mean(rssi), 1) if rssi else None, tx_retries=sum(retr) if retr else None,
                t_push_s=med(cv("t_push")), t_ack_s=med(cv("t_ack")),
                t_reapertura_s=med(cv("t_reapertura")), t_total_s=med(cv("t_total"))))
    escribir(d, filas)
    return filas


def fmt(v):
    if v is None:
        return ""
    return f"{v:.2f}" if isinstance(v, float) else str(v)


def escribir(d, filas, nombre="resumen"):
    with open(os.path.join(d, nombre + ".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0].keys()) if filas else COLS)
        w.writeheader()
        for r in filas:
            w.writerow({k: fmt(v) for k, v in r.items()})
    with open(os.path.join(d, nombre + ".txt"), "w", encoding="utf-8") as f:
        for r in filas:
            f.write("  ".join(f"{k}={fmt(v)}" for k, v in r.items() if v not in (None, "")) + "\n")
    print(f"{len(filas)} filas -> {os.path.join(d, nombre)}.csv/.txt")


# ------------------------------------------------------------- repeticiones
NUM = ["recibidos", "perdidos", "perdida_pct", "lat_med_ms", "lat_p95_ms", "jit_media_ms", "jit_p95_ms",
       "tasa_pkt_s", "transicion_s", "rssi_dbm", "t_push_s", "t_ack_s", "t_reapertura_s", "t_total_s"]


def entre_repeticiones(dirs):
    grupos = collections.defaultdict(list)
    for d in dirs:
        path = os.path.join(d, "resumen.csv")
        if not os.path.exists(path):
            analizar_bloque(d)
        for r in csv.DictReader(open(path, encoding="utf-8")):
            grupos[(re.sub(r"_r\d+$", "", r["corrida"]), r["flujo"])].append(r)
    filas = []
    for (corrida, fl), rs in sorted(grupos.items()):
        fila = dict(corrida=corrida, flujo=fl, repeticiones=len(rs))
        for k in NUM:
            xs = sorted(float(r[k]) for r in rs if r.get(k))
            if not xs:
                continue
            q = st.quantiles(xs, n=4) if len(xs) >= 2 else [xs[0], xs[0], xs[0]]
            fila[k + "_mediana"] = round(st.median(xs), 3)
            fila[k + "_iqr"] = round(q[2] - q[0], 3)
        filas.append(fila)
    salida = os.path.commonpath([os.path.abspath(d) for d in dirs])
    escribir(salida, filas, "resumen_repeticiones")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if sys.argv[1] == "--reps":
        entre_repeticiones(sys.argv[2:])
    else:
        analizar_bloque(sys.argv[1])
