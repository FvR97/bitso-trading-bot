# V2.1 — Histórico público BTC/MXN
La V1 permanece intacta. V2.1 es el recolector de datos de V2, no otro motor de trading.
Usa exclusivamente GET https://api.bitso.com/v3/trades/ con book=btc_mxn,
sort=desc, limit=100 y marcador de la operación anterior. Sin credenciales de
Bitso, compras, ventas, apalancamiento, servicios de pago ni datos de cuenta.
API documentada para operaciones recientes: no garantiza acceso a 365 días.
Se limita a 100 páginas por ejecución, con al menos 2.1 segundos entre solicitudes.
No intenta sortear límites ni errores del proveedor. Una ejecución por hora
puede ser insuficiente para recuperar todo el historial, si el volumen es alto.

## Flujo
- Cada ejecución examina el historial hacia atrás desde el primer corte y las
  horas nuevas desde el último corte alcanzado. El checkpoint JSON conserva
  cursores y velas parciales para reanudar sin volver a contar operaciones.
- Solo publica velas UTC cerradas tras cruzar su límite inferior. No inventa
  velas sin operaciones. Rechaza mercado incorrecto, orden incoherente y datos
  inválidos. El CSV es compatible con backtest.py.
- Salidas: historico/state.json, BTCMXN_1h.csv, status.json, resumen.md.
  El informe indica fecha de primera/última vela, horas continuas, errores y cobertura.
- El workflow ejecuta V2 automáticamente solo si existen 8960 velas consecutivas
  y recientes (365 días + 200 horas de calentamiento) y no hay error. Después
  publica el informe y artefactos. El histórico y el backtest original son
  independientes; no reemplaza sus datos ni selecciona estrategias automáticamente.
- Si la API deja de devolver páginas, el recorrido se marca agotado y no se
  certifica la parte incompleta. No se promete recuperar el año completo.
- GitHub Actions usa runner estándar en repositorio público, cron al minuto 17
  cada hora; los disparos programados pueden atrasarse. Conserva avances en
  Git con reintentos ante actualizaciones simultáneas de V1. No usa claves
  privadas, solo el token integrado de GitHub limitado a escribir al repositorio.
- No ampliar cuotas ni activar facturación; el workflow usa máximo 12 minutos.

## Pruebas
Desde v2: python3 -m unittest -v
Para una consulta manual: python3 collect_history.py --pages 5
No ejecutar simultáneamente contra la misma carpeta.
Fuentes: https://docs.bitso.com/bitso-api/docs/list-trades y
https://docs.bitso.com/bitso-api/docs/general-concepts.
