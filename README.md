# mariabarrera.info — sitio estático que se regenera solo

El sitio de María es estático. Este repositorio lo vuelve a generar **una vez al día** con
las propiedades que ella tiene en el panel de Hercules, y lo publica en Vercel sin que nadie
haga nada a mano.

## De dónde salen los datos

El panel de María está en **https://barrera-real-estate.onhercules.app/admin** y guarda las
propiedades en una base **Convex** (la misma que usa esa app). Esa base tiene una función
pública que devuelve el catálogo, y se puede consultar por HTTPS sin SDK, sin sesión y sin
token:

```bash
curl -s -X POST https://tacit-marmot-772.convex.cloud/api/query \
  -H 'Content-Type: application/json' \
  -d '{"path":"properties:listPublic","args":{},"format":"json"}'
```

Devuelve, por cada propiedad: `slug`, `title`, `titleEn`, `description`, `descriptionEn`,
`address`, `priceCents`, `bedrooms`, `bathrooms`, `sqft`, `parking`, `yearBuilt`, `zone`,
`status`, `operation`, `propertyType`, `features` y `images` (URLs de las fotos, servidas por
el mismo Convex).

Eso es todo lo que necesita el generador. No se toca el panel ni su configuración, y no hace
falta entrar a Hercules.

## Qué hace `build.py`

1. Lee `properties:listPublic`.
2. Descarta los registros sin fotos (son pruebas o borradores a medio llenar).
3. Ordena: disponibles primero, luego en negociación, luego vendidas; dentro de cada grupo,
   de mayor a menor precio.
4. Descarga las fotos que falten o hayan cambiado y las deja en dos tamaños
   (`800` para tarjetas y miniaturas, `1600` para la ficha). Las que ya están no se vuelven
   a bajar.
5. Escribe las 19 páginas: portada en español e inglés, una ficha por propiedad en cada
   idioma, aviso de privacidad en cada idioma, 404, `sitemap.xml` y `robots.txt`.

Todo queda en `public/`. La carpeta se puede abrir con cualquier servidor de archivos
estáticos; no hay nada que compilar.

## Cómo se publica

Vercel sirve la carpeta `public/` de este repositorio (ver `vercel.json`). Cuando la tarea
programada hace un commit, Vercel detecta el cambio y publica solo.

La tarea está en `.github/workflows/regenerar.yml`: corre todos los días a las **11:23 UTC**
(3:23 a.m. en California, 5:23 a.m. en Guatemala), con tres intentos más, uno por hora,
porque GitHub a veces retrasa las corridas programadas varias horas o las salta; el primero
que entra publica y los demás no hacen nada si el panel no cambió. Se puede cambiar el
`cron` o lanzarla a mano desde la pestaña *Actions* del repositorio (*Run workflow*).

Si no hubo cambios en el panel, el trabajo termina sin commit y no se publica nada.

### Lo que hay que dejar configurado una vez

- En GitHub: **Settings → Actions → General → Workflow permissions** →
  «Read and write permissions». Sin eso, la tarea no puede hacer el commit.
- GitHub apaga las tareas programadas de un repositorio que pasa 60 días sin actividad.
  Como esta tarea hace un commit cuando hay cambios, se mantiene viva; si un mes entero no
  cambia nada, basta con abrir *Actions → Run workflow* para reactivarla.

## Estructura

```
build.py                  generador
config.json               dominio, datos de María, etiquetas en español e inglés, zonas
svgs.py                   iconos (los mismos del sitio publicado)
templates/                las páginas que no dependen de los datos
  index.es.html           portada en español, con las tarjetas en {{CARDS}}
  index.en.html           portada en inglés
  privacidad.es.html      aviso de privacidad
  privacy.en.html         privacy policy
  404.html
assets/                   CSS, JS e imágenes fijas (retrato, portada, zonas)
public/                   el sitio generado: es lo que Vercel publica
state.json                cuándo cambió cada propiedad (para el sitemap y el JSON-LD)
```

La cabecera y el pie de las fichas se toman de `templates/index.es.html` y
`templates/index.en.html`, para que el menú y el pie se editen en un solo lugar.

## Correrlo a mano

```bash
python3 -m pip install pillow
python3 build.py            # regenera public/
python3 build.py --check    # genera aparte y dice qué cambiaría
python3 build.py --refresh-images   # vuelve a bajar todas las fotos
```

## Cosas que conviene saber

- **María no cambia nada en su forma de trabajar**: sigue editando en
  https://barrera-real-estate.onhercules.app/admin. El sitio se entera al día siguiente.
- **El dominio propio apunta a Vercel**, no a Hercules. La app de Hercules sigue publicada en
  su dirección de siempre, y por eso hay dos copias del catálogo en línea: la que se regenera
  (mariabarrera.info) y la de Hercules. Solo la primera se mantiene al día.
- **Si Hercules se cancela**, el sitio sigue publicado tal como quedó, pero deja de
  actualizarse: la base Convex es del app de Hercules. Las fotos ya descargadas se quedan en
  el repositorio, así que la página no se rompe.
- **Los datos son públicos**: la función que se lee no pide credenciales. Es el mismo
  catálogo que ya se ve en el sitio.
- **El diseño no se toca**: el HTML, el CSS y las fotos generados son idénticos a los del
  sitio publicado. Los cambios de contenido salen solo de lo que cambia en el panel.
- **Propiedad nueva**: si María la publica en el panel con al menos una foto, aparece sola al
  día siguiente, en el catálogo y con su ficha en los dos idiomas.
- **Propiedad borrada o sin fotos**: desaparece del sitio y sus fotos se borran del
  repositorio.
- **Precio, estado o fotos**: se reflejan al día siguiente. Una propiedad vendida se queda en
  el catálogo con la etiqueta «Vendida», como hasta ahora.
