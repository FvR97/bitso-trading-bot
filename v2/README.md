# V2 — Laboratorio BTC/MXN (sin dinero real)

Este módulo independiente no cambia el motor ni la programación V1. No usa claves, saldo privado ni órdenes reales. Compara ruptura de resistencia de 24 h con volumen, rebote en soporte con RSI 14 y cruce EMA 20/50 con filtro EMA 200, tres combinaciones fijas de objetivo/stop por estrategia. Velas de 1 hora de Bitso BTC/MXN (OHLCV), fuente histórica ajena a Bitso: CryptoDataDownload. No se sustituyen datos de BTC/USD ni precios agregados. Se requiere 365 días consecutivos + 200 velas para calentar indicadores. Por defecto usa última hora cerrada del proveedor (hasta 7 días de retraso); fechas exactas se guardan. Si el proveedor no permite descarga o faltan datos, falla sin inventar resultados. También admite CSV horario del mismo mercado suministrado por el usuario; su procedencia debe verificarse.

## Ejecutar
Desde el repositorio:
```sh
cd v2
python3 -m unittest -v
python3 backtest.py
# Alternativa con archivo histórico autorizado:
python3 backtest.py --csv Bitso_BTCMXN_1h.csv --end 2026-12-31T00:00:00Z
```
Sin dependencias externas. Salidas en resultados_v2: resumen.md, comparativa.csv y resultados.json con operaciones, curva de capital, fechas y hash del CSV. La descarga es pública y no implica pagar tarifas de API. No se guarda el CSV original en el repositorio; solo datos derivados. La disponibilidad y cobertura del proveedor no están garantizadas.

## Método
- $200 virtuales por cada prueba independiente; una posición; máximo $100 por operación incluida comisión, reserva $100, sin apalancamiento. A diferencia de V1 **no pausa por la primera pérdida**: reduce la siguiente posición según efectivo disponible, con mínimo virtual $10 (no verifica mínimo real de Bitso). Esto es exclusivamente una hipótesis para comparar estrategias.
- Compra al siguiente precio de apertura después de señal de cierre. Comisión simulada 0.78% por lado, fricción adicional 0.15% por lado; calcula sensibilidad con doble fricción. Stop prioritario si ambos umbrales se tocan en la misma vela, gaps de stop al precio de apertura; salida por plazo hasta 7 días o cierre del periodo. Stop/objetivo pueden cerrar antes de 2 días. No modela liquidez ni ticks exactos.
- Primer 70% entrenamiento; final 30% fuera de muestra, capital reiniciado; selección fija por resultado neto penalizado por drawdown SOLO en entrenamiento, mínimo 10 operaciones y beneficio positivo. Si no cumple, no hay candidato. Validación y estrés positivos y mínimo 10 operaciones son filtros preliminares, no prueba de rentabilidad. No volver a optimizar mirando la validación: hacerlo invalidaría el periodo.
- Métricas: ganancia neta MXN, retorno %, frecuencia, aciertos, comisiones, drawdown sobre cierres horarios (no peor pérdida intravela), profit factor. Cierre virtual forzado al final de cada periodo. No impuestos.
- Fase siguiente: validar un candidato en un nuevo periodo de paper trading de al menos 30 días y evaluar riesgo, costes y estabilidad sin activar órdenes reales.

Fuentes: https://www.cryptodatadownload.com/data/bitso/ y https://docs.bitso.com/bitso-api/docs/api-overview .

## GitHub Actions
Copia los archivos de esta carpeta a `v2/` y el archivo `.github/workflows/backtest-v2.yml` a la ruta homónima en la rama main. No reemplaces `.github/workflows/paper.yml` (V1). En Actions > Backtest BTC MXN V2 > Run workflow inicia una ejecución manual. El workflow solo lee el repositorio, descarga datos públicos y permite descargar resultados como artefacto con retención de 7 días; no crea commits ni modifica V1. La fuente histórica puede no estar accesible o completa: el workflow fallará claramente en ese caso.
