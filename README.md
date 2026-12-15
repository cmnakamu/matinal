# El Matinal

Diario personal de noticias. Cada mañana, un GitHub Action lee los feeds RSS de `fuentes.yaml`, le pide a Grok que seleccione, agrupe y resuma, y publica la edición en GitHub Pages con formato de periódico.

```
fuentes.yaml ──► scripts/generar.py ──► Grok (API de xAI) ──► docs/edicion.json ──► docs/index.html
   (feeds)         lee y filtra           selecciona y resume     se valida           la página
```

## Cómo ponerlo en marcha (unos 10 minutos)

1. **Crea un repo en GitHub** (por ejemplo `el-matinal`) y sube todos estos archivos, incluida la carpeta oculta `.github`.
   - Si el repo es **privado**, GitHub Pages necesita un plan pagado. En un repo **público** es gratis. En ese caso, la página y su archivo de ediciones quedan visibles para cualquiera que tenga la URL, aunque lo que marcas como leído queda solo en tu navegador.
2. **Agrega tu API key de Grok**: *Settings → Secrets and variables → Actions → New repository secret*, con el nombre `XAI_API_KEY`.
3. **Activa Pages**: *Settings → Pages → Build and deployment → Source: GitHub Actions*.
4. **Genera la primera edición**: *Actions → Edición diaria → Run workflow*.
5. Abre `https://TU-USUARIO.github.io/el-matinal/`. Desde ahí se actualiza sola todos los días a las 06:17 (05:17 en horario de invierno).

## Qué puedes ajustar

| Quiero… | Dónde |
|---|---|
| Agregar o quitar fuentes, cambiar topes por sección | `fuentes.yaml` |
| Cambiar las reglas editoriales (tono, prioridades, largo) | `prompt.md` |
| Cambiar la hora | `cron` en `.github/workflows/edicion-diaria.yml` (en UTC) |
| Sumar cuentas de X | `busqueda_x` en `fuentes.yaml` (usa la misma key de Grok) |
| Cambiar el diseño | `docs/index.html` |

En `fuentes.yaml`, los feeds marcados `[ok]` se comprobaron el 14-dic-2026. Los `[probar]` usan la URL estándar del sitio. Si alguno falla, la edición sale igual y el pie de la página lo muestra en "Fuentes que no respondieron".

## Cómo evita errores

- **Las noticias vienen de los feeds**: Grok no busca todo en la web. Solo usa la búsqueda para los 5 medios sin RSS (BioBio, 24horas, CNN Chile, FinteChile y Chócale).
- **Cada enlace se valida**: si una URL no viene de un feed, de la búsqueda o de esos 5 dominios, se descarta. Si una noticia se queda sin fuentes, se descarta completa.
- **No se repite nada de los últimos 7 días**: por eso Producto y Fintech, que miran una semana hacia atrás, solo muestran lo nuevo.
- **Las columnas de opinión se filtran dos veces**: primero por URL (`/opinion/`) y después en el prompt.
- **Si algo falla, queda la edición anterior**: si Grok responde mal dos veces, la página no se toca y el Action queda en rojo.

## Probar en tu computador

```bash
pip install -r requirements.txt
python scripts/generar.py --solo-candidatos   # lee los feeds, no gasta API
python tests/prueba_local.py                  # prueba sin internet ni API
XAI_API_KEY=xai-... python scripts/generar.py # edición completa en docs/
```

Para ver la página en local: `python -m http.server -d docs` y abre http://localhost:8000.

## Costo aproximado

Cada edición manda unos 150 a 250 candidatos (del orden de 20 a 40 mil tokens de entrada) a Grok 4.7, que cuesta US$2 por millón de tokens de entrada y US$6 por millón de salida. Eso da unos pocos centavos de dólar al día, más el costo de las búsquedas web que haga. Revisa el detalle en la consola de xAI después de las primeras ediciones.
