---
name: VoxBridge Studio
description: Local-first speech interpretation control panel — dark-first instrument console with light theme.
colors:
  neutral-bg: "#0b101c"
  neutral-panel: "#131c2c"
  neutral-line: "#263247"
  text: "#eff4ff"
  muted: "#9baac0"
  signal-blue: "#6c9dff"
  signal-blue-deep: "#3b6ae0"
  local-green: "#57d9a6"
  focus-violet: "#b7a3ff"
  neutral-bg-light: "#f2f5fb"
  neutral-panel-light: "#ffffff"
  neutral-line-light: "#cdd8ea"
  text-light: "#14243d"
  muted-light: "#52647e"
  signal-blue-light: "#245bc1"
  local-green-light: "#087550"
typography:
  display:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "30px"
    fontWeight: 740
    lineHeight: 1.15
    letterSpacing: "-1.1px"
  metric:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "32px"
    fontFeature: "tabular-nums"
  hero:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "25px"
    fontWeight: 700
    letterSpacing: "-0.7px"
  mobileTitle:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "23px"
    fontWeight: 700
  brand:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "21px"
    fontWeight: 640
    letterSpacing: "-0.5px"
  title:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 700
    letterSpacing: "-0.3px"
  body:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "13px"
    lineHeight: 1.5
  caption:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "12px"
    lineHeight: 1.5
  label:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "11px"
    fontWeight: 700
    letterSpacing: "0.7px"
rounded:
  stripe: "2px"
  tag: "6px"
  input: "7px"
  button: "8px"
  inner: "9px"
  route: "10px"
  field: "11px"
  panel: "12px"
  card: "13px"
  dialog: "20px"
  pill: "30px"
spacing:
  xs: "5px"
  sm: "9px"
  md: "14px"
  lg: "26px"
components:
  button-primary:
    backgroundColor: "{colors.signal-blue-deep}"
    textColor: "#ffffff"
    rounded: "{rounded.button}"
    padding: "12px 15px"
  button-primary-hover:
    backgroundColor: "#2f57c9"
  button-secondary:
    backgroundColor: "#1c293d"
    textColor: "#b9c9e2"
    rounded: "{rounded.button}"
    padding: "8px 11px"
  button-danger:
    backgroundColor: "#3a232f"
    textColor: "#ffb5c3"
    rounded: "{rounded.button}"
    padding: "12px 15px"
  card:
    backgroundColor: "{colors.neutral-panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.card}"
    padding: "14px 16px"
  input:
    backgroundColor: "#0d1523"
    textColor: "{colors.text}"
    rounded: "{rounded.input}"
    padding: "10px 9px"
  status-pill:
    backgroundColor: "#172332"
    textColor: "{colors.text}"
    rounded: "{rounded.pill}"
    padding: "8px 13px"
  nav-item-active:
    backgroundColor: "#1a2740"
    textColor: "#d7e4ff"
    rounded: "{rounded.button}"
    padding: "9px 10px"
---

# Design System: VoxBridge Studio

## Overview

**Creative North Star: "La Cabina de Intérprete"**

Como los auriculares de un intérprete en vivo: la señal siempre es visible, el control es sobrio, y nada decorativo compite con la conversación. Studio es una cabina instrumental — paneles que informan, no que venden; acentos que señalan, no que adornan. La densidad viene de las métricas y los estados, nunca del ornamento.

El sistema es *quieto y tipográfico* por decisión explícita de esta iteración: peso y espacio hacen el trabajo que antes hacía el gradiente. La identidad (marca con su mark degradado, verde local, azul de señal) se preserva; el ruido se retira. Dos temas — oscuro por defecto (color-scheme: dark) y claro persistido — son primera clase: las superficies, hairlines, acentos y estados son tokens con par oscuro/claro; los tintes de un solo uso de componentes viven como literales locales documentados, nunca como colores funcionales nuevos.

**Key Characteristics:**
- Estructura por hairlines (1px) y superficies tonales; sombras solo para capas flotantes.
- Verde = lo que se queda en tu máquina (privacidad, OK, motor local). Azul = señal e interacción. Nunca color solo como estado: icono + texto.
- Piso de accesibilidad duro: texto funcional ≥11px, cuerpo ≥12px, contraste ≥4.5:1 (WCAG AA), focus rings visibles de 2px.

## Colors

Una paleta de dos acentos sobre neutros azul-noche: el azul de señal conduce la interacción y la conexión; el verde esmeralda reserva lo local y lo privado.

### Primary
- **Azul de señal** (#6c9dff, light #245bc1): barra activa del nav, links, foco suave, acentos de énfasis. Es el "señal" del cabina.
- **Azul profundo** (#3b6ae0, hover #2f57c9): solo el CTA primario (`.primary`). Único botón con sombra de elevación.

### Secondary
- **Verde esmeralda** (#57d9a6, light #087550): reservado a lo local/privado — punto "online", ícono de la tarjeta de privacidad, check de modo activo, "Motor privado". Si algo es verde, se quedó en tu máquina.
- **Violeta** (#b7a3ff, light #6643bd): acento tertiary del hero/gradientes de marca; uso esporádico, no funcional.

### Neutral
- **Fondo** (#0b101c, light #f2f5fb) → **panel** (#131c2c, light #ffffff) → **input** (#0d1523): la escalera tonal es la jerarquía; cada superficie subida es un nivel de intimidad.
- **Línea** (#263247, light #cdd8ea): hairline universal de bordes y separadores.
- **Texto** (#eff4ff, light #14243d) y **muted** (#9baac0, light #52647e): muted es para apoyo, nunca para datos que el usuario debe leer.

### Named Rules

**La Regla del Hairline.** La estructura en reposo son bordes de 1px y saltos tonales de superficie; una sombra fuera de página (`<dialog>`), popover de picker y el CTA primario es una violación del sistema.

**La Regla del Verde Local.** El verde solo señala lo que permanece local o está en orden. Un estado nunca se comunica solo con color: siempre punto/ícono + texto (contrato probado en `tests/test_ui_accessibility.py`).

## Typography

**Fuente:** `"Segoe UI", system-ui, sans-serif` a base 14px. Una sola familia para todo; la jerarquía se construye con peso, tamaño y tracking, sin display faces.

### Hierarchy
- **Display** (30px, 740, 1.15, -1.1px): el `h1` de página. Un display por vista.
- **Brand** (21px, 640, -0.5px): la marca en sidebar; en móvil 20px. El caption "STUDIO" va en 11px/600 con tracking 2.4px, gris calmado.
- **Title** (16px, 700, -0.3px): encabezados de tarjeta (`.card h3`).
- **Body** (13px, 1.5): párrafos y controles grandes; el cuerpo de apoyo baja a 12px.
- **Label** (11px, 700, +0.7px): tags, chips de nivel, timestamps. 11px es el piso funcional absoluto; 12px es el piso de cuerpo.

Los números de métricas y timer usan `font-variant-numeric: tabular-nums`.

## Layout

Shell de sidebar fija + contenido. El sidebar mide 236px (200px ≤1100px) y se vuelve bloque estático ≤760px; `main` se centra con `max-width: 1450px` y padding 22/26px. El contenido de trabajo vive en una grilla de dos columnas (1.08fr / 1fr) que colapsa a una ≤760px.

Breakpoints observados: **1100px** (sidebar estrecha, rutas apiladas), **760px** (mobile: nav en grilla 2×N, sidebar estático), **480px** (diálogo de consentimiento compacto), **380px** (rutas apiladas, hero en wrap).

Ritmo de espaciado: unidad base 14px (`--space`); huecos de tarjeta 12px, padding de tarjeta 14px 16px, sidebar 26px 17px. En móvil el padding baja a 16–18px y los huecos a 5–10px.

## Elevation & Depth

Plano con capas tonales: la profundidad se lee por superficie (--bg → --panel → input) más hairlines, nunca por sombras ambientales. La elevación es un evento, no un estilo.

### Shadow Vocabulary
- `0 3px 11px #4e77e12c` — lift azul del CTA primario únicamente (`.primary`).
- `0 12px 30px #03070dcc` — popover de opciones de dispositivo (`.device-options`).
- `0 24px 90px #050914ad` — diálogo de consentimiento (`.consent-dialog`).
- `inset 2px 0 0 #6c9dff` (light `#2859c4`) — la barra de acento del nav activo; es señal, no sombra.
- `inset 0 0 0 1px …` / `0 0 0 2px #7295ff33` — anillos de foco/selección en placepickers y checkboxes.

## Shapes

Radios en escala de uso, no de escala decorativa: tags 6px → inputs 7px → botones 8px → rutas 10px → campos 11px → paneles 12px → tarjetas 13px → diálogos 20px → pills 30px. Todo lo de estado (status pill, tags de nivel, chips) es redondeado generoso (pill o ≥20px); todo lo de estructura (tarjetas, tarjetas de modo) usa la escala media. Iconos en contenedores de 33–44px con radio 9–13px.

**Capas de implementación.** El CSS materializa el sistema en cuatro capas: colores semánticos (`--sunken`, `--field`, `--line-strong`, `--focus`, `--warn`…), tamaños de texto (`--fs-label/caption/body/mobile-title`), radios (`--r-tag` … `--r-pill`) y una **escala de iconos** (`--icon-sm/md/lg` = 15/20/22 px) para glifos, que no pertenece a la rampa de texto y no se le ajusta. Tras el snap-to-scale, toda talla de texto vive en la rampa o en `--fs-mobile-title` (23 px, títulos móviles); los overrides responsivos se ajustan al peldaño más próximo en vez de inventar tallas intermedias. Los valores de un solo uso (tintes por componente, sombras con alfa, tinte cálido de consentimiento) viven como literales locales a propósito: tokenizarlos inflaría el sistema sin reuso real.

## Components

- **Botones.** Tres familias: primario (azul profundo, texto blanco, lift azul, hover #2f57c9), secundario/icono (#1c293d sobre #34445d, hover #2b3b55) y peligro (burdeos #3a232f, texto #ffb5c3, hover #552c3c; incluye `<kbd>` para el atajo Esc). Focus global: `outline: 2px solid #8cb4ff` con `outline-offset: 3px`. **Prioriza botones de icono con tooltip** (`.icon-btn` cuadrado 38px, SVG de trazo 1.8px, `title` + `aria-label` descriptivos) para acciones auxiliares, de fila o repetidas; reserva el botón con texto para la acción principal de cada tarjeta. El tooltip siempre nombra la acción y su objeto ("Eliminar reunión #3", nunca solo "Eliminar").
- **Tarjetas (`.card`).** Panel sobre hairline; encabezado con título 16px + descripción 12px; padding 14px 16px. Las tarjetas internas (`.route`) bajan un tono de superficie (#0e1726) con radio 10px.
- **Navegación.** Item en reposo: gris #93a3ba, peso 500, íconos 15px al 85 %. Activo: relleno tranquilo #1a2740 + barra inset de 2px a la izquierda en azul de señal — nunca caja con borde saturado. Light theme espeja la barra con #2859c4.
- **Inputs y selects.** Superficie hundida (#0d1523), hairline #324158, radio 7px, padding 10px 9px, placeholder #7b8da9. Placeholders de dispositivo (`.device-trigger`, radio 12px) son botones con chevron rotatorio y popover propio.
- **Placeholders de modo (`.mode-card`).** Botón de selección con ícono 40px en contenedor #20375a, copy fuerte + descripción, y check circular; estado `aria-pressed=true`: fondo #1b3054, borde #517fdb y check verde esmeralda.
- **Tarjeta de privacidad (`.privacy`).** Firma de la cabina: grid de dos filas — ícono verde 16px + título en fila 1, promesa "Sin grabación automática" a ancho completo en fila 2 (siempre una línea). Panel neutro, hairline, sin tinte.
- **Tarjetas de transcripción (`.utterance`).** Fila con borde inferior hairline; autor en 11px azul, texto en texto plano, traducción en muted. La zona `aria-live` conserva el orden cronológico.
- **Diálogo de consentimiento (`.consent-dialog`).** Capa flotante con la única sombra grande del sistema (0 24px 90px), backdrop blur 4px, resumen en `dl` de dos columnas y checks dentro de filas con borde. Entrada de 0.15s solo con `prefers-reduced-motion: no-preference`.

## Do's and Don'ts

### Do:
- **Do** reservar el verde esmeralda (#57d9a6 / light #087550) para lo local y lo en orden; el azul de señal (#6c9dff / light #245bc1) para interacción.
- **Do** construir jerarquía con la escalera tonal --bg → --panel → input y hairlines de 1px (`--line`).
- **Do** mantener el piso AA: 11px mínimo funcional, 12px de cuerpo, contraste ≥4.5:1, y estado siempre con icono/etiqueta además de color.
- **Do** marcar el nav activo con relleno tranquilo + barra inset de 2px; marcar selección con `aria-pressed`/`aria-selected` y anillo de foco de 2px.
- **Do** usar `font-variant-numeric: tabular-nums` en toda métrica o cronómetro.
- **Do** mantener la barra inset de 2px del nav activo: es la excepción consciente del sistema al antipatrón "side-tab" (dirección confirmada en PR #58 — relleno tranquilo + barra, nunca caja saturada).

### Don't:
- **Don't** añadir sombras ambientales a tarjetas o paneles en reposo; la elevación es solo para CTA primario, popovers y diálogos.
- **Don't** volver el nav activo una caja con borde saturado ni gradientes decorativos nuevos (el gradiente vive solo en la hero y el mark de marca).
- **Don't** comunicar estado solo con color, ni bajar de 11px en texto funcional.
- **Don't** usar el violeta (#b7a3ff) como color funcional; es acento de marca.
- **Don't** escribir valores de color fuera de los tokens `:root`/`[data-theme=light]` en las superficies compartidas.