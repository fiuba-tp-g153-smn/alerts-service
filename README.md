# Alerts Service - SMN

<img src="https://uptime.mapasmn.com/api/badge/11/status?style=flat-square" /> <img src="https://uptime.mapasmn.com/api/badge/11/uptime?style=flat-square" /> <img src="https://uptime.mapasmn.com/api/badge/11/ping?style=flat-square" />

Servicio de intersección geográfica para el sistema de alertas meteorológicas. Provee endpoints REST para calcular intersecciones de polígonos con el territorio argentino y sus departamentos, utilizando datos del Instituto Geográfico Nacional (IGN).

### Team members

| Name                        | Padrón | Email                 |
| --------------------------- | ------ | --------------------- |
| Altamirano, Agustín Gabriel | 110237 | <aaltamirano@fi.uba.ar> |
| Diem, Walter Gabriel        | 105618 | <wdiem@fi.uba.ar>       |
| Gismondi, Máximo            | 110119 | <magismondi@fi.uba.ar>  |
| Valeriani, Matías Gabriel   | 108570 | <mvaleriani@fi.uba.ar>  |

### Table of Contents

1. [Features](#features)
1. [Dependencies](#dependencies)
1. [Setup for Development](#setup-for-development)
1. [Configuration](#configuration)
1. [API Documentation](#api-documentation)
1. [Running Tests](#running-tests)
1. [Makefile Commands](#makefile-commands)

## Features

- **Intersección geográfica**: `POST /intersect/country` (territorio argentino, con nivel de detalle 1-5) y `POST /intersect/departments` (departamentos que tocan el polígono).
- **Generación de avisos**: `POST /alerts` encola el render del GIF del aviso y devuelve `202` con un `job_id`; el resultado se consulta en `GET /alerts/jobs/{job_id}` y aparece en `GET /alerts/pending`.
- **Lectura de avisos vigentes**: `GET /alerts` y `GET /alerts/pending` leen las tablas MySQL `taviso` (externa, solo lectura) y `taviso_temporal`, con `ETag` / `If-None-Match` para respuestas `304`.
- **Metarea VI**: el polígono de un aviso se puede recortar contra tierra, contra el mar de la METAREA VI o contra ambos (`POST /intersect/coverage`), y el aviso guarda las zonas marítimas que cubre (`POST /intersect/metarea`, columna `Zonas_metarea`). Apagado por defecto; ver [Metarea VI](#metarea-vi).
- **Capas pre-simplificadas**: una capa por nivel de detalle, generada con la tolerancia fijada en `settings.json` (`detail_level_tolerances`) y cacheada en memoria.
- **Gestión de capas**: al iniciar se reconcilian los archivos locales de `data/` contra S3 y se descarga del IGN lo que falte; un cron de APScheduler (`0 3 * * 0`, domingos 3 AM) regenera y vuelve a subir las capas.
- **Métricas**: `GET /metrics/*` expone agregados de los jobs de generación y del estado del procesador, persistidos en SQLite.
- **Dockerizado**: `docker-compose-dev.yaml` (hot-reload) y `docker-compose.yaml` (producción), ambos con el servicio MySQL incluido.

## Dependencies

Para ejecutar el proyecto no es necesario tener `python` instalado, ya que el proyecto está completamente Dockerizado. Solo es requerido para ejecutar el proyecto de forma nativa.

Dependencias necesarias:

- **Docker**: para ejecutar el proyecto en un entorno contenerizado
- **Make**: para simplificar y automatizar comandos
- **Python v3.13+**: solo si decides ejecutar la aplicación de forma nativa (sin Docker). `pyproject.toml` declara `requires-python = ">=3.13,<4.0"`

## Setup for Development

1. Clona el repositorio:

   ```bash
   git clone https://github.com/fiuba-tp-g153-smn/alerts-service.git
   cd alerts-service
   ```

2. Copia el archivo de configuración de ejemplo:

   ```bash
   cp .env.example .env
   ```

   Edita `.env` para configurar variables de entorno (puerto, logs, credenciales de MySQL y S3).

3. Levanta el entorno de desarrollo:

   ```bash
   make up
   ```

   La aplicación queda expuesta en el puerto `APP_HOST_PORT` del host (`6007` en `.env.example`), mapeado al `8080` del contenedor: <http://localhost:6007/docs>

## Configuration

La configuración se reparte entre `.env` (variables de entorno, credenciales y rutas) y `settings.json` (en `/config/settings.json`: copiado a la imagen de producción y montado desde el host en desarrollo). Los defaults viven en `src/settings.py`. Cambiar el archivo en producción requiere reconstruir la imagen.

### Variables de Entorno

```bash
# Puerto del servicio en el host (el contenedor siempre escucha en 8080)
APP_HOST_PORT=6007

# Entorno de ejecución (production activa el logging JSON de NewRelic)
APP_ENV=development

# Nivel de logging
LOG_LEVEL=INFO

# Ruta al archivo settings.json dentro del contenedor
SETTINGS_FILE=/config/settings.json
```

### Marca de agua

La trama del SMN que se imprime sobre los mapas (`data_alerts/trama_smn.png`) **no está en el
repositorio**: es material de marca y se distribuye aparte. Pedísela a alguien del equipo y dejala
en `data_alerts/` — está en `.gitignore`, así que no hay riesgo de commitearla por accidente.

Sin el archivo el servicio arranca igual y los avisos se generan, pero salen **sin marca de agua**,
y el log de arranque lo avisa con un `ERROR`. Para desarrollar eso alcanza.

En producción el archivo se sube a mano a una carpeta del servidor y se apunta `WATERMARK_DIR` a
esa carpeta (por ejemplo `/home/<usuario>/alerts-assets`); el archivo dentro tiene que llamarse
`trama_smn.png`. La misma variable sirve en desarrollo para usar otra carpeta en vez de `data_alerts/`. Si falta, el servicio arranca igual, el log
lo avisa y el visualizador muestra una advertencia al generar el aviso.

`.env.example` incluye además las credenciales de S3 (`S3_ENDPOINT`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET_NAME`, `S3_SECURE`), las de MySQL (base propia y `taviso` externa de solo lectura), `MANAGE_DB_SCHEMAS` —que habilita o inhibe las migraciones MySQL, sin afectar las migraciones SQLite de jobs y métricas— y los directorios `OUTPUT_DIR` / `ALERT_CACHE_DIR`. Las URLs WFS del IGN (`COUNTRY_GEOJSON_URL`, `DEPARTMENTS_GEOJSON_URL`, `PROVINCES_GEOJSON_URL`) tienen default en el código y solo se declaran para sobrescribirlas.

### Tolerancias de simplificación

`settings.json` define la tolerancia de simplificación por nivel de detalle, en grados. Menor tolerancia significa más detalle y archivos más grandes:

| `detail_level` | Tolerancia |
| -------------- | ---------- |
| 1              | 0.2        |
| 2              | 0.1        |
| 3              | 0.05       |
| 4              | 0.025      |
| 5              | 0.01       |
| 7              | 0.005      |

Los niveles 1 a 5 son los que acepta la API; el 7 es interno y lo usa la generación de avisos (`alerts.detail_level`). Los departamentos y las capas base del IGN se simplifican con una tolerancia fija de `0.005` (`departments_simplify_tolerance`, `ign_simplify_tolerance`).

### Geographic Data

El servicio gestiona automáticamente los datos geográficos:

1. **Al iniciar**: compara los archivos de `data/` contra S3 por fecha, descarga lo que falte y regenera desde el IGN lo que no esté en ninguno de los dos. Si falla S3 o faltan capas, puede arrancar degradado y reintentar en segundo plano (espera inicial de 30 s, máxima de 600 s). `/health` no confirma que las capas estén disponibles
2. **Simplificación**: genera un GeoJSON por nivel de detalle, fechado y con la tolerancia en el nombre (por ejemplo `pais_simple_L5_T0p01_20260314.geojson`)
3. **Actualización**: cron de APScheduler, por defecto `0 3 * * 0` (domingos a las 3 AM), configurable en `settings.json` (`layer.update_cron`)
4. **Caché**: los archivos quedan en `./data/` y las capas cargadas se cachean en memoria (`layer.cache_ttl_minutes`, 30 min); el historial de refrescos se guarda en SQLite

**Capas utilizadas:**

- `ign:pais` - Límites del territorio argentino
- `ign:departamento` - División departamental (todos los departamentos de Argentina)
- `ign:provincia` - División provincial (usada solo para el render de los avisos)

### Metarea VI

La METAREA VI es la región del Atlántico Sudoccidental en la que el SMN emite el pronóstico
marítimo, dividida en 8 zonas costeras (Río de la Plata y A a G) y 6 áreas oceánicas. El servicio
es el dueño de esa geometría: la usa para recortar avisos sobre el mar y para saber qué zonas
cubre cada aviso, y genera la copia de las líneas que dibuja el visualizador.

**Flags.** Los dos vienen apagados en `settings.json` (`metarea.enabled`,
`metarea.read_taviso_zones`) y se pueden pisar con `METAREA_ENABLED` / `METAREA_READ_TAVISO_ZONES`
(`true`/`false`):

| Flag | Qué habilita |
| ---- | ------------ |
| `metarea.enabled` | Los alcances `sea` y `land_sea` del recorte y de `POST /alerts`, `POST /intersect/metarea`, la escritura de `Zonas_metarea` en `taviso_temporal` y su lectura en `GET /alerts/pending`. `GET /alerts/limits` lo anuncia en `metarea_enabled`, y el visualizador muestra el selector de alcance solo con eso en `true`. |
| `metarea.read_taviso_zones` | La lectura de `Zonas_metarea` en `GET /alerts`, desde la tabla externa `taviso`. Va aparte porque esa tabla puede recibir la columna más tarde; leerla antes rompería los avisos vigentes. |

Con `metarea.enabled` apagado, un aviso pedido con alcance `sea` se emite como `land`, y
`/intersect/metarea` y los alcances de mar de `/intersect/coverage` devuelven `409`.

**Alcance y zonas.** El alcance (`scope`) dice contra qué se recortó el polígono y qué lista el
aviso: `land` (default) lista departamentos, como siempre; `sea` lista zonas y ningún departamento;
`land_sea`, las dos cosas. Una zona cuenta como afectada si el polígono cubre parte de su mar
(área mayor a `1e-8` grados²); tocarla por un borde no alcanza. Las zonas se calculan en el nivel
de detalle de los avisos (`alerts.detail_level`, 7) y nunca para `land`: un recorte contra tierra
hecho en un nivel grueso sobresale unos kilómetros de la costa del nivel 7, y listaría zonas que el
aviso no cubre. Se guardan en `Zonas_metarea` (`varchar(200)`, default `''`), separadas por coma y
en el orden del boletín, por ejemplo `A,B,CENTRO_OESTE`. La columna se agrega en `taviso_temporal`
y en el `taviso` de desarrollo con la migración `010` (que también actualiza el proceso que simula
la sincronización); en producción el DDL lo aplican los dueños de la base.

**Archivos.**

- `resources/metarea_vi/metarea_vi_zonas.geojson`: los 14 polígonos de zona, cerrados tierra
  adentro, con `code`, `label`, `name` y `kind`, y el `version` de la geometría. Se commitea.
- `resources/metarea_vi/tierra_vecinos.geojson`: la tierra de Uruguay, Chile y Brasil (Natural
  Earth 10m), que se resta junto con la argentina. Se commitea.
- `metarea_mar_L{n}_V{version}_{fecha}.geojson` en `data/`: el mar de cada zona en cada nivel de
  detalle (1-5 y 7), que es la zona menos la tierra argentina de ese mismo nivel y la de los
  vecinos. Lo genera el servicio, también con los flags apagados: al arrancar, después de
  reconciliar las capas, y en cada refresco semanal. La fecha es la de la capa de país de la que
  sale, así que un refresco del IGN o una geometría nueva lo vuelven viejo; se respalda en S3 y los
  archivos viejos se borran de los dos lados. `/intersect/coverage` y `/intersect/metarea`
  responden `503` mientras no existe.

**Regenerar la geometría.** La fuente son los shapefiles del SMN en `scripts/metarea_vi/source/`.
`scripts/metarea_vi/build.py` los lee, aplica las correcciones y los cierres tierra adentro de sus
tablas, valida que las zonas no se superpongan ni dejen huecos, y escribe los polígonos de
`resources/` y las líneas con etiquetas del visualizador (`scripts/metarea_vi/frontend/metarea-vi.json`),
las dos salidas con el mismo `version`. Corre en la imagen de tests:

```bash
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD:/app" -w /app alerts-service-test \
  python scripts/metarea_vi/build.py          # regenera; --check falla si lo commiteado quedó viejo
```

`build_neighbors.py` regenera `tierra_vecinos.geojson` y `preview.py` dibuja las zonas sobre la
tierra para revisar los cierres. Después de regenerar, copiá `scripts/metarea_vi/frontend/metarea-vi.json`
a `public/geo/metarea-vi.json` del visualizador; si cambió algún código o etiqueta, también el
catálogo `src/app/config/layers/metarea-vi/zones.ts`. El `version` de esa copia es el que anuncia
`GET /alerts/limits` en `metarea_version`.

## API Documentation

### Endpoints

| Método | Ruta | Descripción |
| ------ | ---- | ----------- |
| `GET`  | `/` | Estado del servicio |
| `GET`  | `/health` | Health check (lo usa el `healthcheck` de Docker) |
| `POST` | `/intersect/country` | Intersección con el territorio argentino |
| `POST` | `/intersect/departments` | Departamentos que intersecan el polígono |
| `POST` | `/intersect/coverage` | Recorte contra tierra, mar de la METAREA VI o ambos (`scope`); `409` con la METAREA VI apagada, `503` sin la capa de mar |
| `POST` | `/intersect/metarea` | Zonas de la METAREA VI que cubre el polígono, en el orden del boletín, con la parte de cada una; `409` / `503` como el anterior |
| `GET`  | `/intersect/layer-refresh-history` | Últimas corridas del refresco de capas (`limit`, 1-100, default 20) |
| `POST` | `/alerts` | Encola la generación de un aviso (con `scope` opcional, default `land`); devuelve `202` con `job_id` |
| `GET`  | `/alerts` | Avisos vigentes de la tabla externa `taviso`, con `metarea_zones` |
| `GET`  | `/alerts/pending` | Avisos pendientes de `taviso_temporal`, con `metarea_zones` |
| `GET`  | `/alerts/jobs/{job_id}` | Estado del job: `queued`, `processing`, `done` o `failed` |
| `GET`  | `/alerts/phenomena` | Fenómenos meteorológicos disponibles |
| `GET`  | `/alerts/limits` | Máximo de vértices admitido en el polígono, si la METAREA VI está activa (`metarea_enabled`) y la versión de su geometría (`metarea_version`) |
| `GET`  | `/metrics/summary` | KPIs de generación de avisos en una ventana de horas |
| `GET`  | `/metrics/jobs` | Jobs terminados recientes |
| `GET`  | `/metrics/jobs/history` | Series de resultados y duración por bucket (`hour` o `day`) |
| `GET`  | `/metrics/processor/history` | Series de cola y workers del procesador |
| `GET`  | `/metrics/layers` | Últimas corridas del refresco de capas |

**Intersección con País**

```bash
POST /intersect/country?detail_level=5
Content-Type: application/json

{
  "type": "FeatureCollection",
  "features": [...]
}
```

**Intersección con Departamentos**

```bash
POST /intersect/departments
Content-Type: application/json

{
  "type": "Feature",
  "geometry": {...}
}
```

### Parámetros de Query

`POST /intersect/country` acepta `detail_level`, un entero entre 1 y 5 (default `5`): a mayor nivel, menor tolerancia de simplificación y más detalle. Las tolerancias por nivel están en la tabla de [Configuration](#configuration).

`POST /intersect/coverage` acepta el mismo `detail_level` y `scope`: `land` (default, igual que `/intersect/country`), `sea` o `land_sea`.

`POST /intersect/metarea` no toma parámetros: siempre calcula en el nivel de detalle de los avisos (`alerts.detail_level`).

`POST /intersect/departments` no toma parámetros: siempre usa la capa de departamentos simplificada con `departments_simplify_tolerance` (0.005).

### Formatos de Entrada

Los endpoints aceptan GeoJSON en cualquiera de estos formatos:

- **Geometry**: `{"type": "Polygon", "coordinates": [...]}`
- **Feature**: `{"type": "Feature", "geometry": {...}, "properties": {...}}`
- **FeatureCollection**: `{"type": "FeatureCollection", "features": [...]}`

### Ejemplos de Uso

```bash
# Intersección con país, máximo nivel de detalle expuesto por la API
curl -X POST "http://localhost:6007/intersect/country?detail_level=5" \
  -H "Content-Type: application/json" \
  -d @polygon.json

# Intersección con departamentos
curl -X POST "http://localhost:6007/intersect/departments" \
  -H "Content-Type: application/json" \
  -d '{"type":"Polygon","coordinates":[[[-55.6,-27.1],[-54.8,-26.6],[-53.9,-26.3],[-55.6,-27.1]]]}'
```

### Documentación Interactiva

- **Swagger UI**: <http://localhost:6007/docs>
- **ReDoc**: <http://localhost:6007/redoc>

## Running Tests

```bash
make test
```

Construye la imagen `Dockerfile.run_test` y corre pytest con coverage. Los reportes quedan en `./reports/`.

Los tests se dividen en `tests/unit/` (sin red ni Docker) y `tests/application/` (contra la app FastAPI).

## Makefile Commands

```bash
make up          # Entorno de desarrollo con hot-reload (docker-compose-dev.yaml)
make down        # Detener los contenedores de dev y de producción
make clean       # Detener y eliminar volúmenes
make prod        # Entorno de producción (docker-compose.yaml)
make test        # Tests con pytest y coverage dentro de Docker
make test-api    # Tests de integración contra el servicio corriendo (ver nota abajo)
make precommit   # pre-commit sobre todos los archivos (black, pylint, mypy)
```

`make test-api` ejecuta `tests/test_alerts_api.py`, que no está en el repositorio: hoy el target falla.
