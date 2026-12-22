# Mediaset Infinity España para Kodi

Addon **no oficial** para ver en Kodi los contenidos de [Mediaset Infinity España](https://www.mediasetinfinity.es/) (antes Mitele): televisión a la carta y canales en directo.

> Este addon lo ha escrito **Claude**, una inteligencia artificial de Anthropic, con ayuda de un humano.

No tiene relación con Mediaset España ni con Kodi. No es válido para el servicio de Italia.

## Qué se puede hacer

- Ver **cine**, **series**, **documentales**, **informativos y deportes**.
- Ver los **canales en directo**, con el programa actual y el siguiente.
- **Buscar** series y películas.
- Usarlo **con tu cuenta** o **como invitado**, sin registrarte.
- Saber de antemano qué requiere suscripción: esos contenidos aparecen en color dorado, con la etiqueta al principio (`[Infinity+]`, `[A Contra+]`…).

## Requisitos

- Kodi 19 o posterior.
- El addon **InputStream Adaptive**.
- El módulo **Widevine** (CDM), porque los vídeos están protegidos con DRM. Si no lo tienes, el addon **InputStream Helper** puede ayudarte a instalarlo.
- Estar en una zona desde la que Mediaset permita ver sus contenidos.

## Instalación

1. Consigue el archivo `plugin.video.mediasetinfinity-X.Y.Z.zip`.
2. En Kodi, permite los **orígenes desconocidos** en *Ajustes → Sistema → Add-ons*.
3. Entra en *Add-ons → Instalar desde un archivo zip* y elige el archivo.
4. El addon aparecerá en *Add-ons de vídeo* como **Mediaset Infinity España**.

## Configuración

### Como invitado

No hay que configurar nada. Si no escribes correo ni contraseña, el addon entra como invitado y puedes ver el contenido gratuito.

### Con tu cuenta

1. Regístrate en la web de Mediaset Infinity, si todavía no tienes cuenta.
2. En el addon, entra en **Ajustes** y escribe tu **correo electrónico** y tu **contraseña**.

La sesión se guarda y se renueva sola.

### Cerrar sesión

La opción **Cerrar sesión** del menú borra la sesión guardada y te pregunta si quieres borrar también el correo y la contraseña. Si los conservas, el addon volverá a iniciar sesión la próxima vez.

## Uso

| Menú | Qué contiene |
|---|---|
| Cine | Películas |
| Series | Categorías → serie → temporada → episodio |
| Cine en alquiler | Listado de películas de alquiler de la web |
| Documentales | Documentales |
| Informativos y Deportes | Noticias, programas informativos y deportivos |
| Directos | Canales en directo |
| Buscar | Búsqueda de series y películas |
| Ajustes | Cuenta y registro de depuración |
| Cerrar sesión | Borra la sesión guardada |

## Limitaciones

- El addon **no se salta suscripciones ni protecciones**. El contenido de pago solo se puede ver si tu cuenta lo incluye.
- La reproducción de contenidos de pago con una cuenta suscrita **no se ha probado**, ni tampoco el alquiler de películas.
- La búsqueda no muestra los vídeos sueltos (avances, fragmentos…).
- Los mensajes de error detallados están solo en español.
- El addon depende del funcionamiento interno de la web. Si Mediaset la cambia, puede dejar de funcionar.

## Si algo falla

1. En los ajustes del addon, activa **Registro de depuración**.
2. Repite lo que ha fallado.
3. Revisa el archivo `kodi.log` e inclúyelo al informar del problema. Explica qué intentabas ver y si entraste como invitado o con tu cuenta.

Antes de publicar un log, revisa que no contenga datos personales.

## Privacidad

- El correo y la contraseña se guardan en los ajustes del addon, en tu equipo y **sin cifrar**.
- La sesión se guarda en el archivo `session.json`, en la carpeta de datos del addon. **No lo compartas**: permite acceder a tu cuenta.
- El addon usa tus datos para iniciar sesión en los servicios de Mediaset (incluido su proveedor de acceso, Gigya).
