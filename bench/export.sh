#!/bin/bash
# Exporta lo medido en un rango de tiempo a CSV comprimidos, para el análisis y
# para guardar en mediciones/bateria/.
# Uso: export.sh DESDE_EPOCH HASTA_EPOCH DIRECTORIO
#   data_1.csv.gz, data_2.csv.gz: id_device,time_server,time_sent,seq,config_version_applied
#       (epoch en segundos con µs)
#   log.csv.gz: la tabla log del rango (heartbeats y handshakes)
#   server.log.gz: el log del contenedor del servidor en el rango
#   pg_stat.csv: pg_stat_statements al momento del export
# Corre en la Pi.
set -e
FROM=$1; TO=$2; D=$3
RB=~/Nebula-edge/raspberry
mkdir -p "$D"
psql_q() { (cd $RB && docker compose exec -T db psql -U nebulaedge -d nebulaedge -At -F, -c "$1"); }
RANGE="time_server >= to_timestamp($FROM) AT TIME ZONE 'UTC' AND time_server < to_timestamp($TO) AT TIME ZONE 'UTC'"
EP="extract(epoch FROM time_server AT TIME ZONE 'UTC')"
ES="extract(epoch FROM time_sent AT TIME ZONE 'UTC')"
for t in data_1 data_2; do
  psql_q "COPY (SELECT id_device, $EP, $ES, seq, config_version_applied
           FROM nebulaedge_schema.$t WHERE $RANGE ORDER BY time_server) TO STDOUT WITH CSV" | gzip > "$D/$t.csv.gz"
done
psql_q "COPY (SELECT * FROM nebulaedge_schema.log WHERE $RANGE ORDER BY time_server) TO STDOUT WITH CSV HEADER" | gzip > "$D/log.csv.gz"
docker logs -t --since "$(date -u -d @$FROM +%Y-%m-%dT%H:%M:%SZ)" --until "$(date -u -d @$TO +%Y-%m-%dT%H:%M:%SZ)" \
  nebulaedge_server 2>&1 | gzip > "$D/server.log.gz"
psql_q "COPY (SELECT calls, round(mean_exec_time::numeric, 3), round(max_exec_time::numeric, 3),
         round(stddev_exec_time::numeric, 3), left(regexp_replace(query, '\s+', ' ', 'g'), 120)
         FROM pg_stat_statements ORDER BY calls DESC LIMIT 15) TO STDOUT WITH CSV" > "$D/pg_stat.csv"
echo "exportado $D: $(zcat "$D/data_1.csv.gz" | wc -l) Data_1, $(zcat "$D/data_2.csv.gz" | wc -l) Data_2"
