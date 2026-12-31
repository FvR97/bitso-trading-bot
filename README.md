# Bot de paper trading — BTC/MXN

Proyecto de aprendizaje. El capital de $200 MXN es **virtual**. El programa no dispone de claves API, no consulta el saldo de Bitso, no envía órdenes, no realiza retiros y no puede operar dinero real. Solo utiliza una consulta pública GET a la API de Bitso. No es asesoría financiera ni una estrategia validada.

## Cómo funciona

| Parámetro | Valor |
|---|---|
| Mercado | btc_mxn |
| Capital inicial virtual | $200 MXN |
| Presupuesto total máximo de compra (incluye comisión) | $100 MXN |
| Reserva mínima | $100 MXN |
| Posiciones simultáneas | 1 |
| Comisión estimada por lado | 0.78% |
| Compra / venta virtual | Ask / bid publicados |
| Objetivo bruto | +8% sobre precio de entrada |
| Stop bruto | -3% sobre precio de entrada |
| Frecuencia programada | Cada 15 minutos |
| Prueba | 7 días naturales desde la primera ejecución |
| Calentamiento | Aproximadamente 24 horas |

La entrada se evalúa cuando hay muestras suficientes y regulares: el último precio supera el máximo de las cuatro horas anteriores por 0.1%, la media muestreada de cuatro horas supera la de 24 horas y el spread no excede 0.5%. No se calculan velas oficiales ni RSI; son puntos muestreados. No se abre una posición cuando faltan datos, hay huecos mayores a 45 minutos, tras una pérdida que deje menos de $199.99 virtuales o durante las últimas 48 h de la prueba. Una posición puede cerrarse antes de dos días por el stop/objetivo. Al final de la prueba, se liquida virtualmente con la primera cotización válida disponible. Con $100 de presupuesto y tarifa 0.78%, objetivo +8% equivale aproximadamente a +$6.33 netos y stop -3% a -$4.50, suponiendo ejecución exacta; el precio observado puede ser peor y esos valores no incluyen impuestos. Se incorpora el spread al usar ask y bid, pero no liquidez, deslizamiento adicional ni mínimos reales de Bitso. No hay apalancamiento. La estrategia y estos umbrales son experimentales.

## Opción nube sin costo: GitHub Actions

El uso de runners estándar hospedados de GitHub es gratuito en repositorios públicos. **Todo el repositorio, los registros y los resultados serán públicos.** Usa solo cifras virtuales; nunca publiques información personal, credenciales o datos de tu cuenta. Los repositorios privados tienen cuotas de minutos y pueden generar cargos: no son la opción recomendada para esta configuración sin costos. Las políticas y disponibilidad pueden cambiar.

1. Entra en https://github.com y crea una cuenta, si hace falta.
2. Crea un repositorio **público**, por ejemplo `btc-paper-trading`.
3. Descomprime este paquete en tu computadora. Copia al repositorio el contenido de la carpeta, incluyendo `.github/workflows/paper.yml` (carpeta oculta). No subas el ZIP como único archivo. Puedes usar GitHub Desktop, Git o crear cada archivo en la web, usando el nombre completo de la ruta del workflow.
4. Verifica que el workflow está en la rama predeterminada (por ejemplo main). Abre la pestaña Actions del repositorio; habilita Actions si se solicita.
5. En Settings > Actions > General verifica que se permiten workflows y que el token del repositorio puede escribir contenido (si la política lo permite). El workflow solicita `contents: write` únicamente para guardar la bitácora en la rama predeterminada. La protección de rama no debe bloquear ese commit; si lo bloquea, revisa los permisos, no elimines protecciones de otros repositorios.
6. En Actions > Paper trading BTC MXN > Run workflow, ejecuta manualmente una primera vez. Verifica que las pruebas y la consulta concluyen y aparecen los archivos en `datos/`. Si no aparece Run workflow, verifica que el archivo YAML está en la rama predeterminada.
7. A partir de entonces, el workflow está programado a los minutos 07, 22, 37 y 52 de cada hora UTC. No necesita que tu teléfono o PC estén encendidos.
8. Abre `datos/resumen.md` para ver el último saldo, resultado, cotización y decisión; en Actions puedes ver los errores y el resumen de cada ejecución. Descarga los CSV con la bitácora. El programa deja de simular luego de siete días; deshabilita el workflow en Actions > Paper trading BTC MXN > menú > Disable workflow al terminar para evitar ejecuciones innecesarias. Para pausar antes, haz lo mismo.
9. Si la primera consulta falla, revisa el mensaje de error y vuelve a ejecutar cuando el servicio esté disponible. Si GitHub recibe datos retrasados o pierde ejecuciones, no se rellenan muestras inventadas. Si la persistencia falla, el workflow marca error.

GitHub puede retrasar u omitir ejecuciones; no constituye un bot continuo ni un monitor en tiempo real. El repositorio público no genera costo por runners estándar según la documentación consultada, pero los términos pueden cambiar. No se ha creado ni desplegado un repositorio desde este chat. No se incluyen notificaciones externas automáticas; el resumen de Actions y estos CSV son los canales de seguimiento. Tus alertas de ChatGPT siguen siendo independientes.

## Opción local (Python 3.10 o superior)

No necesitas instalar dependencias.

```bash
python3 -m unittest -v
python3 paper_bot.py
```

El segundo comando consulta la API y ejecuta una sola revisión. Repite manualmente para probar la persistencia o usa un programador local cada 15 minutos (no ejecutes procesos simultáneos sobre el mismo directorio). Para usar un directorio separado: `python3 paper_bot.py --data datos_prueba`. No reutilices ni edites el estado en ejecución. Si quieres reiniciar, desactiva primero la programación, guarda una copia del directorio de datos y usa uno nuevo.

## Archivos

- `paper_bot.py`: motor de simulación.
- `test_paper_bot.py`: pruebas deterministas con datos ficticios.
- `.github/workflows/paper.yml`: automatización en GitHub.
- `datos/estado.json`: estado persistente (fuente de verdad).
- `datos/cotizaciones.csv`: historial de muestras públicas.
- `datos/operaciones.csv`: entradas y salidas virtuales, BTC, comisiones, flujo de efectivo y resultado realizado.
- `datos/resumen.md`: saldo, patrimonio estimado y resultado total.

Las últimas cuatro se generan al ejecutar; no se incluyen datos de mercado inventados en el paquete.

## Fuentes oficiales

- API pública: https://docs.bitso.com/bitso-api/docs/ticker
- URL de producción: https://docs.bitso.com/bitso-api/docs/set-up-your-testing-environment
- Comisiones: https://bitso.com/mx/fees (verificar antes de interpretar resultados).
- Programación: https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows
- Costos: https://docs.github.com/en/billing/concepts/product-billing/github-actions

Evaluar el bot tras siete días: rendimiento neto, número de operaciones, pérdidas, comisiones, datos faltantes y estabilidad. Una semana no demuestra que una estrategia sea rentable a largo plazo.

**Verificación de entrega:** las 9 pruebas unitarias pasaron; el intento de consulta pública real devolvió HTTP 403 en el entorno de desarrollo. Debes verificar la primera consulta desde GitHub Actions. No se ha confirmado que Bitso acepte peticiones desde ese alojamiento.
