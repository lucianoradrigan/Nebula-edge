#!/bin/bash
# Estado del AP para todas las estaciones asociadas, cada 2 s, hasta que exista
# el archivo FIN (o pasen SEGUNDOS). Una línea por estación y muestra:
#   epoch;mac_wifi;signal=-52 [-52, -54] dBm;tx retries=..;tx failed=..;...
# La MAC es la WiFi (Bluetooth menos 2). Con "estaciones=N" por muestra se mide
# también el tope de estaciones del AP.
# Uso: ap_sampler.sh SALIDA SEGUNDOS [ARCHIVO_FIN]
OUT=$1; END=$(( $(date +%s) + $2 )); STOP=${3:-/nonexistent}
IW=/usr/sbin/iw
while [ $(date +%s) -lt $END ] && [ ! -f "$STOP" ]; do
  T=$(date +%s.%N)
  $IW dev wlan0 station dump 2>/dev/null | awk -v t="$T" -F':\t*' '
    /^Station/ { if (line) print line; split($0, a, " "); line = t ";" a[2]; n++; next }
    /signal:|signal avg:|tx retries|tx failed|rx drop misc|tx bitrate|rx bitrate|inactive time|connected time/ {
      gsub(/^[ \t]+|[ \t]+$/, "", $1); gsub(/^[ \t]+/, "", $2); line = line ";" $1 "=" $2 }
    END { if (line) print line; print t ";estaciones=" n+0 }' >> "$OUT"
  sleep 2
done
