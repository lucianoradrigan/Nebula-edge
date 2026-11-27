#!/bin/bash
# Flashea y verifica todas las placas conectadas por USB a este computador.
# Uso: flash_lote.sh [--chip esp32s3|esp32] [build]
#   --chip esp32s3   (por defecto) IM-V2 y ESP32-S3 genéricas, USB nativo
#                    (/dev/cu.usbmodem* en el Mac, /dev/ttyACM* en la Pi)
#   --chip esp32     ESP32 clásico (ESP-WROOM-32) con puente USB-UART
#                    (/dev/cu.usbserial*, /dev/cu.SLAB_USBtoUART*,
#                    /dev/cu.wchusbserial* en el Mac; /dev/ttyUSB* en la Pi)
#   build            directorio de esp32/ con el binario. Por defecto `build`
#                    con esp32s3 (IM-V2, memoria-v1) y `build_esp32` con esp32.
#                    Para las S3 genéricas: build_dummy.
# PORTS="p1 p2 ..." fija los puertos a mano en vez de buscarlos.
#
# En la Pi, /dev/ttyUSB0 es el LoRa: nunca se toca, ni por su nombre ni por un
# enlace de /dev/serial/by-id que apunte a él. Si una placa queda en ttyUSB0
# (porque el LoRa no está conectado), se avisa y se salta: reconectarla con el
# LoRa enchufado primero, o pasarla en PORTS sabiendo lo que se hace.
#
# Imprime por placa: puerto, MAC Bluetooth (el id en la tabla config), si las
# escrituras se verificaron y si la app calza con el binario. Al final, la
# lista de MAC Bluetooth para pasarle a cfg_alta.py.
CHIP=esp32s3
if [ "$1" = "--chip" ]; then CHIP=$2; shift 2; fi
case "$CHIP" in
  esp32s3) DEF_BUILD=build ;;
  esp32)   DEF_BUILD=build_esp32 ;;
  *) echo "chip no soportado: $CHIP (esp32s3 o esp32)"; exit 1 ;;
esac
BUILD=${1:-$DEF_BUILD}
LORA=/dev/ttyUSB0

HERE=$(cd "$(dirname "$0")" && pwd)
DIR="$HERE/../esp32/$BUILD"
[ -f "$DIR/flash_args" ] || { echo "no existe $DIR/flash_args: compilar antes"; exit 1; }
export IDF_PATH=$HOME/esp/esp-idf
[ -d "$HOME/.espressif/python_env/idf5.4_py3.13_env" ] && export IDF_PYTHON_ENV_PATH=$HOME/.espressif/python_env/idf5.4_py3.13_env
source "$IDF_PATH/export.sh" > /dev/null 2>&1
cd "$DIR" || exit 1

# El chip del binario tiene que calzar con --chip: un binario S3 en un ESP32
# clásico (o al revés) no arranca.
BIN_CHIP=$(sed -n 's/^CONFIG_IDF_TARGET="\(.*\)"$/\1/p' sdkconfig 2>/dev/null)
[ -z "$BIN_CHIP" ] || [ "$BIN_CHIP" = "$CHIP" ] || {
  echo "$BUILD está compilado para $BIN_CHIP, no para $CHIP"; exit 1; }

# Offset de la app y cantidad de imágenes, leídos de flash_args: el S3 tiene la
# app en ota_0 (0x20000) y escribe 4 imágenes; el clásico en factory (0x10000), 3.
APP_OFF=$(awk '$2 ~ /nebulaedge\.bin$/ {print $1}' flash_args)
N_IMG=$(grep -c '^0x' flash_args)
[ -n "$APP_OFF" ] || { echo "flash_args no tiene nebulaedge.bin"; exit 1; }

if command -v shasum > /dev/null; then SHA=$(shasum -a 256 nebulaedge.bin | cut -c1-16)
else SHA=$(sha256sum nebulaedge.bin | cut -c1-16); fi
echo "binario: $BUILD/nebulaedge.bin ($CHIP, app en $APP_OFF) sha256 $SHA"

bt_mac() {   # MAC base (WiFi) + 2 = MAC Bluetooth, en mayúsculas
  python3 -c "import sys; m=int(sys.argv[1].replace(':',''),16)+2; print(':'.join(f'{(m>>s)&255:02X}' for s in range(40,-1,-8)))" "$1"
}

# Puertos candidatos. En Linux se prefiere /dev/serial/by-id (estable entre
# reconexiones) y se deduplica por el dispositivo real.
buscar_puertos() {
  local pat_mac pat_linux
  if [ "$CHIP" = esp32s3 ]; then
    pat_mac="/dev/cu.usbmodem*"; pat_linux="/dev/ttyACM*"
  else
    pat_mac="/dev/cu.usbserial* /dev/cu.SLAB_USBtoUART* /dev/cu.wchusbserial*"; pat_linux="/dev/ttyUSB*"
  fi
  local vistos=" " p real
  if [ -d /dev/serial/by-id ]; then
    for p in /dev/serial/by-id/*; do
      [ -e "$p" ] || continue
      real=$(readlink -f "$p")
      case "$real" in $pat_linux) ;; *) continue ;; esac
      vistos="$vistos$real "
      echo "$p"
    done
  fi
  # shellcheck disable=SC2086
  for p in $pat_mac $pat_linux; do
    [ -e "$p" ] || continue
    case "$vistos" in *" $p "*) continue ;; esac
    echo "$p"
  done
}

PORT_LIST=${PORTS:-$(buscar_puertos)}

LIST=""
for p in $PORT_LIST; do
  [ -e "$p" ] || { echo "$p: no existe"; continue; }
  if [ "$(readlink -f "$p" 2>/dev/null || echo "$p")" = "$LORA" ] && [ -z "$PORTS" ]; then
    echo "$p: es $LORA (LoRa), se salta"; continue
  fi
  base=$(python -m esptool --chip "$CHIP" --port "$p" read_mac 2>&1 | awk '/MAC:/{print $2; exit}')
  [ -n "$base" ] || { echo "$p: no responde (¿otro chip o en uso?)"; continue; }
  bt=$(bt_mac "$base")
  wr=$(python -m esptool --chip "$CHIP" -p "$p" -b 460800 --before default_reset --after no_reset \
        write_flash @flash_args 2>&1 | grep -c "Hash of data verified")
  vf=$(python -m esptool --chip "$CHIP" -p "$p" -b 460800 --after hard_reset \
        verify_flash "$APP_OFF" nebulaedge.bin 2>&1 | grep -cE "verification OK|-- verify OK")
  echo "$p  BT $bt  escrituras_verificadas=$wr/$N_IMG  app_ok=$vf"
  LIST="$LIST $bt"
done
echo "MAC Bluetooth:$LIST"
