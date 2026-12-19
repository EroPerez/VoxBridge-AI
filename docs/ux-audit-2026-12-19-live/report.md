---
type: ux-audit
date: 2026-12-19
product: VoxBridge AI Studio
journey: Configurar las rutas y preparar la traducción
platform: desktop-web
screens: 6
findings-critical: 0
findings-major: 2
findings-minor: 4
findings-cosmetic: 1
---

# Revisión de Studio en la aplicación abierta

La configuración de llamadas combina Whisper y OPUS-MT con una voz XTTS incompleta. La pantalla de inicio oculta ese dato. Además, Práctica presenta un glosario como voz y la cabecera móvil retrasa el acceso a la sesión. La revisión añade comprobaciones antes del inicio, filtra las voces y reduce la navegación.

## Alcance y método

Recorrido del 19 de diciembre de 2026 en Chrome, con usuarios nuevos y habituales como público. Se examinó la interfaz servida en Linux en tema oscuro y la estructura accesible. Las medidas son alturas del documento en píxeles CSS, antes de los cambios. Se conservan cuatro recortes sin identificadores de dispositivos. Las capturas muestran la instalación del usuario. La versión exacta no estaba visible.

| Vista | 1478 × 847 | 390 × 844 | Evidencia |
|---|---:|---:|---|
| Conversación | 847 | 1773 | live.jpg y narrow.jpg |
| Contenido | — | 1712 | stream.jpg |
| Práctica | 903 | 1214 | Opciones del selector |
| Archivos | 847 | 844 | Etiquetas del formulario |
| Model Studio | 1416 | 2005 | clone.jpg y cuatro etapas, paneles abiertos |
| Hex | 847 | 844 | Instrucción del formulario |
| Configuración | 847 | 844 | Opciones de perfil |

No hubo captura de audio, descarga, grabación, cambio de motores ni autorización. Se restauró la ventana y se confirmó la selección inicial. El cliente móvil WebRTC independiente, la latencia, la inferencia, los diálogos de sesión, la navegación completa con teclado, lectores de pantalla y el contraste del tema claro quedan fuera de esta comprobación en vivo. La revisión del código no certifica fidelidad visual ni conformidad WCAG.

## Hallazgos por pantalla y prioridad

| ID | S | Pantalla y prueba | Impacto y cambio en esta rama | Criterio | Esfuerzo |
|---|---:|---|---|---|---|
| F-07 | 3 | Clonación indica autorización y XTTS pendientes. Conversación ofrece iniciar sin explicar el estado. | Se puede intentar sintetizar con una voz incompleta. Mostrar requisitos, enlazar Síntesis y detener ese intento antes de solicitar permiso. | ERROR-VAGUE · Nielsen 1, 5, 9 | M |
| F-08 | 3 | Práctica incluye glossary.example y Flite en la lista general. | Una selección inválida impide practicar. Mostrar solo proveedores locales configurados para el idioma y explicar requisitos pendientes. | FORM-FRICTION · Shneiderman 5 | M |
| F-09 | 2 | La navegación ocupa 212 px de los 844 y el título se parte. | Cuesta llegar al inicio. Agrupar seis destinos en dos filas y mostrar controles antes de la transcripción en móvil. | OVERLOAD · Fitts, Gestalt de proximidad | S |
| F-11 | 2 | Configuración indica installed.example mientras Clonación muestra XTTS. | Se confunde el perfil base con la combinación efectiva. Mostrar modo y las tres selecciones en orden. | JARGON-LEAK · Nielsen 2, 6 | S |
| F-12 | 2 | Archivos remite a los idiomas de Conversación sin mostrarlos. | Hay que recordarlos. Mostrar dirección y acceso al selector. | FORM-FRICTION · Shneiderman 8 | S |
| F-13 | 2 | Hex dirige a sustituir el perfil entero desde Configuración. | Puede cambiar dos etapas adicionales. Abrir la etapa de transcripción del modo actual. | CTA-AMBIGUITY · Nielsen 3 | S |
| F-10 | 1 | En Conversación se mezclan Español y English. | Unificar la nomenclatura en español en todas las rutas y Práctica. | PATTERN-DRIFT · Nielsen 4 | S |

### Model Studio y conversación

![F-07. Estado de XTTS en Clonación](assets/clone-annotated.png)

La síntesis Piper figura pendiente de prueba, sin verificación de inferencia. El mensaje de consulta de Hex se refiere a otro motor. Ninguno prueba la causa de un fallo de audio en una sesión anterior.

![F-10. Idiomas de la conversación](assets/live-annotated.png)

### Ventana estrecha y audio de una aplicación

![F-09. Navegación anterior](assets/narrow-annotated.png)

![P-02. Explicación del audio de la aplicación](assets/stream-annotated.png)

## Recorrido y acciones

En el primer uso, la motivación para iniciar es alta y el botón está disponible, pero faltan señales sobre requisitos previos (Fogg). Para el uso diario importa conservar cada combinación por modo y evitar cambios involuntarios. La estructura de la referencia se conserva con navegación lateral, rutas en paralelo y transcripción separada en escritorio. La vista estrecha prioriza control de sesión y mantiene seis destinos visibles.

1. Resolver F-07 y F-08 antes de las pruebas con audio. Verificar XTTS sin consentimiento, solo subtítulos, Piper y Flite en inglés.
2. Revisar F-09 y F-11 a F-13 con ambos temas, incluidos 390 × 844 y 1366 × 768. Comprobar que no se pierde el modo al abrir Síntesis.
3. Confirmar F-10 en los selectores y el resumen antes de autorizar.

**Conservar** P-01, las tarjetas de modo con marca además del color (Nielsen 1, WCAG 1.4.1), y P-02, la explicación sobre el micrófono en contenido (Norman, visibilidad).

## Cobertura y fuentes

| Marco | Aplicación |
|---|---|
| Nielsen y Shneiderman | F-07, F-08, F-10 a F-13 |
| Gerhardt-Powals y Bastien & Scapin | Carga de memoria F-11 y F-12 |
| Fitts, Gestalt y Fogg | F-07 y F-09 |
| Norman y Tognazzini | F-07, F-13, P-02 |
| WCAG 2.1 y diseño de contenidos | P-01, F-10, F-11. Sin medición exhaustiva |
| Cialdini | No se observó presión para autorizar en las vistas evaluadas |

[Guía de evaluación](https://github.com/EliaAlberti/ux-audit-skill/blob/main/SKILL.md) · [Informe anterior](../ux-audit-2026-12-19-voxbridge/report.md) · [Pruebas de navegador](../../scripts/studio_browser_smoke.py)
