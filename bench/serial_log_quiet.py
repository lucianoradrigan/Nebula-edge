"""Logger serie para pruebas largas: como serial_log.py, pero si el puerto se
cae (reinicio de la placa, USB que se re-enumera) espera y se reconecta, y lo
anota en el log. Corre en la Pi con el python3 del sistema (trae pyserial).
Uso: serial_log_quiet.py PUERTO ARCHIVO SEGUNDOS [--reset]"""
import sys, time, serial

port, out, secs = sys.argv[1], sys.argv[2], float(sys.argv[3])
reset = "--reset" in sys.argv
end = time.time() + secs

def stamp():
    return time.strftime("%H:%M:%S ")

with open(out, "a", buffering=1, encoding="utf-8", errors="replace") as f:
    while time.time() < end:
        try:
            s = serial.Serial()
            s.port, s.baudrate, s.timeout = port, 115200, 0.5
            # sin tocar DTR/RTS: bajarlos en orden DTR-RTS deja un instante RTS=1 DTR=0, que es el reset del USB del ESP32-S3
            s.open()
            if reset:
                s.rts = True; time.sleep(0.1); s.rts = False
                reset = False
            f.write(stamp() + "[logger] puerto abierto\n")
            while time.time() < end:
                line = s.readline()
                if line:
                    f.write(stamp() + line.decode("utf-8", "replace").rstrip("\r\n") + "\n")
        except Exception as e:
            f.write(stamp() + f"[logger] puerto caído: {e}; reintento en 2 s\n")
            time.sleep(2)
