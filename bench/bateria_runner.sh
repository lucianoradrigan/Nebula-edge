#!/bin/bash
# Batería oficial v2 (bitácora §9.2). Corre en la Pi, desde ~/Nebula-edge/bench.
#
# Uso: bateria_runner.sh DIRECTORIO BLOQUE [REP]
#   BLOQUE: humo | apmax | E1 | E2 | E2ble | E3 | E5 | E5b | E6 | E7 | E10 | energia
#   energia necesita ENERGIA_PLACA=MAC (la placa alimentada por el medidor USB)
#   REP:    número de repetición (solo para el nombre de las corridas; default 1)
# Ejemplo: setsid nohup ./bateria_runner.sh ~/bench-logs/bateria/E1/rep1 E1 1 > /dev/null 2>&1 &
#
# Deja en DIRECTORIO:
#   runner.log    una línea por evento: "epoch INICIO nombre proto=.. sleep=.. window=.. interval=.. n=.. regimen_min=..",
#                 las líneas de cfg_set (una por placa) y "epoch FIN nombre"
#   ap.log        estado del AP cada 2 s (ap_sampler.sh): RSSI, retransmisiones, estaciones
#   salud.log     una línea por minuto: temperatura, throttling, carga, CPU de la Pi (total y
#                 núcleo más cargado), memoria usada y RSS de server/db/mqtt, estaciones,
#                 errores y CPU por contenedor (docker stats: 100 % = un núcleo)
#   serie_*.log   log serie de las placas por USB a la Pi
#   pg_*.csv      pg_stat_statements al final de cada corrida
#   export/       data_1, data_2, log y log del servidor del bloque entero (export.sh)
#   done          al terminar
#
# Protocolos: 0 MQTT, 1 UDP, 2 TCP, 3 BLE. "ds" = con deep sleep (B30, ventana 10),
# "cont" = sin deep sleep. Tasa base: 1 paquete/s por flujo.
D=$1; BLOQUE=$2; REP=${3:-1}
[ -n "$D" ] && [ -n "$BLOQUE" ] || { sed -n 2,22p "$0"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
source "$HERE/placas.conf"
PY=~/bench/venv/bin/python
RB=~/Nebula-edge/raspberry
M=3     # minutos de margen tras un cambio de protocolo, antes del régimen
export PYTHONIOENCODING=utf-8
mkdir -p "$D"
T0=$(date +%s)

# ------------------------------------------------------------------ básicas
log() { echo "$(date +%s) $*" >> "$D/runner.log"; }
cfg() {        # PROTO SLEEP WINDOW INTERVAL MAC...
  $PY "$HERE/cfg_set.py" "$@" >> "$D/runner.log" 2>&1
}
psql_q() { (cd $RB && docker compose exec -T db psql -U nebulaedge -d nebulaedge -At -c "$1"); }
pg_reset() { psql_q "SELECT pg_stat_statements_reset()" > /dev/null; }
pg_guardar() { # NOMBRE
  psql_q "COPY (SELECT calls, round(mean_exec_time::numeric,3), round(max_exec_time::numeric,3),
          round(stddev_exec_time::numeric,3), left(regexp_replace(query,'\s+',' ','g'),100)
          FROM pg_stat_statements ORDER BY calls DESC LIMIT 10) TO STDOUT WITH CSV" > "$D/pg_$1.csv"
}
primeras() {   # N LISTA... -> las primeras N
  local n=$1; shift; echo "$@" | tr ' ' '\n' | grep -v '^$' | head -n "$n" | tr '\n' ' '
}
resto() {      # N LISTA... -> todas menos las primeras N
  local n=$1; shift; echo "$@" | tr ' ' '\n' | grep -v '^$' | tail -n +"$((n + 1))" | tr '\n' ' '
}
cuantas() { echo "$@" | wc -w | tr -d ' '; }
# Orden en que se mantienen activas al bajar N: primero las IM-V2, después las
# genéricas. Así N <= 6 son siempre IM-V2 con sensores.
ORDEN="$IMV2 $GENERICAS"
NTOT=$(cuantas $ORDEN)
# Núcleo: las pruebas que miden el sistema y no la saturación (Transporte,
# Cambio, Fallas, Estabilidad) corren con NUCLEO y estacionan el resto; si no,
# con 16 placas por WiFi la mitad se quedaría sin cupo en el AP (tope de 8).
NUCLEO=${NUCLEO:-$IMV2}
NNUC=$(cuantas $NUCLEO)
fuera_del_nucleo() { local m; for m in $ORDEN; do [[ " $NUCLEO " == *" $m "* ]] || printf '%s ' "$m"; done; }
FUERA=$(fuera_del_nucleo)

# Una corrida: config a las placas activas, margen y régimen.
run() {        # NOMBRE PROTO SLEEP WINDOW INTERVAL MINUTOS MAC...
  local name=$1 proto=$2 sl=$3 win=$4 iv=$5 min=$6; shift 6
  log "INICIO $name proto=$proto sleep=$sl window=$win interval=$iv n=$(cuantas "$@") regimen_min=$min"
  cfg "$proto" "$sl" "$win" "$iv" "$@"
  sleep $(( M * 60 ))
  pg_reset; log "REGIMEN $name"
  sleep $(( min * 60 ))
  pg_guardar "$name"
  log "FIN $name"
}
# Deja placas durmiendo SEGUNDOS, para que no participen: es como apagarlas
# sin desenchufarlas. Al despertar toman la config que haya en la base.
#
# Ventana de 10 paquetes, no de 2: al despertar la placa tarda ~4 s en tener
# IP y con 2 paquetes quedaba alcanzable ~1 s. El servidor reenvía la config
# cada 2 s, así que tomarla era suerte: el 03-12 una placa la perdió y durmió
# otro período entero. Con 10 queda alcanzable ~9 s (4 reenvíos).
ESTACIONA_VENTANA=10
estacionar() { # SEGUNDOS MAC...
  local s=$1; shift
  [ $# -gt 0 ] || return
  log "ESTACIONA $s s: $*"
  cfg 1 "$s" "$ESTACIONA_VENTANA" 1 "$@"
}

# ----------------------------------------------------------- instrumentación
loggers_on() { # SEGUNDOS
  for p in $NEAR_PORTS; do
    n=$(echo "$p" | grep -oE "[0-9A-F]{2}:[0-9A-F]{2}-if00" | cut -c1-5 | tr -d :)
    setsid python3 "$HERE/serial_log_quiet.py" "$p" "$D/serie_$n.log" "$1" > /dev/null 2>&1 < /dev/null &
  done
}
loggers_off() { pkill -f "^python3 $HERE/serial_log_quiet.py"; sleep 1; }
sampler_on() { setsid "$HERE/ap_sampler.sh" "$D/ap.log" 200000 "$D/done" > /dev/null 2>&1 < /dev/null & }
# Uso de CPU de la Pi entre dos llamadas, desde /proc/stat: deja en CPU_TXT
# "cpu_total=% cpu_max_nucleo=%" (100 % = toda la Pi y un núcleo entero,
# respectivamente). La primera llamada solo toma la muestra de referencia.
CPU_PREV=""
cpu_uso() {
  local now
  now=$(LC_ALL=C awk '/^cpu/{b=$2+$3+$4+$7+$8+$9; print $1, b, b+$5+$6}' /proc/stat)
  CPU_TXT=""
  if [ -n "$CPU_PREV" ]; then
    CPU_TXT=$(LC_ALL=C awk -v prev="$CPU_PREV" 'BEGIN{n=split(prev,L,"\n"); for(i=1;i<=n;i++){split(L[i],f," "); pb[f[1]]=f[2]; pt[f[1]]=f[3]}}
      {db=$2-pb[$1]; dt=$3-pt[$1]; u=(dt>0)?100*db/dt:0; if($1=="cpu") tot=u; else if(u>mx) mx=u}
      END{printf "cpu_total=%.1f cpu_max_nucleo=%.1f", tot, mx}' <<< "$now")
  fi
  CPU_PREV=$now
}
# Memoria: la usada en la Pi (MemTotal - MemAvailable) y la RSS de los
# procesos de cada contenedor. docker stats no sirve para esto: en la Pi da
# "0B / 0B" porque el kernel no tiene activado el cgroup de memoria.
mem_uso() {
  local c kb
  printf "mem_usada_mb=%s" "$(LC_ALL=C awk '/^MemTotal/{t=$2} /^MemAvailable/{a=$2} END{printf "%d", (t-a)/1024}' /proc/meminfo)"
  for c in server db mqtt; do
    kb=$(docker top "nebulaedge_$c" -o pid,rss 2>/dev/null | awk 'NR>1{s+=$2} END{print s+0}')
    printf " rss_%s_kb=%s" "$c" "$kb"
  done
}
salud() {      # una línea por minuto hasta que exista done
  cpu_uso
  while [ ! -f "$D/done" ]; do
    s=$(docker stats --no-stream --format "{{.Name}}={{.CPUPerc}},{{.MemUsage}}" 2>/dev/null | tr '\n' ' ')
    t=$(vcgencmd measure_temp | cut -d= -f2); th=$(vcgencmd get_throttled | cut -d= -f2)
    st=$(/usr/sbin/iw dev wlan0 station dump 2>/dev/null | grep -c ^Station)
    er=$(docker logs --since 60s nebulaedge_server 2>&1 | grep -ciE "error|falló|excepci|traceback")
    fm=$(psql_q "SELECT count(*) FROM nebulaedge_schema.data_1 WHERE time_server > now() AT TIME ZONE 'UTC' - interval '1 min'")
    cpu_uso; mu=$(mem_uso)
    echo "$(date +%s) temp=$t throttled=$th load=$(cut -d' ' -f1 /proc/loadavg) $CPU_TXT $mu estaciones=$st errores_log=$er data_1_min=$fm $s" >> "$D/salud.log"
    sleep 60
  done
}
cuantas_mandan() {
  n=$(psql_q "SELECT count(DISTINCT id_device) FROM nebulaedge_schema.data_1 WHERE time_server > now() AT TIME ZONE 'UTC' - interval '2 min'")
  log "MANDAN $n de $NTOT"
}

# ------------------------------------------------------------------ eventos
reiniciar() { (cd $RB && docker compose restart "$1" > /dev/null 2>&1); }
reset_cercanas() {
  loggers_off
  source ~/esp/esp-idf/export.sh > /dev/null 2>&1
  for p in $NEAR_PORTS; do python -m esptool --chip esp32s3 -p "$p" --after hard_reset read_mac > /dev/null 2>&1; done
  loggers_on 30000
}
ap_caido() {   # SEGUNDOS: baja el AP y lo vuelve a subir
  sudo -n nmcli con down nebulaedge_ap_int > /dev/null 2>&1
  sleep "$1"
  sudo -n nmcli con up nebulaedge_ap_int > /dev/null 2>&1
}
evento() {     # NOMBRE PROTO MINUTO_DEL_EVENTO MINUTOS_TOTALES COMANDO
  local name=$1 proto=$2 at=$3 tot=$4 cmd=$5
  log "INICIO $name proto=$proto sleep=0 window=20 interval=1 n=$NNUC regimen_min=$tot"
  cfg "$proto" 0 20 1 $NUCLEO
  sleep $(( (M + at) * 60 ))
  log "EVENTO $name"; eval "$cmd"; log "EVENTO_FIN $name"
  sleep $(( (tot - at) * 60 ))
  log "FIN $name"
}

# ------------------------------------------------------------------- bloques
bloque_humo() {    # 10 min por pieza, con las 2 placas cercanas
  local dos; dos=$(primeras 2 $ORDEN)
  estacionar $(( 70 * 60 )) $(resto 2 $ORDEN)
  run humo_udp_cont 1 0 20 1 10 $dos
  run humo_tcp_ds 2 30 10 1 10 $dos
  run humo_mqtt_cont 0 0 20 1 10 $dos
  run humo_ble_ds 3 30 10 1 10 $dos
  run humo_udp_rafaga 1 0 20 0 5 $dos
}
bloque_apmax() {   # tope de estaciones del AP: todas en UDP, 20 min, se mira ap.log
  log "INICIO apmax proto=1 sleep=0 window=20 interval=1 n=$NTOT regimen_min=20"
  cfg 1 0 20 1 $ORDEN
  for i in $(seq 1 20); do sleep 60; cuantas_mandan; done
  log "FIN apmax"
}
bloque_E1() {      # núcleo · 4 protocolos × ds/cont · 30 min
  estacionar $(( 8 * (M + 30) * 60 + 600 )) $FUERA
  for p in "1 udp" "2 tcp" "0 mqtt" "3 ble"; do
    set -- $p
    run "E1_${2}_ds_r$REP"   "$1" 30 10 1 30 $NUCLEO
    run "E1_${2}_cont_r$REP" "$1" 0 20 1 30 $NUCLEO
  done
}
barrido_n() {      # PREFIJO PROTO SLEEP WINDOW: N de NTOT hacia abajo, 15 min por escalón
  local pre=$1 proto=$2 sl=$3 win=$4 pasos="" n
  for n in 16 14 12 10 8 6 4 2 1; do [ "$n" -le "$NTOT" ] && pasos="$pasos $n"; done
  [ "$(echo $pasos | cut -d' ' -f1)" = "$NTOT" ] || pasos="$NTOT $pasos"
  local total=$(cuantas $pasos) k=0 prev=$NTOT
  run "${pre}_n${NTOT}_r$REP" "$proto" "$sl" "$win" 1 15 $ORDEN
  for n in $pasos; do
    k=$((k + 1)); [ "$n" = "$NTOT" ] && continue
    # Las que salen duermen hasta que termine el barrido (más 2 min).
    local quedan=$(( (total - k + 1) * 16 * 60 + 120 ))
    estacionar "$quedan" $(echo $(resto "$n" $ORDEN) | tr ' ' '\n' | head -n $((prev - n)) | tr '\n' ' ')
    log "INICIO ${pre}_n${n}_r$REP proto=$proto sleep=$sl window=$win interval=1 n=$n regimen_min=15"
    sleep 60; pg_reset; log "REGIMEN ${pre}_n${n}_r$REP"
    sleep $(( 15 * 60 )); pg_guardar "${pre}_n${n}_r$REP"; log "FIN ${pre}_n${n}_r$REP"
    prev=$n
  done
}
bloque_E2() {      # escalabilidad WiFi: UDP, TCP y MQTT sin deep sleep
  barrido_n E2_udp 1 0 20
  sleep 180; barrido_n E2_tcp 2 0 20
  sleep 180; barrido_n E2_mqtt 0 0 20
}
bloque_E2ble() {   # escalabilidad BLE: sin y con deep sleep
  barrido_n E2_ble_cont 3 0 20
  sleep 180; barrido_n E2_ble_ds 3 30 10
}
bloque_E3() {      # techo de tasa: sin espera, N = 1, 6 y todas
  for p in "1 udp" "2 tcp" "0 mqtt" "3 ble"; do
    set -- $p
    for n in 1 6 $NTOT; do
      [ "$n" -le "$NTOT" ] || continue
      estacionar $(( (M + 10) * 60 + 120 )) $(resto "$n" $ORDEN)
      run "E3_${2}_n${n}_r$REP" "$1" 0 20 0 10 $(primeras "$n" $ORDEN)
    done
  done
}
bloque_E5() {      # reconfiguración: recorre los 12 pares ordenados de UDP/TCP/MQTT/BLE
  # Circuito que pasa una vez por cada par ordenado (de Bruijn sobre K4):
  # UDP TCP MQTT BLE UDP MQTT TCP BLE TCP UDP BLE MQTT UDP
  local seq="1 2 0 3 1 0 2 3 2 1 3 0 1" i=0 p
  estacionar $(( 13 * 180 + 600 )) $FUERA
  for p in $seq; do
    i=$((i + 1))
    log "INICIO E5_paso${i}_r$REP proto=$p sleep=0 window=20 interval=1 n=$NNUC regimen_min=0"
    cfg "$p" 0 20 1 $NUCLEO
    sleep 180
    log "FIN E5_paso${i}_r$REP"
  done
}
bloque_E5b() {     # empuje proactivo (15 s sin paquetes): intervalo de 20 s, 6 cambios
  estacionar $(( (M + 3) * 60 + 369 + 120 + 600 )) $FUERA
  run "E5b_base_r$REP" 1 0 20 20 3 $NUCLEO
  for i in 1 2 3 4 5 6; do
    sleep $(( 37 + i * 7 ))      # desfasado respecto del intervalo de 20 s
    log "CAMBIO E5b_$i"
    cfg 1 0 $(( 20 + i )) 20 $NUCLEO
  done
  sleep 120
  log "FIN E5b_r$REP"
}
bloque_E6() {      # deep sleep: sleep {10,30,120} × ventana {2,10} × UDP/MQTT, ≥ 8 ciclos
  local s w p min
  estacionar $(( 3 * 3600 )) $FUERA
  for p in "1 udp" "0 mqtt"; do
    set -- $p; local proto=$1 nom=$2
    for s in 10 30 120; do
      for w in 2 10; do
        min=$(( (8 * (s + w + 10) + 59) / 60 ))
        run "E6_${nom}_s${s}_w${w}_r$REP" "$proto" "$s" "$w" 1 "$min" $NUCLEO
      done
    done
  done
}
bloque_E7() {      # fallas, sin deep sleep, núcleo (9 eventos, ~2 h 10 min)
  estacionar $(( 9 * M * 60 + 97 * 60 + 900 )) $FUERA
  evento "E7_server_udp_r$REP"  1 5 10 "reiniciar server"
  evento "E7_server_tcp_r$REP"  2 5 10 "reiniciar server"
  evento "E7_server_mqtt_r$REP" 0 5 10 "reiniciar server"
  evento "E7_server_ble_r$REP"  3 5 10 "reiniciar server"
  evento "E7_broker_mqtt_r$REP" 0 5 10 "reiniciar mqtt"
  evento "E7_db_udp_r$REP"      1 5 10 "reiniciar db"
  evento "E7_reset_udp_r$REP"   1 5 10 "reset_cercanas"
  evento "E7_ap30_udp_r$REP"    1 5 12 "ap_caido 30"
  evento "E7_ap120_udp_r$REP"   1 5 15 "ap_caido 120"
}
# Energía: una placa alimentada SOLO a través del medidor USB (KCX-017, mAh
# acumulados en pantalla). Los mAh se leen a mano (foto o video del medidor) al
# comienzo y al final de cada régimen; el bloque deja en energia.csv la hora de
# cada lectura y las columnas para anotarlas. analisis.py calcula con eso la
# corriente promedio, la potencia, la energía por paquete y la duración con
# una LiPo de referencia. El sueño solo va al final: con 1500 s de sueño, la
# placa no tomaría la config de la corrida siguiente a tiempo.
energia_marca() { # NOMBRE: agrega a energia.csv las horas de REGIMEN y FIN de la corrida
  local tr tf
  tr=$(awk -v n="$1" '$2 == "REGIMEN" && $3 == n {print $1}' "$D/runner.log" | tail -1)
  tf=$(awk -v n="$1" '$2 == "FIN" && $3 == n {print $1}' "$D/runner.log" | tail -1)
  echo "$1,$(date -d @"$tr" +%T),$(date -d @"$tf" +%T),,,5.0" >> "$D/energia.csv"
}
bloque_energia() {
  local P=${ENERGIA_PLACA:?falta ENERGIA_PLACA=MAC de la placa del medidor} p
  echo "corrida,hora_inicio,hora_fin,mah_inicio,mah_fin,voltios" > "$D/energia.csv"
  for p in "1 udp" "2 tcp" "0 mqtt" "3 ble"; do
    set -- $p
    run "EN_${2}_cont_r$REP" "$1" 0 20 1 15 "$P"; energia_marca "EN_${2}_cont_r$REP"
    run "EN_${2}_ds_r$REP"   "$1" 30 10 1 20 "$P"; energia_marca "EN_${2}_ds_r$REP"
  done
  run "EN_sueno_r$REP" 1 1500 10 1 20 "$P"; energia_marca "EN_sueno_r$REP"
}
# Estabilidad: 24 h con un cambio de protocolo cada 30 min (48 pasos). Lo
# nuevo del trabajo es el cambio, que desarma y rearma las pilas de red: una
# fuga por cambio solo aparece repitiéndolo muchas veces. Núcleo y no
# todas: rotando con desfase por placa hay a lo más 2 por protocolo (≤ 5 por
# WiFi con 6 placas), bajo el tope de 8 del AP. La placa j usa el protocolo
# ROT[(i + j) % 4] en el paso i, así que cada una recorre UDP→TCP→MQTT→BLE→UDP
# 12 veces. Cada paso es una corrida (margen y régimen), con métricas de
# cambio y de flujo; la fuga sale de memoria_cambios.csv (análisis).
ESTAB_PASOS=48; ESTAB_MIN=30
bloque_E10() {
  local ROT=(1 2 0 3) i j m p macs
  local placas=($NUCLEO)
  estacionar $(( ESTAB_PASOS * ESTAB_MIN * 60 + 1800 )) $FUERA
  for i in $(seq 1 $ESTAB_PASOS); do
    log "INICIO E10_paso${i}_r$REP proto=rot sleep=0 window=20 interval=1 n=${#placas[@]} regimen_min=$((ESTAB_MIN - M))"
    for p in 0 1 2 3; do
      macs=""
      for j in "${!placas[@]}"; do
        [ "${ROT[$(( (i + j) % 4 ))]}" = "${ROT[$p]}" ] && macs="$macs ${placas[$j]}"
      done
      [ -n "$macs" ] && cfg "${ROT[$p]}" 0 20 1 $macs
    done
    sleep $(( M * 60 ))
    log "REGIMEN E10_paso${i}_r$REP"
    sleep $(( (ESTAB_MIN - M) * 60 ))
    cuantas_mandan
    log "FIN E10_paso${i}_r$REP"
  done
}

# El reloj de la Pi tiene que estar sincronizado por NTP antes de medir: la
# latencia sale de time_server, y la Pi no tiene RTC con respaldo. El 26-11
# arrancó con el reloj ~26 h atrasado y NTP lo corrigió ~10 min después: un
# bloque que partiera en ese tramo quedaría con todas sus latencias corridas.
# Se espera hasta 2 min y, si no sincroniza, no se mide.
reloj_sincronizado() {
  local i
  for i in $(seq 1 24); do
    [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && return 0
    sleep 5
  done
  return 1
}

# --------------------------------------------------------------------- main
type "bloque_$BLOQUE" > /dev/null 2>&1 || { echo "bloque desconocido: $BLOQUE"; exit 1; }
if ! reloj_sincronizado; then
  log "ABORTADO: el reloj de la Pi no está sincronizado por NTP (timedatectl NTPSynchronized != yes tras 2 min)"
  touch "$D/done"
  exit 1
fi
log "BLOQUE $BLOQUE rep=$REP placas=$NTOT ($ORDEN) nucleo=$NNUC reloj=NTP"
salud &
sampler_on
loggers_on 200000
"bloque_$BLOQUE"
# Al terminar: todas en UDP sin deep sleep, el estado de reposo del banco.
cfg 1 0 20 1 $ORDEN
loggers_off
log "TERMINADO"
"$HERE/export.sh" "$T0" "$(date +%s)" "$D/export" >> "$D/runner.log" 2>&1
touch "$D/done"
