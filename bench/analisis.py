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
  atrasados   paquetes que llegan más de ATRASO_S por sobre la latencia típica
              de la placa (time_server - time_sent): se cuentan y se excluyen
              del resto, para que su seq viejo no se lea como un reinicio
  latencia    time_server - time_sent, relativa al mínimo de la placa en la
              corrida: cancela el desfase del reloj (ver §6.6). Mediana y p95, ms
  jitter      variación de la latencia entre paquetes consecutivos: media y p95
              de |L[i] - L[i-1]|, ms. NO es el estimador suavizado de RFC 3550
              (J += (|D| - J)/16): es la diferencia simple, sin suavizar
  tasa        paquetes/s recibidos en el régimen
  transición  s desde INICIO hasta el primer paquete con la versión nueva
  rssi        media de "signal" del AP para esa placa (MAC WiFi = Bluetooth - 2)
En las corridas con cambio de config además descompone el cambio con el log
del servidor (mediana entre placas):
  t_push      cambio en la base -> "Cambio de protocolo" (detección y empuje)
  t_ack       empuje -> "ACK ... recibido"
  t_reapertura ACK -> primer paquete con la versión nueva
y lo mide en el nodo, con los paquetes (fuera del régimen):
  pausa_nodo  llegada al servidor del último paquete con la versión vieja ->
              llegada del primero con la nueva, s (mediana entre placas). Se
              mide con time_server y no con time_sent: el cambio resincroniza
              el reloj de la placa, y tras un sueño largo ese salto daba pausas
              negativas (-86 s en el ensayo de E7 del 03-12). La diferencia de
              red entre ambos paquetes es de ms. Con deep sleep incluye el
              sueño. Solo si el último paquete viejo es de menos de
              PAUSA_MAX_S antes del cambio
  perdidos_cambio  saltos de seq entre esos dos paquetes, sumados entre placas:
              lo que se descartó al vaciar la cola en el cambio. seq sigue al
              cambiar de protocolo; si baja, es un reinicio (reinicios_cambio)
En las corridas con EVENTO/EVENTO_FIN (fallas, E7), por placa:
  recup       EVENTO_FIN (servicio o AP de vuelta) -> primer paquete recibido
              después, s. recup_med_s y recup_max_s entre placas
  sin_recuperar  placas sin ningún paquete entre EVENTO_FIN y FIN
  hueco_max   mayor silencio entre paquetes consecutivos de la placa desde
              30 s antes de EVENTO hasta FIN, s (incluye la falla). Máximo
              entre placas
En las corridas con deep sleep, por placa, sobre el régimen:
  ciclos      ciclos de despertar completos vistos (un ciclo empieza tras un
              silencio de más de la mitad del sueño)
  ciclo_s     mediana entre comienzos de ciclos consecutivos, s
  despierto_s mediana de primer -> último paquete de cada ciclo, s: el tiempo
              despierto CON datos; no incluye arranque, conexión ni el cierre
  arranque_s  ciclo_s - sleep - despierto_s: arranque, conexión y cierre
  deriva_ms   salto del reloj de la placa en cada sueño, contra la hora del
              servidor (Pi con NTP): latencia cruda (time_server - time_sent)
              mínima de los primeros DERIVA_BORDE paquetes de un ciclo menos la
              mínima de los últimos DERIVA_BORDE del ciclo anterior, ms;
              mediana entre sueños y entre placas. Positivo = la placa se
              atrasa, como en mediciones/deriva (salto = c + k·T). time_sent
              se marca al enviar, así que la cola de la ventana no entra. El
              mínimo de 3 y no el primer paquete solo: el primero tras
              conectar llega ~40 ms más lento en TCP y MQTT (E1 rep 1 del
              01-12: 107 ms con 1 paquete, 68 con 3 y 67 con 5). La resincronización de hora del servidor (cada
              300 s) cae dentro de un ciclo despierto, no entre el último y
              el primero, y si alguna vez cae entre ellos ese salto sale con
              el signo contrario: la mediana lo descarta
Criterio de Cambio (cambios.csv y criterio_cambio.csv/.txt): una fila por
placa y por cambio de config (corrida con versión nueva): pausa_s,
perdidos, reinicio y t_total_s, con el sleep de la corrida. criterio_cambio
junta todos los cambios por bloque (prefijo de la corrida: E5, E10, E1...) y
por sueño (sin = sleep 0, con = sleep > 0): cambios, reinicios, pausa mediana
y p95, % de pausas < PAUSA_CRITERIO_S y si cumple (sin sueño: 0 reinicios y
p95 < 15 s). Con --reps junta los cambios de todas las repeticiones: el
criterio es sobre el 95 % de los cambios, no sobre la mediana por corrida.
Recursos del servidor (salud.log, una muestra por minuto), sobre el régimen:
  pi_cpu_med/max    CPU de la Pi entera, % (100 = los 4 núcleos), mediana y máximo
  nucleo_max        el núcleo más cargado en el peor minuto, % (un proceso de
                    Python usa un solo núcleo: si este llega a ~100, ese es el techo)
  srv_cpu_med/max   CPU del contenedor del servidor (docker stats, 100 = un núcleo)
  db_cpu_med, mqtt_cpu_med  lo mismo para Postgres y Mosquitto
  srv_rss_max_mb, db_rss_max_mb  memoria residente máxima de server y db
  mem_pi_max_mb     memoria usada de la Pi, máxima
  temp_max          temperatura máxima de la CPU de la Pi, °C
  freno             1 si en algún minuto la Pi estaba frenada (throttled & 0xF)
Los salud.log anteriores al 03-12 no traen CPU de la Pi ni memoria: esas
columnas quedan vacías.
Energía (bloque energia, si existe energia.csv con los mAh anotados):
  ma_prom        corriente promedio de la placa en el régimen: (mah_fin -
                 mah_inicio) / horas entre hora_inicio y hora_fin, mA
  potencia_w     ma_prom x voltios (los del medidor; 5,0 si no se anotaron), W
  mj_por_paquete energía del régimen / paquetes enviados (Data_1 + Data_2,
                 recibidos + perdidos), mJ
  horas_lipo     duración con una LiPo de referencia de 1400 mAh a 3,7 V
                 (5,18 Wh, como De La Fuente et al. 2025), sin contar la
                 eficiencia del regulador: 5,18 / potencia_w, h
  Es la placa completa a 5 V (reguladores, LED, sensores), no el chip solo,
  y el medidor cuenta de a 1 mAh.
Memoria del nodo (solo placas con log serie, serie_*.log): memoria.csv/.txt
con los reportes "MEM [..] libre= mayor= minimo=" (cada 60 s en régimen):
muestras, libre mínima, mediana y final, bloque mayor mínimo, mínimo histórico
(minimo) y pendiente de "libre" en B/h por mínimos cuadrados. La memoria libre
depende del protocolo activo: la pendiente solo dice algo sobre fugas en un
bloque con el mismo protocolo todo el tiempo.
Fuga por cambio (memoria_cambios.csv/.txt): el firmware deja un reporte MEM
con la etiqueta del protocolo cada vez que lo activa (main.c, tras levantar
radios y cliente). Por serie y protocolo: activaciones, libre en la primera y
en la última, y pendiente de "libre" por activación (B por vuelta, mínimos
cuadrados). Comparar el mismo protocolo descuenta que cada uno use distinto
heap: en estabilidad (E10, un cambio cada 30 min durante 24 h) cada placa
activa cada protocolo 12 veces, y una pendiente negativa sostenida es fuga.
Las corridas sin régimen (los pasos de E5, de 3 min) salen igual, con
recibidos en 0 y solo las métricas del cambio.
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
PAUSA_MAX_S = 600   # pausa_nodo: el último paquete viejo debe ser de hasta 10 min antes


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


def leer_salud(path):
    """[(epoch, {campo: valor})] de salud.log; la CPU por contenedor va como cpu_<nombre>."""
    out = []
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"(\d+) (.*)", line)
        if not m:
            continue
        kv = {}
        for k, v in re.findall(r"(\w+)=([-\w.']+)", m[2]):
            if k == "temp":
                kv[k] = float(v.rstrip("'C"))
            elif k == "throttled":
                kv[k] = int(v, 16)
            else:
                try:
                    kv[k] = float(v)
                except ValueError:
                    pass
        for name, cpu in re.findall(r"nebulaedge_(\w+)=([\d.]+)%", m[2]):
            kv["cpu_" + name] = float(cpu)
        out.append((int(m[1]), kv))
    return out


def recursos(salud, t0, t1):
    """Recursos del servidor en [t0, t1) (ver docstring)."""
    mu = [kv for t, kv in salud if t0 <= t < t1]
    if not mu:
        return {}
    col = lambda k: [kv[k] for kv in mu if k in kv]
    mx = lambda k: max(col(k)) if col(k) else None
    kb_mb = lambda v: round(v / 1024, 1) if v is not None else None
    return dict(pi_cpu_med=med(col("cpu_total")), pi_cpu_max=mx("cpu_total"),
                nucleo_max=mx("cpu_max_nucleo"),
                srv_cpu_med=med(col("cpu_server")), srv_cpu_max=mx("cpu_server"),
                db_cpu_med=med(col("cpu_db")), mqtt_cpu_med=med(col("cpu_mqtt")),
                srv_rss_max_mb=kb_mb(mx("rss_server_kb")), db_rss_max_mb=kb_mb(mx("rss_db_kb")),
                mem_pi_max_mb=mx("mem_usada_mb"), temp_max=mx("temp"),
                freno=1 if any(v & 0xF for v in col("throttled")) else 0)


LIPO_WH = 1.4 * 3.7     # LiPo de referencia: 1400 mAh a 3,7 V


def leer_energia(path):
    """{corrida: (mah_inicio, mah_fin, voltios, hora_inicio, hora_fin)} de energia.csv anotado."""
    out = {}
    if not os.path.exists(path):
        return out
    for r in csv.DictReader(open(path, encoding="utf-8")):
        try:
            out[r["corrida"]] = (float(r["mah_inicio"].replace(",", ".")),
                                 float(r["mah_fin"].replace(",", ".")),
                                 float((r.get("voltios") or "5.0").replace(",", ".")),
                                 r["hora_inicio"], r["hora_fin"])
        except (ValueError, KeyError):
            continue                    # fila sin anotar
    return out


def energia(lect, paquetes):
    """ma_prom, potencia_w, mj_por_paquete y horas_lipo de una corrida (ver docstring)."""
    if not lect:
        return {}
    ini, fin, v, h0, h1 = lect
    seg = lambda h: sum(int(x) * m for x, m in zip(h.split(":"), (3600, 60, 1)))
    dur = (seg(h1) - seg(h0)) % 86400
    if dur <= 0 or fin < ini:
        return {}
    ma = (fin - ini) / (dur / 3600)
    w = ma / 1000 * v
    return dict(ma_prom=round(ma, 1), potencia_w=round(w, 3),
                mj_por_paquete=round(w * dur * 1000 / paquetes, 2) if paquetes else None,
                horas_lipo=round(LIPO_WH / w, 1) if w else None)


# ----------------------------------------------------------------- métricas
def p95(xs):
    xs = sorted(xs)
    return xs[int(0.95 * (len(xs) - 1))] if xs else None


def med(xs):
    return st.median(xs) if xs else None


ATRASO_S = 60   # un paquete que llega más de esto por sobre la latencia típica es "atrasado"


def flujo(rows, t0, t1, ver_min):
    """Métricas de un flujo de una placa en [t0, t1)."""
    reg = [r for r in rows if t0 <= r[0] < t1 and r[3] >= ver_min]
    # Paquetes atrasados: llegan mucho después de enviados (el broker MQTT
    # entregó uno de 4 h antes al reconectar, 02-12). Su seq viejo se leería
    # como un reinicio; se cuentan aparte y se sacan de las demás métricas.
    lat_cruda = [r[0] - r[1] for r in reg if r[1]]
    atrasados = 0
    if lat_cruda:
        tipica = med(lat_cruda)
        n0 = len(reg)
        reg = [r for r in reg if not (r[1] and r[0] - r[1] > tipica + ATRASO_S)]
        atrasados = n0 - len(reg)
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
                atrasados=atrasados,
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


def cambio_en_nodo(run, data):
    """pausa_nodo, perdidos_cambio y reinicios_cambio por placa (ver docstring)."""
    out = {}
    for dev, (ver, t_cfg) in run["versions"].items():
        rows = data.get(dev, [])
        i_new = next((i for i, r in enumerate(rows) if r[0] >= run["start"] and r[3] >= ver), None)
        if i_new is None:
            continue
        # El de mayor seq y no el último en llegar: un paquete retrasado (MQTT
        # entregó uno de 4 h antes al reconectar, 02-12) no es el último que
        # la placa mandó con la versión vieja.
        viejos = [r for r in rows[:i_new] if r[3] < ver and r[0] >= run["start"] - PAUSA_MAX_S]
        if not viejos:
            continue
        old, new = max(viejos, key=lambda r: r[2]), rows[i_new]
        t_old, t_new = old[0], new[0]       # time_server: no salta (ver docstring)
        out[dev] = dict(pausa=t_new - t_old,
                        perdidos=(new[2] - old[2] - 1) if new[2] > old[2] else 0,
                        reinicio=1 if new[2] <= old[2] else 0)
    return out


def recuperacion(run, data, devs):
    """recup y hueco por placa para una corrida con EVENTO/EVENTO_FIN (ver docstring)."""
    ev = next((t for t, k, _ in run["eventos"] if k == "EVENTO"), None)
    fin = next((t for t, k, _ in run["eventos"] if k == "EVENTO_FIN"), None)
    if ev is None or fin is None:
        return {}
    out = {}
    for dev in devs:
        ts = [r[0] for r in data.get(dev, []) if ev - 30 <= r[0] < run["end"]]
        first = next((t for t in ts if t >= fin), None)
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        if ts and not first:
            gaps.append(run["end"] - ts[-1])
        out[dev] = dict(recup=(first - fin) if first else None,
                        hueco=max(gaps) if gaps else None)
    return out


DERIVA_BORDE = 3    # paquetes por borde de ciclo para la deriva (ver docstring)


def ciclos_sueno(rows, t0, t1, ver_min, sleep_s):
    """ciclos, ciclo, despierto y deriva de una placa con deep sleep (ver docstring)."""
    reg = [r for r in rows if t0 <= r[0] < t1 and r[3] >= ver_min]
    ts = [r[0] for r in reg]
    if len(ts) < 2 or sleep_s <= 0:
        return None
    umbral = max(sleep_s / 2, 3)
    filas_c, cur = [], [reg[0]]
    for ra, rb in zip(reg, reg[1:]):
        if rb[0] - ra[0] > umbral:
            filas_c.append(cur)
            cur = []
        cur.append(rb)
    filas_c.append(cur)
    ciclos = [[r[0] for r in c] for c in filas_c]
    lat = lambda rs: min(((r[0] - r[1]) * 1000 for r in rs if r[1]), default=None)
    saltos = []
    for ca, cb in zip(filas_c, filas_c[1:]):
        la, lb = lat(ca[-DERIVA_BORDE:]), lat(cb[:DERIVA_BORDE])
        if la is not None and lb is not None:
            saltos.append(lb - la)
    deriva = med(saltos)
    # El primero y el último pueden estar cortados por los bordes del régimen.
    completos = ciclos[1:-1]
    if not completos:
        return dict(ciclos=0, ciclo=None, despierto=None, deriva=deriva) if saltos else None
    inicios = [c[0] for c in completos]
    return dict(ciclos=len(completos),
                ciclo=med([b - a for a, b in zip(inicios, inicios[1:])]),
                despierto=med([c[-1] - c[0] for c in completos]), deriva=deriva)


def memoria(d):
    """memoria.csv/.txt con los reportes MEM de cada serie_*.log del bloque."""
    pat = re.compile(r"^(\d\d):(\d\d):(\d\d) .*MEM \[([^\]]+)\] libre=(\d+) B\s+mayor=(\d+) B\s+minimo=(\d+) B")
    filas = []
    for nombre in sorted(os.listdir(d)):
        if not (nombre.startswith("serie_") and nombre.endswith(".log")):
            continue
        muestras, dia, prev = [], 0, None
        for line in open(os.path.join(d, nombre), encoding="utf-8", errors="replace"):
            m = pat.match(line)
            if not m:
                continue
            t = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
            if prev is not None and t < prev - 3600:
                dia += 86400                    # el log solo trae la hora: pasó la medianoche
            prev = t
            muestras.append((t + dia, m[4], int(m[5]), int(m[6]), int(m[7])))
        if not muestras:
            continue
        reg = [x for x in muestras if x[1] == "regimen"] or muestras
        libre = [x[2] for x in reg]
        pend = None
        if len(reg) >= 3:
            tm = st.mean(x[0] for x in reg)
            lm = st.mean(libre)
            den = sum((x[0] - tm) ** 2 for x in reg)
            if den:
                pend = sum((x[0] - tm) * (x[2] - lm) for x in reg) / den * 3600
        filas.append(dict(serie=nombre[6:-4], muestras=len(muestras), muestras_regimen=len(reg),
                          horas=round((reg[-1][0] - reg[0][0]) / 3600, 2),
                          libre_min_B=min(libre), libre_mediana_B=med(libre), libre_final_B=libre[-1],
                          mayor_min_B=min(x[3] for x in reg), minimo_historico_B=min(x[4] for x in muestras),
                          pendiente_B_h=round(pend, 1) if pend is not None else None))
    if filas:
        escribir(d, filas, "memoria")
        memoria_cambios(d, pat)
    return filas


def memoria_cambios(d, pat):
    """memoria_cambios.csv/.txt: heap libre por activación de cada protocolo (ver docstring)."""
    fijas = {"regimen", "arranque", "BLE arriba"}
    filas = []
    for nombre in sorted(os.listdir(d)):
        if not (nombre.startswith("serie_") and nombre.endswith(".log")):
            continue
        por_tag = collections.defaultdict(list)
        for line in open(os.path.join(d, nombre), encoding="utf-8", errors="replace"):
            m = pat.match(line)
            if m and m[4] not in fijas:
                por_tag[m[4]].append(int(m[5]))
        for tag, libre in sorted(por_tag.items()):
            pend = None
            if len(libre) >= 3:
                xm, ym = (len(libre) - 1) / 2, st.mean(libre)
                pend = sum((x - xm) * (y - ym) for x, y in enumerate(libre)) / \
                    sum((x - xm) ** 2 for x in range(len(libre)))
            filas.append(dict(serie=nombre[6:-4], protocolo=tag, activaciones=len(libre),
                              libre_primera_B=libre[0], libre_ultima_B=libre[-1],
                              libre_min_B=min(libre),
                              pendiente_B_por_activacion=round(pend, 1) if pend is not None else None))
    if filas:
        escribir(d, filas, "memoria_cambios")
    return filas


# ------------------------------------------------------------------- bloque
COLS = ["corrida", "proto", "sleep", "window", "interval", "n_config", "n_placas", "flujo",
        "recibidos", "perdidos", "perdida_pct", "duplicados", "atrasados", "reinicios",
        "lat_med_ms", "lat_p95_ms", "jit_media_ms", "jit_p95_ms", "tasa_pkt_s",
        "transicion_s", "rssi_dbm", "tx_retries", "t_push_s", "t_ack_s", "t_reapertura_s", "t_total_s",
        "pausa_nodo_s", "perdidos_cambio", "reinicios_cambio", "recup_med_s", "recup_max_s",
        "sin_recuperar", "hueco_max_s", "ciclos", "ciclo_s", "despierto_s", "arranque_s", "deriva_ms"]
RECURSOS = ["pi_cpu_med", "pi_cpu_max", "nucleo_max", "srv_cpu_med", "srv_cpu_max", "db_cpu_med",
            "mqtt_cpu_med", "srv_rss_max_mb", "db_rss_max_mb", "mem_pi_max_mb", "temp_max", "freno"]
ENERGIA = ["ma_prom", "potencia_w", "mj_por_paquete", "horas_lipo"]
COLS += RECURSOS + ENERGIA


def analizar_bloque(d):
    runs = leer_runner(os.path.join(d, "runner.log"))
    ex = os.path.join(d, "export")
    d1, d2 = leer_datos(os.path.join(ex, "data_1.csv.gz")), leer_datos(os.path.join(ex, "data_2.csv.gz"))
    ap = leer_ap(os.path.join(d, "ap.log"))
    slog = leer_server_log(os.path.join(ex, "server.log.gz"))
    salud = leer_salud(os.path.join(d, "salud.log"))
    lecturas = leer_energia(os.path.join(d, "energia.csv"))
    filas, cambios = [], []
    for run in runs:
        t0 = run["regimen"] or run["start"] + MARGEN_S
        t1 = run["end"]
        p = run["params"]
        cambio = descomponer_cambio(run, d1, slog) if run["versions"] else {}
        en = {}
        if run["name"] in lecturas:
            paq = 0
            for data in (d1, d2):
                for dev, rows in data.items():
                    if dev in run["versions"]:
                        m = flujo(rows, t0, t1, run["versions"][dev][0])
                        paq += m["recibidos"] + m["perdidos"]
            en = energia(lecturas[run["name"]], paq)
        for nombre, data in (("D1", d1), ("D2", d2)):
            por_placa = {}
            for dev, rows in data.items():
                ver = run["versions"].get(dev, (0, 0))[0]
                m = flujo(rows, t0, t1, ver)
                if m["recibidos"]:
                    por_placa[dev] = m
            nodo = cambio_en_nodo(run, data) if run["versions"] else {}
            if not por_placa and not nodo and not en:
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
            recu = recuperacion(run, data, set(run["versions"]) or set(por_placa))
            recs = [r["recup"] for r in recu.values() if r["recup"] is not None]
            huecos = [r["hueco"] for r in recu.values() if r["hueco"] is not None]
            sl = float(p.get("sleep") or 0)
            cic = {}
            if sl > 0:
                for dev in por_placa:
                    c = ciclos_sueno(data[dev], t0, t1, run["versions"].get(dev, (0, 0))[0], sl)
                    if c:
                        cic[dev] = c
            if nombre == "D1":
                for dev, n in nodo.items():
                    cambios.append(dict(corrida=run["name"], placa=dev, sleep=sl, pausa_s=n["pausa"],
                                        perdidos=n["perdidos"], reinicio=n["reinicio"],
                                        t_total_s=cambio.get(dev, {}).get("t_total")))
            cc = lambda k: [c[k] for c in cic.values() if c[k] is not None]
            rc = recursos(salud, t0, t1)
            filas.append(dict(
                corrida=run["name"], proto=p.get("proto"), sleep=p.get("sleep"), window=p.get("window"),
                interval=p.get("interval"), n_config=p.get("n"), n_placas=len(por_placa or nodo), flujo=nombre,
                recibidos=rec, perdidos=per, perdida_pct=round(100 * per / (rec + per), 3) if rec + per else 0,
                duplicados=sum(vals("duplicados")), atrasados=sum(vals("atrasados")),
                reinicios=sum(vals("reinicios")),
                lat_med_ms=med(vals("lat_med")), lat_p95_ms=med(vals("lat_p95")),
                jit_media_ms=med(vals("jit_media")), jit_p95_ms=med(vals("jit_p95")),
                tasa_pkt_s=round(sum(vals("tasa")), 3), transicion_s=med(trans),
                rssi_dbm=round(st.mean(rssi), 1) if rssi else None, tx_retries=sum(retr) if retr else None,
                t_push_s=med(cv("t_push")), t_ack_s=med(cv("t_ack")),
                t_reapertura_s=med(cv("t_reapertura")), t_total_s=med(cv("t_total")),
                pausa_nodo_s=med([n["pausa"] for n in nodo.values()]),
                perdidos_cambio=sum(n["perdidos"] for n in nodo.values()) if nodo else None,
                reinicios_cambio=sum(n["reinicio"] for n in nodo.values()) if nodo else None,
                recup_med_s=med(recs), recup_max_s=max(recs) if recs else None,
                sin_recuperar=sum(1 for r in recu.values() if r["recup"] is None) if recu else None,
                hueco_max_s=max(huecos) if huecos else None,
                ciclos=sum(cc("ciclos")) if cic else None, ciclo_s=med(cc("ciclo")),
                despierto_s=med(cc("despierto")),
                arranque_s=(med(cc("ciclo")) - sl - med(cc("despierto")))
                if cc("ciclo") and cc("despierto") else None,
                deriva_ms=med(cc("deriva")),
                **{k: rc.get(k) for k in RECURSOS},
                **{k: en.get(k) for k in ENERGIA}))
    escribir(d, filas)
    if cambios:
        escribir(d, cambios, "cambios")
        criterio_cambio(d, cambios)
    memoria(d)
    return filas


PAUSA_CRITERIO_S = 15


def criterio_cambio(d, cambios):
    """criterio_cambio.csv/.txt: los cambios por bloque y sueño, contra el criterio (ver docstring)."""
    grupos = collections.defaultdict(list)
    for c in cambios:
        bloque = c["corrida"].split("_")[0]
        grupos[(bloque, "con" if float(c["sleep"] or 0) > 0 else "sin")].append(c)
    filas = []
    for (bloque, sueno), cs in sorted(grupos.items()):
        pausas = [float(c["pausa_s"]) for c in cs if c["pausa_s"] not in (None, "")]
        rein = sum(int(c["reinicio"] or 0) for c in cs)
        p = p95(pausas)
        filas.append(dict(bloque=bloque, sueno=sueno, cambios=len(cs), reinicios=rein,
                          pausa_med_s=med(pausas), pausa_p95_s=p,
                          pct_bajo_15s=round(100 * sum(x < PAUSA_CRITERIO_S for x in pausas) / len(pausas), 1)
                          if pausas else None,
                          perdidos_total=sum(int(c["perdidos"] or 0) for c in cs),
                          cumple=("si" if rein == 0 and p is not None and p < PAUSA_CRITERIO_S else "no")
                          if sueno == "sin" else ""))
    escribir(d, filas, "criterio_cambio")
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
       "tasa_pkt_s", "transicion_s", "rssi_dbm", "t_push_s", "t_ack_s", "t_reapertura_s", "t_total_s",
       "pausa_nodo_s", "perdidos_cambio", "recup_med_s", "recup_max_s", "hueco_max_s",
       "ciclo_s", "despierto_s", "arranque_s", "deriva_ms",
       "pi_cpu_med", "pi_cpu_max", "nucleo_max", "srv_cpu_med", "srv_cpu_max", "db_cpu_med",
       "srv_rss_max_mb", "temp_max", "ma_prom", "potencia_w", "mj_por_paquete", "horas_lipo"]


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
    cambios = []
    for d in dirs:
        path = os.path.join(d, "cambios.csv")
        if os.path.exists(path):
            cambios += list(csv.DictReader(open(path, encoding="utf-8")))
    if cambios:
        criterio_cambio(salida, cambios)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if sys.argv[1] == "--reps":
        entre_repeticiones(sys.argv[2:])
    else:
        analizar_bloque(sys.argv[1])
