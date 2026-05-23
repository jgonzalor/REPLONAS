import base64
import html
import io
import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import folium
import pandas as pd
import streamlit as st
from folium.plugins import MarkerCluster, Fullscreen, MeasureControl
from streamlit_folium import st_folium

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
IMG_DIR = DATA_DIR / "evidencias"
REVIEWS_DIR = APP_DIR / "reviews"
REVIEWS_FILE = REVIEWS_DIR / "revisiones_lonas.json"
MAPEABLES_CSV = DATA_DIR / "lonas_mapeables.csv"
PENDIENTES_CSV = DATA_DIR / "lonas_pendientes_sin_coordenada.csv"

STATUS_OPTIONS = [
    "Pendiente",
    "Verificado",
    "Corregir ubicación",
    "Retirar/Reponer lona",
    "No localizada",
]

STATUS_COLORS = {
    "Pendiente": "blue",
    "Verificado": "green",
    "Corregir ubicación": "orange",
    "Retirar/Reponer lona": "red",
    "No localizada": "darkred",
}

st.set_page_config(
    page_title="Supervisión de Lonas",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="expanded",
)


# -----------------------------
# Utilidades de carga y limpieza
# -----------------------------
@st.cache_data(show_spinner=False)
def load_csv(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")
    for col in ["latitud", "longitud", "lonas_colocadas", "meta", "avance"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "fila_excel" in df.columns:
        df["fila_excel"] = pd.to_numeric(df["fila_excel"], errors="coerce").astype("Int64")
    return df


def ensure_reviews_file() -> None:
    REVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    if not REVIEWS_FILE.exists():
        REVIEWS_FILE.write_text("{}", encoding="utf-8")


def load_reviews() -> Dict[str, dict]:
    ensure_reviews_file()
    try:
        return json.loads(REVIEWS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_reviews(reviews: Dict[str, dict]) -> None:
    ensure_reviews_file()
    REVIEWS_FILE.write_text(json.dumps(reviews, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_text(value: object) -> str:
    return str(value or "").strip()


def image_files_for_row(row_id: int) -> List[Path]:
    if pd.isna(row_id):
        return []
    pattern = f"fila_{int(row_id)}_evidencia_"
    return sorted([p for p in IMG_DIR.glob(f"{pattern}*.*") if p.suffix.lower() in [".jpg", ".jpeg", ".png", ".webp"]])


def img_to_base64(path: Path) -> Optional[str]:
    try:
        data = path.read_bytes()
        ext = path.suffix.lower().lstrip(".") or "jpg"
        if ext == "jpg":
            ext = "jpeg"
        return f"data:image/{ext};base64," + base64.b64encode(data).decode("ascii")
    except Exception:
        return None


def apply_reviews(df: pd.DataFrame, reviews: Dict[str, dict]) -> pd.DataFrame:
    if df.empty:
        return df.copy()
    out = df.copy()
    out["estatus"] = "Pendiente"
    out["supervisor"] = ""
    out["nota_supervision"] = ""
    out["latitud_corregida"] = pd.NA
    out["longitud_corregida"] = pd.NA
    out["fecha_revision"] = ""

    for idx, row in out.iterrows():
        key = str(int(row["fila_excel"])) if not pd.isna(row.get("fila_excel")) else ""
        review = reviews.get(key, {})
        if review:
            out.at[idx, "estatus"] = review.get("estatus", "Pendiente") or "Pendiente"
            out.at[idx, "supervisor"] = review.get("supervisor", "")
            out.at[idx, "nota_supervision"] = review.get("nota_supervision", "")
            out.at[idx, "fecha_revision"] = review.get("fecha_revision", "")
            latc = review.get("latitud_corregida", "")
            lonc = review.get("longitud_corregida", "")
            out.at[idx, "latitud_corregida"] = pd.to_numeric(latc, errors="coerce")
            out.at[idx, "longitud_corregida"] = pd.to_numeric(lonc, errors="coerce")

    out["latitud_mapa"] = out["latitud_corregida"].combine_first(out["latitud"])
    out["longitud_mapa"] = out["longitud_corregida"].combine_first(out["longitud"])
    return out


def filter_df(df: pd.DataFrame, distritos, secciones, estatuses, query: str) -> pd.DataFrame:
    out = df.copy()
    if distritos:
        out = out[out["distrito_local"].astype(str).isin([str(x) for x in distritos])]
    if secciones:
        out = out[out["seccion"].astype(str).isin([str(x) for x in secciones])]
    if estatuses:
        out = out[out["estatus"].isin(estatuses)]
    q = normalize_text(query).lower()
    if q:
        cols = [c for c in ["colonia", "direccion", "observaciones", "responsable", "municipio", "seccion", "distrito_local"] if c in out.columns]
        mask = pd.Series(False, index=out.index)
        for col in cols:
            mask = mask | out[col].astype(str).str.lower().str.contains(re.escape(q), na=False, regex=True)
        out = out[mask]
    return out


def make_popup_html(row: pd.Series, include_img: bool = True) -> str:
    row_id = int(row["fila_excel"])
    img_html = ""
    if include_img:
        imgs = image_files_for_row(row_id)
        if imgs:
            src = img_to_base64(imgs[0])
            if src:
                img_html = f"""
                <div style='margin-top:8px'>
                    <img src='{src}' style='max-width:240px; max-height:180px; border-radius:8px; border:1px solid #ddd;'>
                </div>
                """
    maps_link = html.escape(str(row.get("link_maps", "")))
    link_html = f"<a href='{maps_link}' target='_blank'>Abrir en Google Maps</a>" if maps_link else ""
    body = f"""
    <div style='font-family:Arial; width:270px'>
      <h4 style='margin:0 0 6px 0'>Lona | Fila Excel {row_id}</h4>
      <b>Estatus:</b> {html.escape(str(row.get('estatus','Pendiente')))}<br>
      <b>Distrito:</b> {html.escape(str(row.get('distrito_local','')))} &nbsp; <b>Sección:</b> {html.escape(str(row.get('seccion','')))}<br>
      <b>Colonia:</b> {html.escape(str(row.get('colonia','')))}<br>
      <b>Dirección:</b> {html.escape(str(row.get('direccion','')))}<br>
      <b>Observaciones:</b> {html.escape(str(row.get('observaciones','')))}<br>
      <b>Supervisor:</b> {html.escape(str(row.get('supervisor','')))}<br>
      <b>Nota:</b> {html.escape(str(row.get('nota_supervision','')))}<br>
      {link_html}
      {img_html}
    </div>
    """
    return body


def make_map(df: pd.DataFrame, selected_row_id: Optional[int] = None) -> folium.Map:
    valid = df.dropna(subset=["latitud_mapa", "longitud_mapa"]).copy()
    if valid.empty:
        m = folium.Map(location=[25.79, -109.0], zoom_start=12, control_scale=True)
        return m

    center = [valid["latitud_mapa"].mean(), valid["longitud_mapa"].mean()]
    m = folium.Map(location=center, zoom_start=12, tiles="OpenStreetMap", control_scale=True)
    folium.TileLayer("CartoDB positron", name="Claro").add_to(m)
    folium.TileLayer("CartoDB dark_matter", name="Oscuro").add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery",
        name="Satélite",
        overlay=False,
        control=True,
    ).add_to(m)

    cluster = MarkerCluster(name="Lonas").add_to(m)

    for _, row in valid.iterrows():
        row_id = int(row["fila_excel"])
        status = str(row.get("estatus", "Pendiente")) or "Pendiente"
        color = STATUS_COLORS.get(status, "blue")
        icon = "ok-sign" if status == "Verificado" else "exclamation-sign" if status != "Pendiente" else "info-sign"
        radius = 10 if selected_row_id == row_id else 6
        folium.CircleMarker(
            location=[float(row["latitud_mapa"]), float(row["longitud_mapa"])],
            radius=radius,
            popup=folium.Popup(make_popup_html(row), max_width=330),
            tooltip=f"Fila {row_id} | D{row.get('distrito_local','')} S{row.get('seccion','')} | {status}",
            color=color,
            fill=True,
            fill_opacity=0.85,
        ).add_to(cluster)

    if selected_row_id:
        sel = valid[valid["fila_excel"].astype(int) == int(selected_row_id)]
        if not sel.empty:
            row = sel.iloc[0]
            folium.Marker(
                location=[float(row["latitud_mapa"]), float(row["longitud_mapa"])],
                popup=folium.Popup(make_popup_html(row), max_width=330),
                tooltip="Registro seleccionado",
                icon=folium.Icon(color="purple", icon="star"),
            ).add_to(m)

    Fullscreen().add_to(m)
    MeasureControl(primary_length_unit="meters", secondary_length_unit="kilometers").add_to(m)
    folium.LayerControl().add_to(m)
    return m


def kml_escape(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def build_kmz_bytes(df: pd.DataFrame, filename_prefix: str = "lonas_supervision") -> bytes:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    valid = df.dropna(subset=["latitud_mapa", "longitud_mapa"]).copy()
    kml_parts = [
        "<?xml version='1.0' encoding='UTF-8'?>",
        "<kml xmlns='http://www.opengis.net/kml/2.2'>",
        "<Document>",
        f"<name>{filename_prefix}</name>",
        f"<description>KMZ generado desde la app de supervisión. Fecha: {kml_escape(now)}</description>",
        "<Style id='pendiente'><IconStyle><color>ffff7800</color><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/pushpin/blue-pushpin.png</href></Icon></IconStyle></Style>",
        "<Style id='verificado'><IconStyle><color>ff00aa00</color><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/pushpin/grn-pushpin.png</href></Icon></IconStyle></Style>",
        "<Style id='alerta'><IconStyle><color>ff0000ff</color><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/pushpin/red-pushpin.png</href></Icon></IconStyle></Style>",
    ]

    # Agrupar por Distrito > Sección
    for distrito, df_d in valid.groupby(valid["distrito_local"].astype(str), dropna=False):
        kml_parts.append(f"<Folder><name>Distrito Local {kml_escape(distrito)}</name>")
        for seccion, df_s in df_d.groupby(df_d["seccion"].astype(str), dropna=False):
            kml_parts.append(f"<Folder><name>Sección {kml_escape(seccion)}</name>")
            for _, row in df_s.iterrows():
                row_id = int(row["fila_excel"])
                status = str(row.get("estatus", "Pendiente")) or "Pendiente"
                style = "verificado" if status == "Verificado" else "alerta" if status not in ["Pendiente", ""] else "pendiente"
                imgs = image_files_for_row(row_id)
                img_html = ""
                if imgs:
                    img_path = f"files/{imgs[0].name}"
                    img_html = f"<br/><br/><img src='{img_path}' width='420'/>"
                desc = f"""
                <![CDATA[
                <div style='font-family:Arial'>
                  <h3>Lona | Fila Excel {row_id}</h3>
                  <b>Estatus:</b> {html.escape(status)}<br/>
                  <b>Distrito Local:</b> {html.escape(str(row.get('distrito_local','')))}<br/>
                  <b>Sección:</b> {html.escape(str(row.get('seccion','')))}<br/>
                  <b>Municipio:</b> {html.escape(str(row.get('municipio','')))}<br/>
                  <b>Colonia:</b> {html.escape(str(row.get('colonia','')))}<br/>
                  <b>Dirección:</b> {html.escape(str(row.get('direccion','')))}<br/>
                  <b>Observaciones origen:</b> {html.escape(str(row.get('observaciones','')))}<br/>
                  <b>Supervisor:</b> {html.escape(str(row.get('supervisor','')))}<br/>
                  <b>Nota supervisión:</b> {html.escape(str(row.get('nota_supervision','')))}<br/>
                  <b>Fecha revisión:</b> {html.escape(str(row.get('fecha_revision','')))}<br/>
                  {img_html}
                </div>
                ]]>
                """
                name = f"Fila {row_id} | D{row.get('distrito_local','')} S{row.get('seccion','')} | {status}"
                kml_parts.extend([
                    "<Placemark>",
                    f"<name>{kml_escape(name)}</name>",
                    f"<styleUrl>#{style}</styleUrl>",
                    f"<description>{desc}</description>",
                    "<Point>",
                    f"<coordinates>{float(row['longitud_mapa'])},{float(row['latitud_mapa'])},0</coordinates>",
                    "</Point>",
                    "</Placemark>",
                ])
            kml_parts.append("</Folder>")
        kml_parts.append("</Folder>")

    kml_parts.extend(["</Document>", "</kml>"])
    kml_text = "\n".join(kml_parts)

    buff = io.BytesIO()
    with zipfile.ZipFile(buff, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_text.encode("utf-8"))
        added = set()
        for row_id in valid["fila_excel"].dropna().astype(int).tolist():
            for img in image_files_for_row(row_id):
                arc = f"files/{img.name}"
                if arc not in added:
                    zf.write(img, arc)
                    added.add(arc)
    return buff.getvalue()


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig")


def whatsapp_share_link(df: pd.DataFrame) -> str:
    total = len(df)
    verificados = int((df["estatus"] == "Verificado").sum()) if "estatus" in df else 0
    pendientes = int((df["estatus"] == "Pendiente").sum()) if "estatus" in df else 0
    corregir = int((df["estatus"] == "Corregir ubicación").sum()) if "estatus" in df else 0
    retirar = int((df["estatus"] == "Retirar/Reponer lona").sum()) if "estatus" in df else 0
    texto = (
        "Resumen de supervisión de lonas:\n"
        f"Total mapeadas: {total}\n"
        f"Verificadas: {verificados}\n"
        f"Pendientes: {pendientes}\n"
        f"Corregir ubicación: {corregir}\n"
        f"Retirar/Reponer: {retirar}"
    )
    import urllib.parse
    return "https://wa.me/?text=" + urllib.parse.quote(texto)


# -----------------------------
# Carga de datos
# -----------------------------
raw = load_csv(MAPEABLES_CSV)
pendientes = load_csv(PENDIENTES_CSV)
reviews = load_reviews()
df = apply_reviews(raw, reviews)

st.title("🗺️ Supervisión de Lonas")
st.caption("Mapa operativo para validar ubicación, evidencia y estatus de lonas. Datos precargados desde el reporte procesado.")

if df.empty:
    st.error("No se encontraron datos mapeables. Verifica que exista data/lonas_mapeables.csv.")
    st.stop()

# -----------------------------
# Sidebar: filtros
# -----------------------------
st.sidebar.header("Filtros")
all_distritos = sorted(df["distrito_local"].dropna().astype(str).unique().tolist(), key=lambda x: (len(x), x))
sel_distritos = st.sidebar.multiselect("Distrito local", all_distritos, default=all_distritos)

seccion_source = df[df["distrito_local"].astype(str).isin(sel_distritos)] if sel_distritos else df
all_secciones = sorted(seccion_source["seccion"].dropna().astype(str).unique().tolist(), key=lambda x: (len(x), x))
sel_secciones = st.sidebar.multiselect("Sección", all_secciones)
sel_estatus = st.sidebar.multiselect("Estatus", STATUS_OPTIONS, default=[])
query = st.sidebar.text_input("Buscar", placeholder="Colonia, dirección, sección...")

filtered = filter_df(df, sel_distritos, sel_secciones, sel_estatus, query)

st.sidebar.divider()
st.sidebar.markdown("### Acciones rápidas")
st.sidebar.link_button("Compartir resumen por WhatsApp", whatsapp_share_link(filtered))
st.sidebar.download_button(
    "Descargar revisión filtrada CSV",
    dataframe_to_csv_bytes(filtered),
    file_name="revision_lonas_filtrada.csv",
    mime="text/csv",
)

# -----------------------------
# KPIs
# -----------------------------
col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Registros mapeados", f"{len(df)}")
col2.metric("En filtro", f"{len(filtered)}")
col3.metric("Verificados", f"{int((df['estatus'] == 'Verificado').sum())}")
col4.metric("Pendientes", f"{int((df['estatus'] == 'Pendiente').sum())}")
col5.metric("Sin coordenada", f"{len(pendientes)}")

# -----------------------------
# Tabs
# -----------------------------
tab_map, tab_review, tab_table, tab_pending, tab_export, tab_help = st.tabs([
    "Mapa",
    "Supervisión",
    "Tabla",
    "Pendientes sin coordenada",
    "Exportar",
    "Guía rápida",
])

with tab_map:
    c1, c2 = st.columns([3, 1])
    with c2:
        st.subheader("Leyenda")
        st.markdown("🟦 Pendiente  \n🟩 Verificado  \n🟧 Corregir ubicación  \n🟥 Retirar/Reponer / No localizada")
        st.info("Puedes filtrar por distrito, sección, estatus o búsqueda desde el panel izquierdo.")
        if not filtered.empty:
            st.write("**Distribución por estatus**")
            st.dataframe(filtered["estatus"].value_counts().rename_axis("estatus").reset_index(name="total"), hide_index=True)
    with c1:
        selected_for_map = st.session_state.get("selected_row_id")
        m = make_map(filtered, selected_for_map)
        st_folium(m, width=1200, height=650, returned_objects=[])

with tab_review:
    st.subheader("Revisión individual")
    if filtered.empty:
        st.warning("No hay registros con los filtros actuales.")
    else:
        filtered_options = filtered.sort_values(["distrito_local", "seccion", "fila_excel"]).copy()
        option_labels = {
            int(row.fila_excel): f"Fila {int(row.fila_excel)} | D{row.distrito_local} S{row.seccion} | {row.colonia} | {row.direccion[:55]}"
            for _, row in filtered_options.iterrows()
        }
        default_id = st.session_state.get("selected_row_id")
        ids = list(option_labels.keys())
        default_index = ids.index(default_id) if default_id in ids else 0
        selected_id = st.selectbox(
            "Selecciona el registro a revisar",
            ids,
            index=default_index,
            format_func=lambda x: option_labels.get(x, str(x)),
        )
        st.session_state["selected_row_id"] = selected_id
        row = df[df["fila_excel"].astype(int) == int(selected_id)].iloc[0]
        key = str(int(selected_id))
        current_review = reviews.get(key, {})

        left, right = st.columns([1.15, 1])
        with left:
            st.markdown(f"### Fila Excel {selected_id}")
            st.write(f"**Distrito local:** {row.get('distrito_local','')}  |  **Sección:** {row.get('seccion','')}")
            st.write(f"**Colonia:** {row.get('colonia','')}")
            st.write(f"**Dirección:** {row.get('direccion','')}")
            st.write(f"**Observaciones origen:** {row.get('observaciones','')}")
            if str(row.get("link_maps", "")):
                st.link_button("Abrir link original de Google Maps", str(row.get("link_maps")))

            imgs = image_files_for_row(selected_id)
            if imgs:
                st.markdown("**Evidencia fotográfica**")
                for img in imgs[:3]:
                    st.image(str(img), caption=img.name, use_container_width=True)
            else:
                st.warning("No se encontró imagen de evidencia para este registro.")

        with right:
            with st.form("form_revision"):
                estatus_actual = current_review.get("estatus", row.get("estatus", "Pendiente")) or "Pendiente"
                estatus = st.selectbox("Estatus de supervisión", STATUS_OPTIONS, index=STATUS_OPTIONS.index(estatus_actual) if estatus_actual in STATUS_OPTIONS else 0)
                supervisor = st.text_input("Supervisor", value=current_review.get("supervisor", ""), placeholder="Nombre de quien revisa")
                nota = st.text_area("Nota de supervisión", value=current_review.get("nota_supervision", ""), height=120)

                st.markdown("**Corrección opcional de coordenadas**")
                st.caption("Déjalas vacías si la ubicación original es correcta.")
                lat_corr = st.text_input("Latitud corregida", value=str(current_review.get("latitud_corregida", "") or ""))
                lon_corr = st.text_input("Longitud corregida", value=str(current_review.get("longitud_corregida", "") or ""))

                guardar = st.form_submit_button("Guardar revisión", use_container_width=True)
                if guardar:
                    # Validación básica de coordenadas si capturaron algo
                    lat_val = lat_corr.strip()
                    lon_val = lon_corr.strip()
                    if (lat_val and not lon_val) or (lon_val and not lat_val):
                        st.error("Captura latitud y longitud corregidas, o deja ambas vacías.")
                    else:
                        coord_ok = True
                        if lat_val and lon_val:
                            try:
                                lat_f = float(lat_val)
                                lon_f = float(lon_val)
                                if not (-90 <= lat_f <= 90 and -180 <= lon_f <= 180):
                                    coord_ok = False
                            except Exception:
                                coord_ok = False
                        if not coord_ok:
                            st.error("Las coordenadas corregidas no son válidas.")
                        else:
                            reviews[key] = {
                                "estatus": estatus,
                                "supervisor": supervisor.strip(),
                                "nota_supervision": nota.strip(),
                                "latitud_corregida": lat_val,
                                "longitud_corregida": lon_val,
                                "fecha_revision": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            }
                            save_reviews(reviews)
                            st.success("Revisión guardada. Actualiza la página o cambia de pestaña para ver el mapa actualizado.")
                            st.rerun()

            st.markdown("**Vista rápida del punto**")
            mini = apply_reviews(df[df["fila_excel"].astype(int) == int(selected_id)], reviews)
            st_folium(make_map(mini, selected_id), width=600, height=300, returned_objects=[])

with tab_table:
    st.subheader("Tabla filtrada")
    show_cols = [
        "fila_excel", "fecha", "municipio", "distrito_local", "seccion", "colonia", "direccion",
        "lonas_colocadas", "meta", "avance", "estatus", "supervisor", "nota_supervision", "fecha_revision",
        "latitud_mapa", "longitud_mapa", "observaciones", "link_maps",
    ]
    show_cols = [c for c in show_cols if c in filtered.columns]
    st.dataframe(filtered[show_cols].sort_values(["distrito_local", "seccion", "fila_excel"]), use_container_width=True, hide_index=True)

with tab_pending:
    st.subheader("Registros pendientes sin coordenada directa")
    st.caption("Estos registros traen links cortos de Google Maps o no contienen latitud/longitud directa. Hay que resolverlos o capturar coordenadas manualmente.")
    if pendientes.empty:
        st.success("No hay pendientes sin coordenada.")
    else:
        st.dataframe(pendientes, use_container_width=True, hide_index=True)
        st.download_button(
            "Descargar pendientes CSV",
            dataframe_to_csv_bytes(pendientes),
            file_name="lonas_pendientes_sin_coordenada.csv",
            mime="text/csv",
        )

with tab_export:
    st.subheader("Exportaciones")
    st.write("Descarga los avances de supervisión y genera un KMZ actualizado con los estatus y coordenadas corregidas.")

    export_all = st.checkbox("Exportar todos los registros mapeados", value=True)
    export_df = df if export_all else filtered

    c1, c2, c3 = st.columns(3)
    with c1:
        st.download_button(
            "CSV de supervisión",
            dataframe_to_csv_bytes(export_df),
            file_name="supervision_lonas.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with c2:
        st.download_button(
            "JSON de revisiones",
            json.dumps(reviews, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name="revisiones_lonas.json",
            mime="application/json",
            use_container_width=True,
        )
    with c3:
        kmz_bytes = build_kmz_bytes(export_df)
        st.download_button(
            "KMZ actualizado",
            kmz_bytes,
            file_name="lonas_supervision_actualizado.kmz",
            mime="application/vnd.google-earth.kmz",
            use_container_width=True,
        )

    st.info("En Streamlit Cloud el archivo JSON local puede ser temporal. Para uso formal multiusuario conviene conectar Supabase, Firebase o una base SQLite persistente en servidor propio.")

with tab_help:
    st.subheader("Guía rápida de uso")
    st.markdown(
        """
        **Flujo recomendado:**

        1. Filtra por distrito local, sección o colonia.
        2. Revisa el punto en el mapa y abre la evidencia fotográfica.
        3. Entra a **Supervisión**, selecciona la fila y marca el estatus.
        4. Si la ubicación está mal, captura latitud y longitud corregidas.
        5. Exporta CSV/JSON/KMZ actualizado desde la pestaña **Exportar**.

        **Estatus sugeridos:**

        - **Pendiente:** aún no revisado.
        - **Verificado:** ubicación y evidencia correctas.
        - **Corregir ubicación:** se detectó que el punto requiere ajuste.
        - **Retirar/Reponer lona:** hay incidencia física con la lona.
        - **No localizada:** no se encontró en campo.

        **Para compartir por WhatsApp:** usa el botón del panel izquierdo. Lo ideal es desplegar esta app en Streamlit Cloud y compartir el enlace.
        """
    )
