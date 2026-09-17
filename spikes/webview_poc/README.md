# POC Fase A — Class Assistant sobre vista web (pywebview)

Prueba de concepto para **validar en Windows** las tres premisas del plan antes de migrar
la app real. Es una **compuerta go / no-go**: si algo aquí falla, lo sabemos barato y
ajustamos el rumbo sin haber reescrito la app.

No toca `class_assistant/`. Todo vive bajo `spikes/` y no importa nada de la app.

## Qué valida

1. **Swipe (la premisa central).** Que el teclado táctil de Windows entregue palabras
   escritas por **deslizamiento** a un campo de texto web. Esto es lo que Qt 5 / IMM32 no
   permite hoy y por lo que se planteó todo el cambio. WebView2 usa TSF, que sí lo soporta.
2. **Ventana.** Que una ventana **sin marco, translúcida y siempre al frente** se vea
   aceptable y se pueda **arrastrar** (WebView2 no soporta `-webkit-app-region`; el arrastre
   se hace con el truco nativo Win32 `WM_NCLBUTTONDOWN`).
3. **Privacidad al presentar.** Que `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`
   **oculte la ventana en la transmisión** al compartir pantalla, dejándola **visible
   localmente**. Este es el caso de uso legítimo: consultar datos mientras presentas sin
   que el otro lado lo vea.

## Requisitos

- Windows 10 **2004+** (build 19041) o Windows 11.
- Runtime de WebView2 (viene con Windows 11 y Edge; si falta, instálalo desde Microsoft).
- Dependencias (idealmente en un entorno aparte, no el de la app):

```powershell
pip install "pywebview[edgechromium]" pywin32
```

## Ejecutar

```powershell
python spikes/webview_poc/app.py
```

## Cómo probar (checklist)

- [ ] **Swipe:** abre el teclado táctil de Windows (icono en la barra o Win + tecla).
      En el campo de una línea y en el multilínea, escribe una palabra **deslizando** el
      dedo/puntero sobre las teclas sin levantar. La palabra debe aparecer en el campo y en
      "Recibido por Python". **Si el swipe entra aquí, la premisa del plan queda confirmada.**
- [ ] **Ventana:** confirma que se ve translúcida con esquinas redondeadas, que queda
      siempre al frente y que **arrastra** desde la barra superior.
- [ ] **Exclusión de captura:** activa "Ocultar al compartir pantalla". Inicia una
      compartición **real** (comparte esta ventana o el escritorio en Zoom / Meet, o grábala
      en OBS). Debes **seguir viéndola tú**, pero **no debe aparecer** en lo que ve el otro
      lado / la grabación. Desactívala y confirma que reaparece.

## Qué reportar

Anota, para cada punto: **funciona / funciona con matices / no funciona**, y en Windows 10
la versión (por `WDA_EXCLUDEFROMCAPTURE` requiere 2004+). Con eso decidimos si seguimos con
las Fases B–F del plan tal cual o si ajustamos (por ejemplo, graduar el shell de pywebview a
Tauri si la translucidez diera problemas).

## Notas / posibles matices a observar

- **Translucidez:** `transparent=True` en el backend EdgeChromium de pywebview puede variar
  entre versiones. Si vieras artefactos o un fondo opaco, no es bloqueante: el plan
  contempla graduar el shell a Tauri más adelante sin tocar el motor ni la UI web.
- **Exclusión de captura:** afecta a la ruta estándar de captura de escritorio/ventana (la
  que usan Zoom, Meet, OBS, etc.). No pretende evadir software de proctoring, que opera de
  otras formas; ese uso queda explícitamente fuera del alcance del plan.
