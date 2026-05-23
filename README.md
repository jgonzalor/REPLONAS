# Supervisión de Lonas - Streamlit

Aplicación web para supervisar lonas en mapa, revisar evidencia fotográfica, cambiar estatus, corregir coordenadas y exportar CSV/JSON/KMZ.

## Archivos principales

- `app.py`: aplicación Streamlit.
- `requirements.txt`: dependencias para Streamlit Cloud.
- `data/lonas_mapeables.csv`: registros con coordenadas.
- `data/lonas_pendientes_sin_coordenada.csv`: registros con link corto o sin coordenada directa.
- `data/evidencias/`: imágenes extraídas del KMZ preliminar.
- `reviews/revisiones_lonas.json`: se crea/actualiza automáticamente con las revisiones.

## Ejecutar localmente

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Subir a Streamlit Cloud

1. Crear repositorio en GitHub.
2. Subir todo el contenido de esta carpeta.
3. En Streamlit Cloud, seleccionar `app.py` como archivo principal.
4. Compartir la URL por WhatsApp con los supervisores.

## Notas operativas

- La app ya trae precargados 51 registros mapeables y 15 pendientes sin coordenada directa.
- En Streamlit Cloud, las revisiones guardadas en JSON pueden perderse si el entorno se reinicia. Para operación formal multiusuario, conviene conectar una base de datos persistente como Supabase/Firebase o alojarla en servidor propio.
- El KMZ exportado se agrupa por Distrito Local > Sección e incluye evidencia fotográfica.
