#!/bin/bash
# Flashea y verifica todas las placas conectadas por USB a este computador.
# Uso: flash_lote.sh [build|build_dummy]      (por defecto build: IM-V2)
#   build        firmware de las IM-V2 (memoria-v1)
#   build_dummy  variante con datos dummy para las ESP32-S3 genéricas
# Imprime por placa: puerto, MAC Bluetooth (el id en la tabla config), si las
# escrituras se verificaron y si la app en 0x20000 calza con el binario. Al
# final, la lista de MAC Bluetooth para pasarle a cfg_alta.py.
# Corre en el Mac (puertos /dev/cu.usbmodem*) o en la Pi (/dev/ttyACM*).
BUILD=${1:-build}
HERE=$(cd "$(dirname "$0")" && pwd)
DIR="$HERE/../esp32/$BUILD"
[ -f "$DIR/flash_args" ] || { echo "no existe $DIR/flash_args: compilar antes"; exit 1; }
export IDF_PATH=$HOME/esp/esp-idf
[ -d "$HOME/.espressif/python_env/idf5.4_py3.13_env" ] && export IDF_PYTHON_ENV_PATH=$HOME/.espressif/python_env/idf5.4_py3.13_env
source "$IDF_PATH/export.sh" > /dev/null 2>&1
cd "$DIR" || exit 1
echo "binario: $BUILD/nebulaedge.bin sha256 $(shasum -a 256 nebulaedge.bin 2>/dev/null | cut -c1-16 || sha256sum nebulaedge.bin | cut -c1-16)"

bt_mac() {   # MAC base (WiFi) + 2 = MAC Bluetooth, en mayúsculas
  python3 -c "import sys; m=int(sys.argv[1].replace(':',''),16)+2; print(':'.join(f'{(m>>s)&255:02X}' for s in range(40,-1,-8)))" "$1"
}

LIST=""
for p in /dev/cu.usbmodem* /dev/ttyACM*; do
  [ -e "$p" ] || continue
  base=$(python -m esptool --chip esp32s3 --port "$p" read_mac 2>&1 | awk '/MAC:/{print $2; exit}')
  [ -n "$base" ] || { echo "$p: no responde"; continue; }
  bt=$(bt_mac "$base")
  wr=$(python -m esptool --chip esp32s3 -p "$p" -b 460800 --before default_reset --after no_reset \
        write_flash @flash_args 2>&1 | grep -c "Hash of data verified")
  vf=$(python -m esptool --chip esp32s3 -p "$p" -b 460800 --after hard_reset \
        verify_flash 0x20000 nebulaedge.bin 2>&1 | grep -cE "verification OK|-- verify OK")
  echo "$p  BT $bt  escrituras_verificadas=$wr/4  app_ok=$vf"
  LIST="$LIST $bt"
done
echo "MAC Bluetooth:$LIST"
