# ESP32 (Dispositivo)

Este documento describe cómo compilar, flashear y validar el firmware de los nodos ESP32 dentro de NebulaEdge.

## 1) Qué hace el firmware

Cada ESP32:

1. Espera configuración inicial por BLE.
2. Aplica esa configuración y cambia al protocolo indicado.
3. Envía telemetría de sensores en formato protobuf.
4. Detecta cambios de configuración en caliente mediante `config_version`.
5. Puede operar en modo continuo o discontinuo con deep sleep.
6. En modo INFER, baja un modelo de detección de fallas y lo corre en el propio device.

Mapeo de protocolos (`protocol_conf`):

- `0`: MQTT
- `1`: UDP
- `2`: TCP
- `3`: BLE
- `4`: INFER (sin telemetría; ver sección 7)

## 2) Sensores y datos recolectados

El firmware considera los siguientes sensores en la placa:

1. **BME688 (ambiental)**
- Temperatura
- Presión
- Humedad
- Gas (resistencia de gas / CO equivalente según conversión del firmware)

2. **BMI270 (IMU)**
- Aceleración en ejes X, Y, Z
- Giroscopio en ejes X, Y, Z

3. **BMM350 (magnetómetro)**
- Campo magnético en ejes X, Y, Z

En resumen, el sistema recolecta variables ambientales, inerciales y magnéticas, y las envía a la Raspberry para almacenamiento y procesamiento.

Nota: el formato exacto de los mensajes puede cambiar entre versiones del firmware.

## 3) Requisitos

1. ESP-IDF instalado y funcionando (`idf.py`).
2. Puerto serial disponible para flasheo (`/dev/ttyUSB0`, `/dev/ttyACM0`, etc.).
3. Raspberry y servidor NebulaEdge activos para entregar configuración BLE.

## 4) Compilar y flashear

Desde la raíz del repositorio:

```bash
cd esp32
idf.py set-target esp32s3
idf.py build
idf.py -p /dev/ttyUSB0 flash monitor
```

Notas:

- Ajusta el puerto según tu entorno.
- El target usado por este proyecto es `esp32s3`.

### Variante con datos dummy (placas sin sensores)

Para las pruebas de saturación con ESP32-S3 genéricas (por ejemplo N16R8, con
16 MB de flash) hay una variante que no lee sensores: las productoras llenan
Data_1 y Data_2 con valores sintéticos distintos de cero, del mismo tamaño que
los reales. El resto del firmware es idéntico. Se compila en un directorio
aparte, sin tocar el build de las IM-V2:

```bash
cd esp32
idf.py -B build_dummy -D SDKCONFIG=build_dummy/sdkconfig \
  -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.dummy" build
../bench/flash_lote.sh build_dummy     # flashea y verifica todas las conectadas
```

La opción es `CONFIG_NEBULAEDGE_DUMMY_SENSORS` (`main/Kconfig.projbuild`), apagada
por defecto.

### Variante IM-V1 (placa verde)

La IM-V1 tiene los mismos sensores (más APDS-9960, GPS y micrófono, que el
firmware no usa), pero su bus I2C va en SCL 47 / SDA 48. No tiene el expansor
FXL6408, así que corre sin microSD:

```bash
cd esp32
idf.py -B build_imv1 -D SDKCONFIG=build_imv1/sdkconfig \
  -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.imv1" build
../bench/flash_lote.sh build_imv1
```

### Variante para ESP32 clásico (ESP-WROOM-32, 4 MB)

Las genéricas pueden ser ESP32 clásico en vez de S3. El chip se elige con
`IDF_TARGET=esp32`, que carga solo `sdkconfig.defaults.esp32`. Que lea sensores o
mande datos dummy se elige aparte, igual que en el S3: la WROOM-32 del banco no
tiene sensores, así que lleva `sdkconfig.defaults.dummy`.

```bash
cd esp32
idf.py -B build_esp32 -D IDF_TARGET=esp32 -D SDKCONFIG=build_esp32/sdkconfig \
  -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.dummy" build
../bench/flash_lote.sh --chip esp32    # puertos ttyUSB* / cu.usbserial*
```

Qué cambia respecto del S3 (el código de la aplicación es el mismo):

- `sdkconfig.defaults.esp32`, que ESP-IDF carga solo con target `esp32`: flash de
  4 MB y `partitions_4mb.csv`. Solo ajustes de chip: los datos dummy vienen de
  `sdkconfig.defaults.dummy`, que se pasa en el comando.
- Las optimizaciones de WiFi y lwIP en IRAM quedan en flash: con ellas faltaban
  4,7 KB de IRAM. Con el ajuste, la IRAM queda al 84,6 %.
- `partitions_4mb.csv`: una sola app `factory` de 3 MB, sin OTA ni particiones de
  modelo (INFER no corre en estas placas; `model_store_init()` solo avisa).
- `main/board_pinout.h`: I2C en GPIO 21/22 y SPI en 23/18/19. En la WROOM-32 del
  banco no se usan (no tiene sensores ni SD). Un ESP32 clásico con sensores en
  21/22 se compila igual, sin `sdkconfig.defaults.dummy` (no probado en hardware).
- Consola por UART0 a través del puente USB-UART, no por USB-JTAG.

OJO: compilar con target `esp32` reescribe `target:` en `dependencies.lock`. Ese
cambio no se commitea: el lock del repo es el de las IM-V2 (`esp32s3`).

## 5) Flujo de arranque esperado

1. El dispositivo inicia BLE.
2. Espera la configuración inicial desde Raspberry.
3. Al recibir configuración válida, ejecuta el protocolo seleccionado.
4. Si la configuración cambia en DB (con nueva versión), el dispositivo aplica cambios sin reiniciar manualmente.

## 6) Modo continuo y deep sleep

Campos de configuración relevantes:

- `send_interval_s`: intervalo entre envíos en segundos.
- `sleep_time_s`: tiempo de deep sleep en segundos.
- `sleep_window_size`: cantidad de paquetes antes de dormir.

Comportamiento:

- Si `sleep_time_s = 0`, el envío es continuo.
- Si `sleep_time_s > 0`, el envío es discontinuo y luego entra a deep sleep.

## 7) Modo INFER

Con `protocol_conf = 4` el device se conecta al broker MQTT pero no manda
telemetría: corre un modelo de TensorFlow Lite Micro que clasifica fallas de
rodamiento a partir de ventanas de vibración. El flujo completo, del lado del
sistema, está en la sección 9 del README de la raíz. Del lado del firmware:

- `main/infer.c`: la task de INFER. Conduce la transferencia del modelo (pide
  los trozos de a uno, con reintentos), lo verifica y responde los pedidos de
  inferencia. `classify()` clasifica sin saber quién pidió: es el punto donde se
  enchufará la fuente de sensores propios (`infer_source = 2`, sin implementar).
- `main/model_runner.cc`: envuelve a TFLM (C++ por dentro, C por fuera). Carga el
  modelo directo desde la flash mapeada, sin copiarlo; en RAM solo vive la
  arena, que se reserva grande para cargar y después se achica a lo que el
  modelo usa más 1 KB (el v3 usa 2.528 B).
- `nebulaedge_model_store`: las dos ranuras del modelo (`model_a` y `model_b`
  en `partitions.csv`, 512 KB cada una). El modelo nuevo se escribe en la que no
  está activa y solo se activa si su sha256 calza; el avance de la
  transferencia queda en NVS.
- `nebulaedge_features`: port a C de `ml/features.py` (20 features de una
  ventana de 2048 muestras). Es C portable, sin ESP-IDF, para poder compilarlo
  en el computador y compararlo contra Python con `ml/check_features_c.py`.

TFLM entra como componente administrado (`espressif/esp-tflite-micro`, declarado
en `main/idf_component.yml`). `idf.py` lo baja a `managed_components/`, que no se
versiona; la versión exacta queda fijada en `dependencies.lock`, que sí.

La tabla de particiones es propia (`partitions.csv`): dos ranuras de app OTA de
4 MB y las dos ranuras del modelo.

## 8) Validación rápida

1. Levantar server y DB en Raspberry.
2. Flashear ESP32 y abrir monitor serial.
3. Confirmar que el dispositivo recibe configuración BLE.
4. Confirmar que empieza a transmitir por el protocolo configurado.
5. Cambiar `protocol_conf` y aumentar `config_version` en DB.
6. Verificar en monitor que se aplica el cambio en caliente.

## 9) Troubleshooting

1. El ESP32 no recibe configuración BLE:
- Revisar que el servidor en Raspberry esté corriendo.
- Revisar Bluetooth desbloqueado y dongle detectado en Raspberry.
2. No migra de protocolo:
- Confirmar que se incrementó `config_version` en DB.
3. No conecta por WiFi en TCP/UDP/MQTT:
- Verificar `ssid`, `passwd` y `host_ip_addr` entregados por la Raspberry.
4. Al abrir o cerrar el puerto serie la placa se reinicia o queda en `waiting for download`:
- Las líneas DTR/RTS del USB-Serial-JTAG del ESP32-S3 resetean el chip, y el
  efecto depende del sistema operativo.
- En macOS: bajar DTR y RTS antes de abrir el puerto. pyserial los levanta al
  abrir, y esa combinación deja al ESP32-S3 en modo descarga.
- En Linux: no tocarlos. Cambiarlos, incluso para bajarlos, pasa por un
  estado intermedio que resetea la placa.

## 10) Estructura del firmware

El proyecto sigue la organización estándar de ESP-IDF: `main/` orquesta y cada
pieza reutilizable vive en `components/`.

`main/main.c` es el orquestador: crea las colas de FreeRTOS, decide si la
configuración viene de NVS (al despertar de deep sleep) o de BLE (en arranque
en frío), inicializa los sensores y corre el bucle que abre el protocolo
activo y arranca sus tasks. El resto de `main/` son las piezas que usa:

| Archivo | Qué hace |
|---|---|
| `protocols.c` | La tabla `PROTOCOLS[]`: lo propio de cada protocolo (abrir, mandar datos, mandar ACK, recibir config, cerrar). Las tasks son las mismas para todos. |
| `data_path.c` | Las dos productoras de telemetría (traducen la lectura de cada driver al mensaje protobuf) y la task de envío. |
| `config_task.c` | La task de respuesta: recibe cada config (también por el canal de rescate BLE), la valida, la compara y confirma con `ConfigAck`. |
| `gate.c` | La compuerta cooperativa: pide a las tasks del camino de datos que se detengan en un punto seguro antes de cambiar de protocolo. |
| `power.c` | El deep sleep del modo discontinuo. |
| `diag.c` | Banner de arranque, motivo del último reinicio y monitor de memoria libre. |
| `infer.c`, `model_runner.cc` | Modo INFER (sección 7). |
| `app.h` | Constantes de tiempos y tamaños, e interruptores de compilación (`SD_PERSISTENCE`). |

Componentes, por rol:

| Rol | Componentes |
|---|---|
| Drivers de sensor | `bme688` (ambiental), `bmi270` (IMU), `bmm350` (magnetómetro). Portables: solo dependen de `nebulaedge_i2c`. |
| Buses | `nebulaedge_i2c` (sensores). El SPI lo inicializa cada cliente: `nebulaedge_microsd` y `nebulaedge_busscan` |
| Protocolos de salida | `nebulaedge_mqtt`, `nebulaedge_udp`, `nebulaedge_tcp`, `nebulaedge_ble` |
| Red | `nebulaedge_wifi` |
| Datos | `nebulaedge_proto_schema` (schema.proto + código generado) |
| Identidad, hora y config en NVS | `nebulaedge_device` (id y reloj del device), `nebulaedge_config_store` (config guardada para el deep sleep) |
| INFER | `nebulaedge_model_store` (ranuras del modelo), `nebulaedge_features` (features de vibración); en `main/`: `infer.c` y `model_runner.cc` |
| Almacenamiento local | `nebulaedge_microsd` (montar/desmontar), `nebulaedge_sdstorage` (escritura de paquetes). Solo escribe en modo deep sleep. |
| Definiciones compartidas | `nebulaedge_defs` |

Notas:

- **Los drivers de sensor son copiables a otro proyecto.** No conocen protobuf
  ni el formato de cable: cada uno devuelve su propio tipo en unidades físicas
  (`bme688_reading_t`, `bmi270_reading_t`, `bmm350_reading_t`) y `data_path.c` lo
  traduce al mensaje. Su única dependencia del proyecto es `nebulaedge_i2c`, así
  que copiar esas dos carpetas alcanza. Las constantes del chip (dirección I2C,
  ODR) viven en el header del driver, no en `nebulaedge_defs`.
- Los tres `*_read()` devuelven `esp_err_t`. Si el sensor está caído o todavía
  no hay muestra nueva, NO tocan la estructura de salida: así el caller
  distingue un fallo de una medición legítima de cero, cosa que antes era
  imposible.
- `nebulaedge_ble` cumple doble rol: es el canal de control (configuración
  inicial y rescate, con cualquier protocolo) y además uno de los cuatro
  protocolos de telemetría (cuando `protocol_conf = 3`). `ble_init()` corre una
  sola vez y no se deshace: el anuncio y la característica A quedan activos
  para que el servidor recupere un device que dejó de escucharlo por WiFi (ver
  la sección 1.1 del README de la raíz).
- Los UUIDs del servicio GATT deben coincidir con los declarados en
  [raspberry/server/gatt_uuids.py](../raspberry/server/gatt_uuids.py).
- `schema.proto` está duplicado a propósito entre firmware y servidor: son dos
  copias del mismo contrato y se editan juntas. Para regenerar el código C, ver
  [components/nebulaedge_proto_schema/README.md](components/nebulaedge_proto_schema/README.md).
- **La persistencia en microSD solo escribe en modo deep sleep**: las tasks de
  envío llaman a `sdstorage_write_packet()` únicamente cuando `sleep_time_s > 0`.
  El interruptor es `SD_PERSISTENCE` en `main/app.h`; con el interruptor en 0
  esa llamada corta en `sd_is_mounted()` y no escribe nada, sin que el resto del
  código lo note. En la IM-V2 el chip select cuelga del IO0 del expansor
  FXL6408: a SDSPI se le dice que no hay chip select y lo mueve el componente,
  porque entregárselo como pin virtual reiniciaba el chip por interrupt watchdog
  (el porqué está en `sd_mount()`, en `nebulaedge_microsd.c`).
- El montaje va con `.format_if_mount_failed` en true, heredado del bringup:
  hace que una tarjeta virgen sirva sin prepararla a mano, pero también formatea
  una que no monte por cualquier otro motivo.
- Las funciones públicas de `nebulaedge_tcp` llevan prefijo del componente
  (`nebulaedge_tcp_connect`) porque lwIP ya exporta un `tcp_connect` global y el
  enlace falla con símbolo duplicado.

## 11) Relación con la documentación general

- Guía completa del sistema: `README.md` (raíz).
- Módulos del servidor y cómo agregar un protocolo nuevo: sección 7 del README
  de la raíz.
- Modo INFER de punta a punta: sección 9 del README de la raíz.
- Entrenamiento de los modelos: `ml/README.md`.