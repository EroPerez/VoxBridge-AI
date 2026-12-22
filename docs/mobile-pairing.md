# Usar el móvil con VoxBridge Studio

El PC procesa las frases con el perfil local elegido al iniciar el servidor. El móvil puede usar sus voces sin descargar modelos ni muestras de voz. Puedes habilitar un segundo perfil local en Studio antes de iniciar el servidor. El móvil elige entre ambos para la escucha o el envío de voz. Cada perfil carga un motor independiente y consume memoria. Para cambiar los perfiles disponibles, reinicia el servidor y vuelve a vincular los dispositivos.

Si prefieres verlo en movimiento, el [video explicativo](videos/voxbridge-integracion-movil.mp4) recorre el flujo completo: servidor en el PC, vinculación por QR, comparación de códigos, permisos y escucha traducida en el móvil.

## Conectar

1. Conecta ambos equipos a la misma red de confianza. En Studio abre **Configuración → Servidor de llamadas móviles**, elige una IPv4 de la red y un perfil local y activa el acceso por red. Opcionalmente permite anunciar el PC por mDNS. El anuncio solo sirve para encontrarlo.
2. Inicia el servidor. En el servidor activo usa **Copiar dirección** para la app. Android e iOS también aceptan la dirección web terminada en /mobile/ y guardan únicamente el origen HTTPS. Usa HTTPS de confianza. Si usas la autoridad local de Studio, transfiere su certificado público —cópialo o escanea su código QR que Studio muestra— por un canal de confianza y verifica su origen antes de instalarlo. Nunca compartas las claves privadas. La app Android acepta solo autoridades del sistema. Si Studio usa una CA local, abre el QR en un navegador que confíe en esa CA verificada. Instalarla como usuario no habilita la app Android. No ignores advertencias del navegador.
3. Para compartir subtítulos, inicia la sesión en Studio con los subtítulos activados y el consentimiento de los participantes. Pulsa **Vincular móvil por QR**. Escanea el QR con la cámara para abrir el cliente web. Para usar la app nativa, entra en **Configuración → Buscar PC en la red**, comprueba la dirección con el PC y guárdala. En **Mi PC** pega el enlace privado de Studio. Si la red bloquea multicast, introduce la dirección HTTPS manualmente.
4. Compara los seis dígitos en ambos equipos. Si coinciden, selecciona los permisos en Studio, elige la **duración del acceso** (20 min, 1 h o hasta revocar) y pulsa **Coincide, autorizar**. La invitación y la solicitud pendiente duran 90 segundos cada una. Con 20 min o 1 h el acceso caduca solo; con «hasta revocar» dura hasta que lo retires. En cualquier caso puedes ampliarlo con **Renovar acceso** en Studio o retirarlo desde cualquiera de los equipos antes de tiempo. Si el móvil indica que la revocación sigue pendiente, vuelve a intentarlo sin cerrar la página o revoca el acceso en Studio.
5. Con **Escuchar y traducir**, selecciona el idioma y activa la lectura en voz alta si quieres oír la traducción. Confirma el permiso de audio antes de iniciar la captura.

## Reuniones

- Para hablar desde el móvil en una reunión del PC Linux, habilita el micrófono traducido al iniciar el servidor y concede ese permiso al vincular. Selecciona **Hablar en la reunión** en el móvil y **VoxBridge_Translated** como micrófono en Meet, Zoom o Teams del PC. Usa auriculares y prueba el nivel con la reunión silenciada. No inicies dos puentes sobre el mismo dispositivo virtual.
- En Windows y macOS instala un cable virtual compatible. Selecciona su salida en Studio al habilitar el micrófono móvil. En Windows, por ejemplo, envía a CABLE Input y selecciona CABLE Output en la reunión. En macOS selecciona BlackHole en ambas aplicaciones. Se necesita una salida compatible con PCM mono de 16 kHz. No uses el cable de retorno de la llamada como salida del móvil.
- Para ver la reunión del PC en el móvil, enruta la salida de la reunión a la entrada de llamada que muestra Studio. El móvil recibe hasta las ocho últimas frases completas posteriores a la autorización. Si la vista previa está activada, verás el texto provisional por canal hasta que llegue la frase definitiva. El permiso de parada solo detiene esa sesión de Studio. La reunión sigue abierta.
- El móvil no intercepta el micrófono ni el audio interno de otra app de llamadas del teléfono. El acceso caduca según la duración elegida y la aplicación nativa cierra la vista al pasar a segundo plano. Si la cierras, vuelve a vincularla y revoca cualquier entrada anterior.

## Prueba reproducible

Con las dependencias de señalización, cryptography, Playwright y Chromium instalados, ejecuta `python scripts/pairing_browser_smoke.py`. Utiliza dos ventanas, HTTPS local y subtítulos de prueba. Simula el motor y la parada. Para validar el hardware, comprueba el descubrimiento, el certificado, el audio real y la revocación en dos equipos.

![Mi PC en Chromium con subtítulos de prueba](images/mobile/VoxBridge-mi-pc.png)

![Mi PC en modo claro](images/mobile/VoxBridge-mi-pc-claro.png)

![Gestión del móvil en Studio](images/mobile/VoxBridge-vinculados.png)
