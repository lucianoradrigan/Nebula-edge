"""Descubrimiento BLE de los nodos y arranque de su sesión.

UTILIDAD PRINCIPAL
    Es la puerta de entrada de todo dispositivo al sistema. Escanea anuncios
    BLE sin parar y, por cada ESP32 que reconoce como propio, hace el
    handshake inicial y le abre una sesión.

FLUJO POR DISPOSITIVO DESCUBIERTO
    1. Filtra el anuncio por nombre y manufacturer data (`_is_target_advertisement`).
    2. Busca su configuración en Postgres usando la MAC como id_device.
    3. Se conecta por BLE y escribe la config en la característica A.
    4. Registra la conexión en la tabla `log`.
    5. Lanza una task de sesión (`protocol_dispatch.handle_protocol`) y vuelve a escanear.

CONCURRENCIA
    Cada dispositivo corre en su propia task de asyncio, así que varios nodos
    avanzan en paralelo. `active_tasks` evita abrir dos sesiones para el mismo
    device y `last_connect_attempt` impone un cooldown entre reintentos.

CONEXIONES QUE QUEDAN ABIERTAS AL REINICIAR EL SERVIDOR
    La conexión BLE la sostiene BlueZ, no este proceso. Si el servidor muere o
    se reinicia con un nodo conectado por BLE, BlueZ deja la conexión abierta:
    el nodo no ve ninguna desconexión, no vuelve a anunciarse, y el servidor
    nuevo escanea y no lo encuentra nunca (ensayo de E7, 03-12: 39 min mudo,
    hasta un reset por USB). Por eso `run()` corta primero, por D-Bus, las
    conexiones a nodos propios que hayan quedado abiertas
    (`_cortar_conexiones_abiertas`).

CUIDADO CON EL SCANNER
    bleak recomienda no escanear mientras se establece una conexión, así que
    el escaneo se detiene antes de conectar y se reactiva después. Como las
    sesiones BLE también necesitan pausarlo, el acceso va protegido por
    `scanner_lock` y los callbacks `_scanner_stop`/`_scanner_start` se le
    pasan a la sesión.
"""
from __future__ import annotations
import asyncio
import time
from enum import Enum
from typing import Dict

from bleak import BleakScanner, BleakClient
from bleak.exc import BleakError
from bleak.backends.device import BLEDevice

from gatt_uuids import UUID_CHAR_A
from models import BleContext, Timeouts, ConfigData, Log
from codec import DataCodec
from system import utc_epoch_now_us, database_dsn, log, BLEAdapterResolver
from repository import DatabaseRepository
from protocol_dispatch import handle_protocol, PROTOCOL_BLE, VALID_PROTOCOLS


def conexiones_abiertas(objetos: dict, adapter: str, nombre: str) -> list[tuple[str, str]]:
    """[(ruta D-Bus, MAC)] de los nodos propios que BlueZ tiene conectados en `adapter`.

    `objetos` es la respuesta de org.freedesktop.DBus.ObjectManager.GetManagedObjects
    de org.bluez: {ruta: {interfaz: {propiedad: Variant}}}. Se filtra por
    adaptador y por nombre, para no cortar otros dispositivos de la Pi.
    """
    prefijo = f"/org/bluez/{adapter}/"
    val = lambda props, k: getattr(props.get(k), "value", None)
    out = []
    for ruta, interfaces in objetos.items():
        dev = interfaces.get("org.bluez.Device1")
        if not dev or not ruta.startswith(prefijo) or not val(dev, "Connected"):
            continue
        if (val(dev, "Name") or val(dev, "Alias")) != nombre:
            continue
        out.append((ruta, val(dev, "Address")))
    return out


class DeviceDiscovery:
    """Gestiona el descubrimiento BLE y crea sesiones por dispositivo.

    Flujo general:
    1. Escanea anuncios BLE y filtra por nombre y manufacturer data.
    2. Obtiene configuración inicial desde la BD.
    3. Escribe la config inicial por BLE.
    4. Lanza una sesión por dispositivo para manejar el protocolo activo.
    """
    class State(Enum):
        DISCOVERED = 0
        CONNECTING = 1
        CONNECTED = 2

    def __init__(
        self,
        name_target="ESP_NEBULAEDGE",
        db_dsn: str | None = None,
        max_parallel_connects: int = 8,
        timeouts: Timeouts | None = None,
    ):
        """Inicializa parámetros de escaneo BLE y acceso a BD."""
        self.name_target = name_target                                      # Nombre BLE objetivo
        self.db_dsn = db_dsn or database_dsn()                              # DSN de conexión a la base de datos (system.py)
        self.devices = {}                                                   # Estado por dispositivo descubierto
        self.shared_queue = asyncio.Queue()                                 # Cola de dispositivos descubiertos
        self.max_parallel_connects = max_parallel_connects                  # Límite de conexiones simultáneas
        self.timeouts = Timeouts() if timeouts is None else timeouts        # Timeouts centralizados (models.py)
        self.last_connect_attempt: Dict[str, float] = {}                    # Diccionario de últimos intentos por dispositivo
        self.active_tasks: Dict[str, asyncio.Task] = {}                     # Tasks activas por dispositivo
        self.scanner = None                                                 # Instancia de BleakScanner
        self.scanner_lock = asyncio.Lock()                                  # Lock para start/stop del scanner
        self.scanner_running = False                                        # Estado de escaneo
        self.ble_adapter = BLEAdapterResolver.resolve()                     # Forzar adaptador BLE
        log(f"[BLE] Usando adaptador: {self.ble_adapter}")

    async def _scanner_stop(self):
        """Detiene el escaneo BLE si está activo.

        Atrapa BleakError y no solo BleakDBusError (que es una subclase). Con el
        adaptador desaparecido de BlueZ -un dongle que se resetea por USB, un
        bluetoothd que se reinicia- bleak lanza BleakError("adapter ... not
        found"). Antes eso salía de acá y mataba a connection_worker, la única
        task que entrega la config inicial: el servidor seguía escaneando sin
        atender a nadie, sin ningún aviso. Lo cubre test_discovery.py.

        El escaneo queda marcado como detenido aunque stop() falle: bleak suelta
        su handle de parada ANTES de llamarlo, así que para él ya está detenido,
        y dejarlo en True impedía que el próximo _scanner_start() lo rearmara.
        """
        if self.scanner is None:
            return
        if not self.scanner_running:
            return
        self.scanner_running = False
        try:
            await self.scanner.stop()
        except BleakError as e:
            log(f"[BLE] stop scan falló: {e}")

    async def _scanner_start(self):
        """Inicia el escaneo BLE si está detenido. Si falla, queda detenido y se
        reintenta en el próximo llamado (a más tardar en el reinicio periódico
        de run(), cada scan_restart_sec). Ver _scanner_stop() por qué BleakError."""
        if self.scanner is None:
            return
        if self.scanner_running:
            return
        try:
            await self.scanner.start()
            self.scanner_running = True
        except BleakError as e:
            log(f"[BLE] start scan falló: {e}")

    def _is_target_advertisement(self, device, adv) -> bool:
        """Valida si el advertisement BLE corresponde a un dispositivo target."""
        name = adv.local_name
        if self.name_target != name:
            return False

        # Validar manufacturer data (acepta formatos típicos de Bleak)
        # BANCO macOS: CoreBluetooth no entrega el manufacturer data como BlueZ.
        # mfg_data = adv.manufacturer_data or {}
        # payload = mfg_data.get(76, b"")  # 0x004C Apple (usado en firmware)
        # if payload:
        #     return payload.endswith(b"\x01") or payload.endswith(b"\x02")
        # return False
        return True

    def on_connect(self, device, adv):
        """Callback de descubrimiento BLE usado por BleakScanner cuando se detecta advertisements de
           cualquier dispositivo. Encola los dispositivos target."""
        addr = device.address
        now = time.monotonic()

        # Evita la reconexión a un mismo dispositivo
        if addr in self.devices or addr in self.active_tasks:
            return

        # Chequea que sea un dispositivo objetivo
        if not self._is_target_advertisement(device, adv):
            return

        # Evita reconexiones demasiado frecuentes por dispositivo (cooldown)
        last = self.last_connect_attempt.get(addr, 0.0)
        if now - last < self.timeouts.connect_cooldown_sec:
            return
        self.last_connect_attempt[addr] = now

        # Cambia el estado del dispositivo y encola
        self.devices[addr] = self.State.DISCOVERED
        self.shared_queue.put_nowait(device)

    async def connection_worker(self):
        """Consume la cola de descubrimientos y crea sesiones BLE por dispositivo. Debe correr en un task aparte."""
        log("Esperando conexiones BLE...")
        while True:
            device = await self.shared_queue.get()
            addr = device.address

            # Comprobación para evitar dos task para el mismo dispositivo
            if addr in self.active_tasks:
                continue

            self.devices[addr] = self.State.CONNECTING
            log(f"Device {addr} encontrado")

            config = None
            try:
                config = await DatabaseRepository(self.db_dsn).get_config_async(addr)
                if config:
                    # La contraseña NO se imprime: esta línea sale en cada
                    # descubrimiento y la salida del servidor se suele redirigir a
                    # archivo. Se deja el largo, que es lo único útil para depurar:
                    # distingue "no se leyó" de "se leyó y el device no autentica".
                    log(f"[WiFi] SSID: {config.ssid}, Contraseña: {len(config.passwd or '')} chars")
            except Exception as e:
                log(f"Error al conectar/obtener config para {addr}: {e}")
                self.devices.pop(addr, None)
                continue

            if config is None:
                log(f"No se encontró configuración para device_id {addr}")
                self.devices.pop(addr, None)
                continue

            # Error de la tabla config, no del device: no tiene sentido
            # mandarle algo que no puede aplicar.
            if config.protocol_conf not in VALID_PROTOCOLS:
                log(f"protocol_conf inválido ({config.protocol_conf}) en la config de {addr}: no se envía")
                self.devices.pop(addr, None)
                continue

            # Cierra scanner activo para realizar conexión BT (recomendado en documentación de Bleak)
            if self.scanner is not None:
                async with self.scanner_lock:
                    await self._scanner_stop()

            # Si el protocolo es BLE, esta misma conexión es la que va a usar
            # la sesión: cerrarla acá obligaría al transporte a reconectar de
            # inmediato, y cada conexión nueva paga otro descubrimiento de
            # servicios en BlueZ. Para los otros protocolos sí se cierra: el
            # device se va a WiFi y no vuelve a usar BLE.
            reuse_connection = config.protocol_conf == PROTOCOL_BLE
            client = BleakClient(
                device,
                timeout=self.timeouts.ble_connect_sec,
                adapter=self.ble_adapter,
            )
            connection_handed_over = False

            try:
                await client.connect()
                log(f"Conectado exitosamente a {addr}")
                self.devices[addr] = self.State.CONNECTED
                # Se serializa recién acá, ya conectado: la config lleva la hora
                # del servidor en µs (time_server_us, puesta al serializar), y
                # serializada antes de connect() le quedaba encima lo que tardó
                # la conexión, ~3,5 s medidos en banco, como atraso del reloj.
                await client.write_gatt_char(UUID_CHAR_A, DataCodec.serialize_config(config),
                                             response=True)
                sent_at_us = utc_epoch_now_us()

                # Registra envío de configuración inicial al dispositivo.
                await DatabaseRepository(self.db_dsn).insert_log_async(
                    Log(
                        id_device=config.id_device,
                        status_report=1,
                        protocol_report=config.protocol_conf,
                        batt_level=None,      # el device no mide batería
                        time_client_us=sent_at_us,
                        time_server_us=sent_at_us,
                    )
                )

                if self.active_tasks:
                    log(f"Tasks activas: {len(self.active_tasks)} -> {list(self.active_tasks.keys())}")
                else:
                    log("Tasks activas: 0")
                log(f"Creando task de sesión por dispositivo {addr}")
                task = asyncio.create_task(
                    self._device_session(device, config, client if reuse_connection else None)
                )
                self.active_tasks[addr] = task
                connection_handed_over = reuse_connection

            except Exception as e:
                log(f"Fallo en la primera conexión BLE con {addr}: {type(e).__name__}: {e!r}")
                log(f"Pop device {addr}")
                self.devices.pop(addr, None)

            finally:
                # La conexión se cierra salvo que se la haya entregado a una
                # sesión, que a partir de ese momento es su dueña.
                if not connection_handed_over:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

                # Reactiva scanner
                if self.scanner is not None:
                    async with self.scanner_lock:
                        await self._scanner_start()

    async def _device_session(self, device: BLEDevice, initial_config: "ConfigData", ble_client=None):
        """Wrapper de sesión por dispositivo, asegura limpieza al terminar.

        `ble_client` es la conexión que quedó abierta del handshake inicial
        cuando el protocolo es BLE. La sesión la adopta y normalmente la cierra
        ella misma; el cierre de acá es la red de seguridad para cuando nunca
        llegó a adoptarla (protocol_conf inválido, excepción al abrir, cancelación).
        """
        last_protocol = -1
        try:
            last_protocol = await handle_protocol(
                device.address,
                self.db_dsn,
                initial_config,
                timeouts=self.timeouts,
                ble=BleContext(
                    device=device,
                    adapter=self.ble_adapter,
                    scanner_lock=self.scanner_lock,
                    scanner_stop=self._scanner_stop,
                    scanner_start=self._scanner_start,
                    client=ble_client,
                ),
            )
        finally:
            if ble_client is not None and ble_client.is_connected:
                try:
                    await ble_client.disconnect()
                except Exception:
                    pass
            addr = device.address
            self.active_tasks.pop(addr, None)
            server_time_us = utc_epoch_now_us()
            # Permite re-descubrimiento si se pierde la conexión. Va ANTES de
            # tocar la base: si el INSERT de abajo falla (Postgres caído o
            # reiniciándose), la excepción cortaba el finally y el device quedaba
            # marcado para siempre, así que el descubrimiento lo ignoraba hasta
            # reiniciar el servidor. Medido en banco reiniciando Postgres: dos
            # placas fuera indefinidamente.
            self.devices.pop(addr, None)
            log(f"Pop device {addr}")
            # Registra la desconexión; si la base no está, se pierde solo el registro.
            try:
                await DatabaseRepository(self.db_dsn).insert_log_async(
                    Log(
                        id_device=addr,
                        status_report=0,
                        protocol_report=last_protocol,
                        batt_level=None,      # el device no mide batería
                        time_client_us=server_time_us,
                        time_server_us=server_time_us,
                    )
                )
            except Exception as e:
                log(f"No se pudo registrar la desconexión de {addr} en la base: {type(e).__name__}: {e}")

    async def _cortar_conexiones_abiertas(self):
        """Corta las conexiones BLE a nodos propios que quedaron abiertas (ver docstring del módulo).

        Va por D-Bus contra BlueZ. Si algo falla solo se registra: el servidor
        arranca igual, como antes.
        """
        try:
            from dbus_fast import BusType, Message, MessageType
            from dbus_fast.aio import MessageBus
        except ImportError:
            return                      # macOS (CoreBluetooth): no aplica
        bus = None
        try:
            bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
            reply = await bus.call(Message(destination="org.bluez", path="/",
                                           interface="org.freedesktop.DBus.ObjectManager",
                                           member="GetManagedObjects"))
            if reply.message_type == MessageType.ERROR:
                log(f"[BLE] No se pudieron listar los dispositivos de BlueZ: {reply.body}")
                return
            for ruta, mac in conexiones_abiertas(reply.body[0], self.ble_adapter, self.name_target):
                r = await bus.call(Message(destination="org.bluez", path=ruta,
                                           interface="org.bluez.Device1", member="Disconnect"))
                if r.message_type == MessageType.ERROR:
                    log(f"[BLE] {mac}: no se pudo cortar la conexión abierta: {r.body}")
                else:
                    log(f"[BLE] {mac}: conexión abierta de antes del arranque, cortada para que vuelva a anunciarse")
        except Exception as e:
            log(f"[BLE] No se pudieron revisar las conexiones abiertas: {type(e).__name__}: {e}")
        finally:
            if bus is not None:
                bus.disconnect()

    async def run(self):
        """Inicia el escaneo BLE y reinicia periódicamente el adaptador."""
        await self._cortar_conexiones_abiertas()
        asyncio.create_task(self.connection_worker())
        self.scanner = BleakScanner(self.on_connect, adapter=self.ble_adapter)
        async with self.scanner_lock:
            await self._scanner_start()
        try:
            while True:
                # Reinicia el escaneo periódicamente para evitar bloqueos del adaptador BLE
                await asyncio.sleep(self.timeouts.scan_restart_sec)
                async with self.scanner_lock:
                    await self._scanner_stop()
                    await self._scanner_start()
        finally:
            if self.scanner is not None:
                async with self.scanner_lock:
                    await self._scanner_stop()
