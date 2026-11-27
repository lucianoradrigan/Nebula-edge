# Tamaño de los mensajes: protobuf vs. JSON

Mide cuántos bytes ocupa cada mensaje del contrato en protobuf y en tres
versiones de JSON con los mismos campos. Es un cálculo en el computador: no
pasa por la placa ni por la red.

- **Protobuf:** `SerializeToString()` con el `schema_pb2` del servidor, más el
  byte de tipo que lleva en el cable cada mensaje de la tabla. Desde
  `memoria-v2` también lo llevan Config y ConfigAck; con `memoria-v1` medían
  1 B menos (Config 123,3 y ConfigAck 29,7).
- **JSON cJSON:** lo que escribiría `cJSON_PrintUnformatted()` en el ESP32. cJSON
  guarda cada número como double, así que un float32 sale con `%1.15g` o, si eso
  no recupera el valor, con `%1.17g`. El formato está imitado en Python; no se
  compiló cJSON.
- **JSON mínimo:** cada float32 con la menor cantidad de dígitos que lo recupera
  sin pérdida, y sin espacios.
- **JSON claves cortas:** el mínimo, con claves de 1 a 3 letras.

El JSON lleva todos los campos, también los que valen cero. Protobuf (proto3)
no manda los ceros.

Se generan 5000 mensajes sintéticos por tipo, con semilla fija (`SEED` en el
script), y valores en los rangos y unidades del firmware: °C, Pa y % enteros,
resistencia de gas en Ω, m/s², rad/s, µT, id con forma de MAC y `time_sent_us`
en µs. La SSID y la contraseña de Config son de relleno (13 y 12 caracteres), no
las reales. Ninguna fila sale de la base.

## Cómo correrlo

Desde la raíz del repo, con el venv del servidor (trae protobuf 6.32.1, la
versión con que se generó `schema_pb2.py`):

```bash
raspberry/.venv/bin/python mediciones/tamanos/tamanos.py
# y para regenerar la tabla del anexo de la memoria:
raspberry/.venv/bin/python mediciones/tamanos/tamanos.py --tex <ruta>/anexos/tamanos_mensajes.tex
```

Imprime la tabla y escribe `resultados.csv` (mínimo, media y máximo por tipo
y codificación, más zlib nivel 9 por paquete como referencia). Con la misma
semilla, cada corrida da los mismos archivos.

`--tex` escribe la tabla del anexo, con solo Data_1, Data_2, Config y ConfigAck.
Necesita `\usepackage{makecell}` en el preámbulo.

## Versión del contrato

- `raspberry/server/schema.proto` de `memoria-v2`: agrega `PACKET_TYPE_CONFIG_ACK = 3`
  y `PACKET_TYPE_CONFIG = 8` al enum PacketType. Los mensajes no cambian. SHA-256
  `c8a809043a3e3dfbd60646bc210f2b1746192b075ac3d8e44fbfdf4f2614f028`.
- El de `memoria-v1` (`f245020`, 2026-11-03) tenía el SHA-256
  `d2c02ba831cd50f69c5f0a870100a6e761097ff8cd33e0535a02b4d42565e3f5`.
- La copia del firmware (`esp32/components/nebulaedge_proto_schema/schema.proto`)
  es idéntica.

## Resultado (media de bytes, N = 5000 por tipo)

| Mensaje | Protobuf | JSON cJSON | JSON mínimo | JSON claves cortas | mínimo/pb | cortas/pb |
|---|---|---|---|---|---|---|
| Data_1 | 51,6 | 181,4 | 168,4 | 113,4 | 3,26× | 2,20× |
| Data_2 (con acelerómetro) | 80,6 | 359,0 | 276,9 | 211,9 | 3,44× | 2,63× |
| Data_2 (acelerómetro en 0) | 65,6 | 307,2 | 258,6 | 193,6 | 3,94× | 2,95× |
| Config | 124,3 | 431,7 | 431,7 | 250,7 | 3,47× | 2,02× |
| ConfigAck | 30,7 | 118,7 | 118,7 | 67,7 | 3,87× | 2,21× |
| ModelStatus | 48,7 | 255,5 | 246,2 | 126,2 | 5,06× | 2,59× |
| ModelChunkRequest | 24,0 | 68,1 | 68,1 | 41,1 | 2,84× | 1,71× |
| InferResult C1 | 61,9 | 334,6 | 288,8 | 177,8 | 4,67× | 2,88× |
| InferResult C2 (+20 features) | 149,0 | 725,9 | 496,8 | 385,8 | 3,33× | 2,59× |

## Lo que no mide

Tiempo de serialización, RAM ni energía en el ESP32: solo bytes del mensaje,
sin las cabeceras de cada transporte (MQTT, UDP/IP, prefijo TCP, ATT).
