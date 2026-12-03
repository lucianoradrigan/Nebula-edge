# Banco de pruebas: batería oficial v2

Scripts para correr la batería de la memoria. El diseño (bloques, repeticiones,
criterios de éxito y calendario) está en la bitácora, §9.2. Lo medido va a
`mediciones/bateria/<bloque>/rep<k>/`.

Todo corre en la Pi salvo `flash_lote.sh`, que corre donde estén conectadas
las placas.

| Archivo | Qué hace |
|---|---|
| `placas.conf` | Las placas de la batería por tipo (`AZULES`, `VERDE`, `CHICAS`, `WROOM`) y lo que usa el runner: `IMV2` (las 8 con sensores), `GENERICAS` (las de datos dummy) y los puertos serie de las conectadas a la Pi |
| `bateria_runner.sh` | Corre un bloque entero: configs, márgenes, régimen, loggers, muestreo del AP, `pg_stat_statements` por corrida y export final |
| `cfg_set.py` | Cambia protocolo, deep sleep, ventana e intervalo de una o más placas, subiendo su `config_version` |
| `cfg_alta.py` | Da de alta placas nuevas en `config`, copiando una de referencia y con puertos UDP/TCP propios |
| `flash_lote.sh` | Flashea y verifica todas las placas conectadas por USB, con `build` (IM-V2), `build_dummy` (genéricas S3) o `--chip esp32` (genéricas WROOM-32), e imprime sus MAC Bluetooth |
| `ap_sampler.sh` | Estado del AP cada 2 s para todas las estaciones: RSSI, retransmisiones y cuántas hay asociadas |
| `export.sh` | Exporta un rango de tiempo: `data_1`, `data_2`, `log`, log del servidor (con marcas de tiempo) y `pg_stat_statements` |
| `analisis.py` | Resumen por corrida, placa y flujo: pérdida, paquetes atrasados, latencia, jitter, tasa, transición, RSSI y `t_switch` descompuesto; en los cambios, la pausa en el nodo y los paquetes descartados; en las fallas, la recuperación por placa; con deep sleep, ciclo, tiempo despierto y arranque. Escribe `memoria.csv` con la memoria libre de las placas con log serie. Con `--reps`, mediana e IQR entre repeticiones |
| `serial_log_quiet.py` | Logger serie que no resetea la placa (no toca DTR/RTS) y se reconecta si el puerto cae |

## Puesta en marcha

```bash
# En el Mac: subir los scripts a la Pi (además del rsync de raspberry/ del CLAUDE.md)
rsync -a bench/ nebulaedge@nebulaedge:Nebula-edge/bench/

# Placas genéricas: compilar la variante dummy y flashear todas las conectadas
cd esp32 && idf.py -B build_dummy -D SDKCONFIG=build_dummy/sdkconfig \
  -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.dummy" build
../bench/flash_lote.sh build_dummy          # imprime "MAC Bluetooth: ..."

# Si las genéricas son ESP32 clásico (WROOM-32): ver esp32/README.md
cd esp32 && idf.py -B build_esp32 -D IDF_TARGET=esp32 -D SDKCONFIG=build_esp32/sdkconfig \
  -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.dummy" build
../bench/flash_lote.sh --chip esp32         # puertos ttyUSB* y by-id

# En la Pi: darlas de alta (copiando la config de una IM-V2) y pegar la línea
# GENERICAS="..." que imprime en placas.conf
~/bench/venv/bin/python ~/Nebula-edge/bench/cfg_alta.py 34:85:18:A2:DB:4E MAC1 MAC2 ...
```

## Correr un bloque

```bash
cd ~/Nebula-edge/bench
setsid nohup ./bateria_runner.sh ~/bench-logs/bateria/E1/rep1 E1 1 > /dev/null 2>&1 < /dev/null &
# termina cuando aparece ~/bench-logs/bateria/E1/rep1/done
python3 analisis.py ~/bench-logs/bateria/E1/rep1
python3 analisis.py --reps ~/bench-logs/bateria/E1/rep1 ~/bench-logs/bateria/E1/rep2 ~/bench-logs/bateria/E1/rep3
```

Bloques: `humo`, `apmax` (tope de estaciones del AP), `E1`, `E2` (WiFi), `E2ble`,
`E3`, `E5` (12 pares de protocolos), `E5b` (empuje proactivo), `E6`, `E7` (fallas),
`E10` (24 h). E4 (señal) y E8 (router) necesitan mover placas o cambiar de red a
mano: se corren con `run` desde una terminal supervisada.

## Cómo se varía N sin desenchufar

`estacionar` deja las placas que sobran en deep sleep el tiempo justo para que
despierten al terminar el tramo. Por eso los barridos de E2 van de N grande a N
chico: una placa dormida no puede recibir la orden de despertar antes.

## Cuidados

- No abrir loggers serie con una prueba corriendo (ver CLAUDE.md).
- `ap_caido` (E7) baja el AP con `nmcli`: correrlo supervisado.
- Al terminar, el runner deja todas las placas en UDP sin deep sleep.
- Antes de medir, el runner espera hasta 2 min a que el reloj de la Pi esté
  sincronizado por NTP; si no lo está, deja `ABORTADO` en `runner.log` y no mide.
