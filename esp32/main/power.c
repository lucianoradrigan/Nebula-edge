/* Deep sleep del modo discontinuo. Salió de main.c tal cual. */
#include <stdint.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_sleep.h"
#include "nebulaedge_defs.h"
#include "nebulaedge_config_store.h"
#include "nebulaedge_device.h"
#include "nebulaedge_i2c.h"
#include "nebulaedge_microsd.h"
#include "nebulaedge_wifi.h"
#include "bmm350.h"
#include "bme688.h"
#include "bmi270.h"
#include "app.h"
#include "protocols.h"
#include "gate.h"
#include "power.h"

/* Deep sleep helper para modo discontinuo. La llama la task de envío cuando la
 * ventana despierta terminó (data_path.c). */
void deep_sleep_if_needed(void) {

    if (!current_config || current_config->sleep_time_s <= 0) {
        return;
    }

    uint64_t sleep_us = (uint64_t)current_config->sleep_time_s * 1000000ULL;
    
    const protocol_ops_t *proto = &PROTOCOLS[current_config->protocol_conf];

    /* Detiene las productoras y la task de respuesta antes de dormir. La de
     * respuesta hay que pararla porque el aviso de deep sleep cierra el
     * transporte y no tiene sentido que siga esperando config sobre él.
     *
     * A la task de ENVÍO no se la espera: es la que está ejecutando esto. */
    ESP_LOGI(TAG, "Deteniendo tasks antes de dormir");
    pause_for_deep_sleep(proto->id);

    /* Respiro para que el último paquete de la ventana alcance a salir antes
     * de que el deep sleep corte el enlace. Solo BLE lo declara. */
    if (proto->last_packet_delay_ms > 0) {
        vTaskDelay(pdMS_TO_TICKS(proto->last_packet_delay_ms));
    }

    /* Avisa al server que se va a dormir, antes de cerrar. No se espera
     * respuesta, así que se repite lo que diga la tabla: tres veces en los de
     * socket, una sola en BLE — acá eso importa más todavía, porque cada
     * reenvío son milisegundos despierto antes de dormir.
     *
     * Va por send_data() y no por send_ack(): el flag viaja por el mismo canal
     * que la telemetría (tópico /data en MQTT, característica B en BLE), no por
     * el de los ACKs. */
    int flag_sent = 0;
    for (int i = 0; i < proto->control_repeats; i++) {
        if (proto->send_data((const uint8_t *)DEEP_SLEEP_FLAG, DEEP_SLEEP_FLAG_LEN) == ESP_OK) {
            flag_sent++;
        }
        vTaskDelay(pdMS_TO_TICKS(CONTROL_PKT_REDUNDANCY_DELAY_MS));
    }
    if (flag_sent == 0) {
        ESP_LOGW(TAG, "%s: el aviso de deep sleep no salió; el servidor va a ver una caída",
                 proto->name);
    }

    proto->close();

    config_store_save(current_config);
    
    /* Cada driver se saca del bus solo. Tiene que ser ANTES del
     * i2c_master_deinit: borrar el bus invalida los handles de sus slaves. */
    bmm350_deinit();
    bme688_deinit();
    bmi270_deinit();
    /* La SD también, y por el mismo motivo que en el cambio de protocolo: su
     * chip select cuelga del expansor, que a su vez cuelga de este bus. Acá
     * importa además cerrar la FAT antes de cortar la alimentación, para no
     * dejar el sistema de archivos marcado como sucio; los datos ya están en la
     * tarjeta porque sdstorage hace fflush() por línea. */
#if SD_PERSISTENCE
    sd_unmount();
    fxl6408_del(io_expander);
    io_expander = NULL;
#endif
    i2c_master_deinit(&bus_handle);
    
    vTaskDelay(pdMS_TO_TICKS(DEEP_SLEEP_SETTLE_MS));

    /* Desasociarse del AP antes de dormir. Antes la placa entraba en deep
     * sleep con la asociación viva: el AP la seguía contando como estación
     * hasta expirarla, y con su tope de 8 un despertar podía quedarse sin
     * cupo. Tras 30 s sin WiFi la placa se reinicia por diseño, y se perdían
     * ~2 min de datos (DB:4E en Transporte, 51:CE en la prueba de resistencia
     * del 01-12). BLE no usa WiFi: no hay nada que soltar.
     *
     * Va DESPUÉS de la espera y no junto a proto->close(): el aviso de deep
     * sleep y el cierre de TCP quedan en la pila de lwIP y necesitan la radio
     * encendida para salir o retransmitirse. Con la desasociación pegada al
     * close(), un aviso se perdió y el servidor no aceptó la conexión
     * siguiente hasta su timeout de 60 s (11 paquetes perdidos, 02-12). */
    if (proto->needs_wifi) {
        wifi_deinit_sta();
    }
    
    ESP_LOGI(TAG, "Entrando deep sleep por %lu s", (unsigned long)current_config->sleep_time_s);
    device_clock_save_before_deep_sleep(sleep_us);
    
    esp_sleep_enable_timer_wakeup(sleep_us);
    esp_deep_sleep_start();
}
