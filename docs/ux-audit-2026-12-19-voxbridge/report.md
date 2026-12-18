---
type: ux-audit
date: 2026-12-19
product: VoxBridge AI
journey: Configurar, autorizar e iniciar una traducción
platform: desktop-web
screens: 3
findings-critical: 0
findings-major: 2
findings-minor: 4
findings-cosmetic: 0
---

# Auditoría UX de VoxBridge AI

## Resumen ejecutivo

Las capturas anteriores a Model Studio muestran dos obstáculos principales. El permiso no identifica qué se va a capturar y el diagnóstico no aclara por qué aún no aparece una traducción. El PR #34 ya introdujo tarjetas de audio, consentimiento integrado y eventos estructurados. Esta revisión añade indicaciones de señal, nombres de motores en el consentimiento y nombres de dispositivo legibles cuando el sistema solo proporciona identificadores técnicos. La conformidad visual de la versión actual queda pendiente de nuevas capturas.

## Alcance y método

Recorrido de escritorio para usuarios nuevos y habituales. El objetivo es que cada participante reciba el idioma previsto y que la persona que inicia la sesión entienda qué está autorizando. Se revisó cada imagen en orden de uso, se aplicaron los marcos indicados abajo, se comprobaron los patrones recurrentes y se agruparon los problemas repetidos. Las severidades estiman impacto y recurrencia, sin datos de abandono ni pruebas con usuarios.

| Paso | Evidencia histórica | Acción |
|---|---|---|
| 1 | [Audio](assets/01-audio.png) | Elegir equipos |
| 2 | [Consentimiento](assets/02-permiso.png) | Autorizar la captura |
| 3 | [Diagnóstico](assets/03-estado.png) | Comprobar si se traduce |

Las copias de trabajo ocultan identificadores y recortan el exterior del diálogo. Los archivos principales y anotados están en assets. Las posiciones de las etiquetas se ajustaron para no tapar el contenido. Las imágenes de diseño de Studio y del móvil son referencias, no evidencia de funcionamiento. Sin capturas actuales de móvil ni de Model Studio, su revisión técnica se presenta aparte. Las imágenes estáticas no permiten evaluar foco, teclado, lector de pantalla, animaciones, latencia, zoom ni reflujo. El contraste requiere medición.

## Hallazgos por prioridad en las capturas históricas

| ID | Nivel | Paso | Patrón | Hallazgo | Criterio |
|---|---|---|---|---|---|
| F-01 | 3 | 3 | STATE-GAP | Captura activa sin explicación de la falta de resultados | Nielsen #1, #9 |
| F-02 | 3 | 2 | TRUST-GAP | Autorización sin resumen de las entradas ni el destino | Nielsen #5, B&S Control explícito |
| F-03 | 2 | 1 | JARGON-LEAK | Nombres internos de equipos | Nielsen #2, #6 |
| F-04 | 2 | 1 | OVERLOAD | Calibración visible con cancelación sin marcar | G-P #8 |
| F-05 | 2 | 2 | CTA-AMBIGUITY | Aceptar no anticipa el inicio | Content #3 |
| F-06 | 2 | 3 | RECALL-TAX | Instrucciones de terminal e identificadores sin guía | Shneiderman #8, Content #2 |

## Pantallas

### 1. Dispositivos

![Audio anotado](assets/01-audio-annotated.png)

**F-03 · S2 · JARGON-LEAK · Nielsen #2 y #6.** El micrófono empieza por alsa_input y los auriculares por bluez_output. Reconocer el equipo obliga a interpretar nombres del sistema. Mostrar descripción humana, tipo y número si hay duplicados. Conservar el valor técnico para el enrutamiento. Esfuerzo S.

**F-04 · S2 · OVERLOAD · G-P #8, Gestalt proximidad.** La opción de eco está desmarcada y se ve un retardo de 60 ms entre ambas elecciones de audio. Puede parecer un paso obligatorio. Mostrarlo solo al activar la cancelación. Esfuerzo S. Ya implementado en la base.

### 2. Autorización

![Autorización anotada](assets/02-permiso-annotated.png)

**F-02 · S3 · TRUST-GAP · Nielsen #5 y #6, B&S Control explícito.** La pregunta menciona dispositivos seleccionados sin enumerarlos ni decir dónde se procesa la voz. Obliga a recordar las rutas antes de autorizar. Resumir equipos, idiomas y procesamiento local o externo por etapa. Esfuerzo M. El diálogo de la base ya enumera las rutas. Este PR aclara los motores y el destino.

**F-05 · S2 · CTA-AMBIGUITY · Content #3, Norman señalización.** El botón Aceptar no indica si comenzará la captura. Usar Autorizar e iniciar y mantener Cancelar. Esfuerzo S. Ya implementado en la base.

### 3. Actividad

![Diagnóstico anotado](assets/03-estado-annotated.png)

**F-01 · S3 · STATE-GAP · Nielsen #1 y #9, Shneiderman #3.** Aparecen ACTIVE y Sin mediciones de inferencia juntos. No se distingue entre ausencia de señal y espera de voz. Mostrar el estado junto a los subtítulos y sugerir revisar la ruta si no llega señal. Esfuerzo M. Esta revisión añade el aviso y condiciona EN VIVO al estado activo.

**F-06 · S2 · RECALL-TAX · Shneiderman #8, Content #2.** Se ven Ctrl+C y dos cadenas técnicas en inglés. Pasar de ellas a otra aplicación exige recordar qué corresponde al altavoz o al micrófono. Mantener las rutas seleccionables bajo sus etiquetas y separar los eventos técnicos de las instrucciones. Esfuerzo S. Ya separado en la base.

## Recorrido y puntos fuertes

En audio, la recomendación de auriculares ayuda, pero los códigos elevan el esfuerzo mental. En el permiso, el aviso llega en el momento oportuno y falta la información para decidir. En el último paso, la motivación es ver texto traducido, la capacidad depende de identificar si entra audio y el aviso más útil es una acción concreta al faltar señal (Fogg B=MAP). El final más frustrante sería ver actividad sin traducción (Peak-End). El cambio de español a mensajes de consola rompe la continuidad (PATTERN-DRIFT). No se observan indicios de presión comercial ni patrones engañosos en las tres imágenes.

- P-01. En audio, el consejo de usar auriculares está junto a la elección de equipo (Nielsen #10).
- P-02. El permiso muestra una salida explícita para cancelar (Nielsen #3).
- P-03. El diagnóstico diferencia los nombres de micrófono y altavoz (G-P #6).

## Revisión de código y correspondencia con el diseño

Base revisada en 0885cd6. Estos cambios no se contabilizan como evidencia de pantalla.

| Área | Ajuste y criterio de comprobación |
|---|---|
| Conversación | Cabecera y onda ampliadas a partir de 1200 × 880, versión compacta en portátil. Comprobar a 1440 × 900 y 1366 × 768 que el inicio quede visible. Mostrar el modo multimedia sin anunciar bidireccionalidad. |
| Model Studio y configuración | Tarjeta activa primero, marca de selección, nombres comprensibles y aviso antes de cambiar el perfil completo. Mantener las tres etapas independientes. No ofrecer motores sin adaptador. |
| Diálogo, archivos y privacidad | El resumen usa nombres de motor y destino en cada etapa, también en el permiso externo de archivos. Comprobar cancelación y mensajes con el diálogo desplazado. |
| Texto y diagnósticos | Corregir texto claro heredado sobre fondo claro. Medir el original y el registro en la prueba de Chromium. Revisar además estados de espera y aviso. |
| Práctica y Hex | Comparten navegación, botones y tema. Queda por revisar visualmente la entrada de rutas, el audio generado y los errores sin Hex. |
| Móvil web | Mantener marca, onda, panel de sala y dos idiomas. Etiquetas persistentes, errores por campo, objetivos táctiles y reducción de espacio vertical. Conservar el consentimiento aunque la referencia gráfica no lo muestre. No se evaluaron contenedores nativos en dispositivo. |

## Prioridad y verificación

1. Confirmar F-01 y F-02 con micrófono silenciado, audio de sistema y procesamiento híbrido antes de publicar.
2. Probar F-03 con dos dispositivos del mismo nombre y comprobar F-04 a F-06 tras cambiar de idioma y tema.
3. Comparar capturas claras y oscuras con el diseño. Probar también 320, 390 y 430 px en móvil. No se certifica equivalencia píxel a píxel.

Con las dependencias de navegador, FFmpeg y Chromium de Playwright instalados, ejecutar desde la raíz en un entorno de prueba sin datos privados.

~~~sh
python scripts/studio_browser_smoke.py --screenshots /tmp/vox-studio
python scripts/mobile_browser_smoke.py --screenshots /tmp/vox-mobile
~~~

El servidor y la interfaz son los reales. Las entradas de audio y los eventos de escritorio son sintéticos. La prueba móvil usa dos participantes de prueba. En el entorno de revisión faltó el ejecutable de Chromium, por lo que estos dos comandos no generaron nuevas imágenes.

## Cobertura de marcos

| Marco | Aplicación |
|---|---|
| Nielsen | F-01, F-02, F-03, P-01, P-02 |
| Shneiderman | F-01, F-06 |
| Gerhardt-Powals | F-04, P-03 |
| Bastien y Scapin | F-02, F-03 |
| Miller, Jakob y Peak-End | F-02, F-06, F-01 |
| Hick y Fitts | Sin evidencia suficiente de exceso de opciones o tamaño físico |
| Fogg | Recorrido completo |
| Cialdini | Sin indicios de manipulación |
| Gestalt y Norman | F-04, F-05 |
| Tognazzini | F-01, F-03, legibilidad y anticipación |
| WCAG 2.1 | 2.4.6 y 3.3.2 en F-02 y F-05 como guía. 1.4.3 pendiente de medición |
| Contenido | F-03, F-05, F-06 |

## Referencias

[Guía de Elia Alberti](https://github.com/EliaAlberti/ux-audit-skill/blob/main/SKILL.md) · [Nielsen](https://www.nngroup.com/articles/ten-usability-heuristics/) · [Shneiderman](https://www.cs.umd.edu/users/ben/goldenrules.html) · Gerhardt-Powals, IJHCI 1996 · Bastien y Scapin, INRIA RT-0156 · [Leyes UX](https://lawsofux.com/) · [Fogg](https://behaviormodel.org/) · [Cialdini](https://www.influenceatwork.com/) · [Norman](https://jnd.org/) · [Tognazzini](https://asktog.com/atc/principles-of-interaction-design/) · [WCAG](https://www.w3.org/WAI/WCAG21/quickref/) · [Contenido](https://contentdesign.london/).
