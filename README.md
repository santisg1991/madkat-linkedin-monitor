# Monitor de LinkedIn – Madkat Labs

GitHub Actions abre cada mañana (de lunes a viernes, a las 6:05 a. m. de Lima) las búsquedas de LinkedIn de `searches.json` con la sesión del dueño. Las publicaciones nuevas se guardan en `data/linkedin.json` y el estado de la ejecución en `data/status.json`. A las 6:35, el agente comercial de Claude lee esos archivos, pasa las publicaciones a la hoja de oportunidades, registra las que encajan y redacta los correos.

El script solo lee LinkedIn: no da me gusta, no comenta, no envía mensajes ni conecta con nadie. Se detiene apenas LinkedIn pide una verificación.

## Única configuración: la cookie de LinkedIn

1. En Chrome, con la sesión de LinkedIn iniciada, abre linkedin.com, pulsa F12 y ve a **Application → Cookies → https://www.linkedin.com**. Copia el valor de `li_at`.
2. En este repositorio, ve a **Settings → Secrets and variables → Actions → New repository secret**. Pon `LINKEDIN_LI_AT` como nombre y pega ese valor.

La cookie dura unos meses y se invalida si cierras sesión en LinkedIn en ese navegador. Cuando venza, `data/status.json` y el resumen diario del agente lo avisan; repite estos dos pasos.

## Búsquedas

Están en `searches.json`. Cada búsqueda tiene una palabra clave, un enlace de búsqueda de publicaciones de LinkedIn (de la última semana, ordenadas por más recientes) y `activa`. Las publicaciones que contienen alguna palabra de `exclusiones` se descartan.

## Riesgo

LinkedIn prohíbe automatizar cuentas personales y puede pedir verificación, restringir o suspender la cuenta. Los servidores de GitHub usan IP de centro de datos, que LinkedIn detecta con facilidad. Para reducir el riesgo, el monitor hace como máximo 12 búsquedas al día y espera entre una y otra.

## Privacidad

Este repositorio es público. `data/linkedin.json` contiene publicaciones públicas de LinkedIn y `searches.json` muestra qué busca Madkat. Ni la cookie ni datos de la hoja quedan en el repositorio. Las capturas de diagnóstico solo se guardan si el repositorio pasa a ser privado. Si lo vuelves privado, el agente ya no podrá leer los resultados sin una clave de acceso.
