# CMS BlogDev API 3

API de metricas y estadisticas para CMS BlogDev. La fase 2 almacena y consulta registros diarios historicos con FastAPI, Strawberry GraphQL y MongoDB. No realiza integraciones externas ni genera datos de metricas.

## Arquitectura

```text
app/
  controllers/    Adaptadores HTTP y GraphQL
  core/           Configuracion e infraestructura compartida
  models/         Modelos de dominio y respuestas
  repository/     Acceso a datos
  services/       Casos de uso
  main.py         Fabrica y punto de entrada FastAPI
tests/            Pruebas automatizadas
```

La separacion `controllers -> services -> repository` permite sustituir los adaptadores de entrega o persistencia y evolucionar hacia una arquitectura Hexagonal, Onion o N-Layers sin acoplar los casos de uso a FastAPI o MongoDB.

## Requisitos

- Python 3.11 o superior.
- MongoDB, local o remoto, para que el indicador de base de datos en `/health` sea `connected`.

## Configuracion

1. Cree y active un entorno virtual.
2. Instale dependencias: `pip install -r requirements.txt`.
3. Copie `.env.example` como `.env`.
4. Configure estas variables:

| Variable | Descripcion | Ejemplo |
| --- | --- | --- |
| `MONGODB_URI` | Cadena de conexion de MongoDB. No se registra en logs. | `mongodb://localhost:27017` |
| `MONGODB_DATABASE` | Nombre de la base exclusiva de API 3. | `cms_blogdev_metrics` |
| `MONGODB_SERVER_SELECTION_TIMEOUT_MS` | Espera maxima del ping de salud a MongoDB. | `5000` |
| `APP_NAME` | Nombre mostrado en OpenAPI. | `CMS BlogDev API 3` |
| `APP_ENV` | Entorno de ejecucion reservado para configuracion futura. | `development` |
| `DEBUG` | Activa el modo debug de FastAPI. | `true` |

## Integraciones Google (fase 3A)

La API incluye clientes aislados para Google Analytics Data API y Google Search Console API, junto con adaptadores hacia `daily_metrics`. No se ejecutan consultas a Google ni sincronizaciones al iniciar la API, no existe una mutacion GraphQL de escritura y `GOOGLE_SYNC_ENABLED` debe permanecer en `false` hasta la fase 3B.

Configuracion futura:

| Variable | Uso |
| --- | --- |
| `GA4_PROPERTY_ID` | ID numerico de la propiedad GA4, con o sin el prefijo `properties/`. |
| `GOOGLE_SEARCH_CONSOLE_SITE_URL` | Propiedad autorizada de Search Console, por ejemplo `https://example.com/` o `sc-domain:example.com`. |
| `GOOGLE_APPLICATION_CREDENTIALS` | Ruta local absoluta o relativa al JSON de una cuenta de servicio. El archivo no se versiona. |
| `GOOGLE_SYNC_ENABLED` | Interruptor de seguridad para futuras sincronizaciones. Valor actual requerido: `false`. |
| `GOOGLE_SYNC_LOOKBACK_DAYS` | Ventana diaria que un programador futuro podra solicitar, entre 1 y 90 dias. |
| `GOOGLE_SEARCH_CONSOLE_ROW_LIMIT` | Maximo de filas por consulta Search Console, entre 1 y 25000. |

La cuenta de servicio debera tener acceso de solo lectura a la propiedad GA4 y ser agregada como usuario con permiso de lectura a la propiedad de Search Console. No agregue el JSON de credenciales al repositorio ni lo registre en logs.

Los clientes devuelven datos vacios cuando Google responde sin filas y traducen credenciales ausentes, permisos insuficientes, limites y fallos de conexion a errores controlados. La futura sincronizacion es idempotente porque el repositorio ya usa la identidad unica de sitio, publicacion, fecha y fuente.

GA4 se adapta a registros diarios de usuarios activos, sesiones y visualizaciones. Search Console obtiene filas por fecha y pagina con clics, impresiones, CTR y posicion. Cuando API 1 proporcione una correspondencia pagina-publicacion, el adaptador podra conservar el detalle por publicacion; sin esa correspondencia, agrega las filas por fecha a nivel de sitio para no usar URLs externas como identificadores internos.

## Inicio local

Ejecute API 3 en el puerto 8002:

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 8002 --reload
```

Endpoints:

- `GET /health`: devuelve `ok/connected` solo despues de un `ping` exitoso a MongoDB; en caso contrario devuelve `degraded/unavailable`.
- `POST /graphql`: endpoint GraphQL y GraphiQL con consultas historicas de solo lectura.

```graphql
{ serviceName }
```

La interfaz GraphiQL esta disponible en `http://localhost:8002/graphql` cuando el servidor esta en ejecucion.

## Metricas historicas

La coleccion `daily_metrics` contiene un documento diario por combinacion de `site_id`, `publication_id` (opcional), `metric_date` y `source`. Un indice unico garantiza que una reimportacion del mismo proveedor actualice el registro en lugar de duplicarlo. Los proveedores permitidos son `GA4`, `SEARCH_CONSOLE` y `MANUAL`; los dos primeros solo son etiquetas preparadas para la futura ingesta, no conexiones implementadas.

Campos disponibles:

- Audiencia: `visits`, `users`, `sessions`, `pageViews`.
- SEO: `clicks`, `impressions`, `clickThroughRate` (0 a 1) y `averagePosition`.

Cada registro exige al menos una metrica no negativa. La fecha representa una agregacion diaria; los rangos de consulta son inclusivos.

Ejemplos GraphQL:
```graphql
query {
  siteMetrics(
    siteId: "site-123"
    startDate: "2026-10-01"
    endDate: "2026-10-31"
    source: MANUAL
  ) {
    metricDate
    visits
    clicks
    impressions
  }
}
```

```graphql
query {
  publicationMetrics(
    siteId: "site-123"
    publicationId: "post-456"
    startDate: "2026-10-01"
    endDate: "2026-10-31"
  ) {
    metricDate
    pageViews
  }
}
```

## Pruebas

```powershell
pytest
```

Las pruebas no necesitan una instancia MongoDB: simulan la indisponibilidad para comprobar que `/health` no produce falsos positivos y usan un repositorio en memoria para verificar las operaciones GraphQL de metricas.

## Verificar MongoDB

Con MongoDB local activo, ejecute:

```powershell
mongosh "$env:MONGODB_URI" --eval "db.adminCommand({ ping: 1 })"
```

Tambien puede iniciar la API y consultar `GET /health`. Solo un resultado `{"status":"ok","database":"connected"}` confirma que esta API logro conectarse al servidor configurado.
