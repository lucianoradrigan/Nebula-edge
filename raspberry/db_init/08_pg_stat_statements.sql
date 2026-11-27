-- Estadísticas por consulta (latencia de los INSERT de telemetría y del SELECT
-- de config) para la batería de pruebas.
--
-- Requiere que Postgres arranque con shared_preload_libraries=pg_stat_statements
-- (ver el servicio db en docker-compose.yml).
--
-- Como todo db_init/, corre solo al crear el volumen. En una base existente se
-- aplica a mano:
--   docker compose exec -T db psql -U nebulaedge -d nebulaedge < db_init/08_pg_stat_statements.sql
--
-- Para poner los contadores en cero al empezar una corrida:
--   SELECT pg_stat_statements_reset();

CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
