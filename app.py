import base64
import html
import json
import math
from datetime import datetime
from io import StringIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="EcoCampo | Monitor Ambiental",
    page_icon="",
    layout="centered",
)

# Si tienes una foto propia para el banner interno, pon su nombre aquí (ej. "campo.jpg").
# Con None se usa la escena ambiental geométrica incluida en este archivo.
FOTO_PORTADA = None

# ===============================================================
# PERSISTENCIA COMPARTIDA EN GITHUB (CSV EN EL REPOSITORIO)
# ===============================================================
COLUMNAS = [
    "Fecha", "Responsable", "Punto", "Coordenadas", "pH", "Temperatura_C",
    "Oxigeno_Disuelto_mgL", "Turbidez_NTU", "Observacion",
]

DATOS_INICIALES = [
    {
        "Fecha": "2026-12-10 09:30",
        "Responsable": "Equipo Campo",
        "Punto": "Punto 1 - Cuenca Alta",
        "Coordenadas": "-10.574, -75.402",
        "pH": 7.2,
        "Temperatura_C": 16.5,
        "Oxigeno_Disuelto_mgL": 8.1,
        "Turbidez_NTU": 4.5,
        "Observacion": "Agua clara, cobertura ribereña conservada",
    },
    {
        "Fecha": "2026-12-11 11:15",
        "Responsable": "Equipo Campo",
        "Punto": "Punto 2 - Puente Sector Medio",
        "Coordenadas": "-10.581, -75.410",
        "pH": 6.8,
        "Temperatura_C": 18.2,
        "Oxigeno_Disuelto_mgL": 6.9,
        "Turbidez_NTU": 14.0,
        "Observacion": "Ligera turbidez tras lluvia nocturna",
    },
    {
        "Fecha": "2026-12-12 14:00",
        "Responsable": "Equipo Campo",
        "Punto": "Punto 3 - Zona Baja",
        "Coordenadas": "-10.590, -75.418",
        "pH": 8.7,
        "Temperatura_C": 20.4,
        "Oxigeno_Disuelto_mgL": 4.8,
        "Turbidez_NTU": 28.5,
        "Observacion": "Aporte de sedimentos y descarga local",
    },
]


def _github_config():
    token = st.secrets.get("GITHUB_TOKEN", "")
    repo = st.secrets.get("GITHUB_REPO", "")
    branch = st.secrets.get("GITHUB_BRANCH", "main")
    csv_path = st.secrets.get("GITHUB_CSV_PATH", "registros.csv")
    if token and repo:
        return token.strip(), repo.strip(), branch.strip(), csv_path.strip("/")
    return None


def _gh_request(method, url, token, payload=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "EcoCampo-Monitor-Streamlit",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalizar_df(df):
    df = df.copy()
    if "Responsable" not in df.columns:
        df["Responsable"] = "Equipo Campo"
    for col in COLUMNAS:
        if col not in df.columns:
            df[col] = ""
    return df[COLUMNAS]


def cargar_registros_compartidos():
    cfg = _github_config()
    if not cfg:
        return normalizar_df(pd.DataFrame(DATOS_INICIALES)), None, False

    token, repo, branch, csv_path = cfg
    url = f"https://api.github.com/repos/{repo}/contents/{quote(csv_path)}?ref={quote(branch)}"
    try:
        info = _gh_request("GET", url, token)
        sha = info.get("sha")
        contenido_b64 = info.get("content", "").replace("\n", "")
        csv_texto = base64.b64decode(contenido_b64).decode("utf-8-sig")
        df = pd.read_csv(StringIO(csv_texto))
        if df.empty:
            return normalizar_df(pd.DataFrame(DATOS_INICIALES)), sha, True
        return normalizar_df(df), sha, True
    except HTTPError as e:
        if e.code == 404:
            return normalizar_df(pd.DataFrame(DATOS_INICIALES)), None, True
        return normalizar_df(pd.DataFrame(DATOS_INICIALES)), None, False
    except (URLError, Exception):
        return normalizar_df(pd.DataFrame(DATOS_INICIALES)), None, False


def guardar_registros_compartidos(df, sha_actual, mensaje="Actualizar registros de monitoreo"):
    cfg = _github_config()
    if not cfg:
        return False, sha_actual, "Configura GITHUB_TOKEN y GITHUB_REPO en Secrets para guardar para todos."

    token, repo, branch, csv_path = cfg
    url = f"https://api.github.com/repos/{repo}/contents/{quote(csv_path)}"
    csv_bytes = normalizar_df(df).to_csv(index=False).encode("utf-8-sig")
    payload = {
        "message": mensaje,
        "content": base64.b64encode(csv_bytes).decode("ascii"),
        "branch": branch,
    }
    if sha_actual:
        payload["sha"] = sha_actual

    try:
        res = _gh_request("PUT", url, token, payload)
        nuevo_sha = (res.get("content") or {}).get("sha", sha_actual)
        return True, nuevo_sha, "Guardado en el repositorio compartido."
    except HTTPError as e:
        if e.code in (409, 422):
            try:
                info = _gh_request("GET", f"{url}?ref={quote(branch)}", token)
                payload["sha"] = info.get("sha")
                res = _gh_request("PUT", url, token, payload)
                nuevo_sha = (res.get("content") or {}).get("sha", payload.get("sha"))
                return True, nuevo_sha, "Guardado sincronizado en el repositorio compartido."
            except Exception as err2:
                return False, sha_actual, f"Error al sincronizar con GitHub: {err2}"
        return False, sha_actual, f"Error HTTP al guardar en GitHub ({e.code})."
    except (URLError, Exception) as err:
        return False, sha_actual, f"No se pudo conectar con GitHub: {err}"


# ===============================================================
# 1) PANTALLA DE ACCESO (oscura, con ondas de líneas)
# ===============================================================


def olas_svg():
    """Genera dos cintas de líneas finas (turquesa y roja) que se cruzan."""
    W, H = 1400, 800

    def cinta(n, color, y_base, amp, freq, fase, ancho, x0, x1, opacidad):
        trazos = []
        pasos = 64
        for i in range(n):
            t = i / (n - 1) - 0.5
            pts = []
            for k in range(pasos + 1):
                u = k / pasos
                env = math.sin(math.pi * u) ** 1.1
                theta = 2 * math.pi * freq * u + fase
                x = W * (x0 + (x1 - x0) * u)
                y = y_base + env * amp * math.sin(theta + t * 2.6) + t * ancho * env * math.cos(theta)
                pts.append(f"{x:.1f} {y:.1f}")
            trazos.append(
                f"<path d='M{' L'.join(pts)}' fill='none' stroke='{color}' "
                f"stroke-width='0.9' stroke-opacity='{opacidad}'/>"
            )
        return "".join(trazos)

    turquesa = cinta(44, "#5fd6cb", 470, 200, 1.15, 0.0, 150, 0.10, 1.05, 0.55)
    roja = cinta(44, "#e63946", 400, 175, 1.0, 2.5, 140, 0.22, 0.92, 0.60)
    return (
        f"<svg viewBox='0 0 {W} {H}' preserveAspectRatio='xMidYMid slice' xmlns='http://www.w3.org/2000/svg'>"
        f"{turquesa}{roja}</svg>"
    )


CSS_ACCESO = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@300;500;700;800&display=swap');

:root { color-scheme: dark; }

html, body, [class*="css"] {
  font-family: 'Montserrat', sans-serif;
  -webkit-text-fill-color: initial;
}

.stApp, [data-testid="stAppViewContainer"] {
  background: radial-gradient(ellipse at 70% 40%, #1a2240 0%, #121829 55%, #0d1220 100%) !important;
  color: #f8fafc !important;
}
header[data-testid="stHeader"] { background: transparent !important; }
#MainMenu, footer { visibility: hidden; }
.block-container { max-width: 1180px; padding-top: 1.4rem; position: relative; z-index: 1; }

.olas { position: fixed; inset: 0; z-index: 0; pointer-events: none; }
.olas svg { width: 100%; height: 100%; }

@keyframes entrada { from { opacity: 0; transform: translateY(16px); } to { opacity: 1; transform: none; } }

/* Barra superior */
.nav-acceso { display: flex; align-items: center; justify-content: space-between; margin-bottom: 4.2rem; }
.nav-marca { display: flex; align-items: center; gap: 12px; color: #ffffff !important; font-weight: 700; font-size: .95rem; }
.nav-logo {
  width: 46px; height: 46px; border-radius: 50%; background: #ffffff; color: #121829 !important;
  display: flex; align-items: center; justify-content: center; font-size: 1.4rem;
}
.nav-items { display: flex; align-items: center; gap: 26px; color: #e6ebf7 !important; font-size: .82rem; font-weight: 500; }
.nav-pildora {
  border: 1px solid rgba(255,255,255,.55); border-radius: 999px; padding: 7px 18px; color: #ffffff !important;
}

/* Texto principal */
.hero-acceso { animation: entrada .8s ease-out; }
.hero-t { font-size: 3.5rem; font-weight: 800; line-height: 1.05; color: #ffffff !important; margin: 0; }
.hero-s { font-size: 2.1rem; font-weight: 300; letter-spacing: .06em; color: #cbd5e1 !important; margin: .1rem 0 1.1rem; }
.hero-p { font-size: .88rem; line-height: 1.65; color: #cbd5e1 !important; max-width: 430px; margin: 0 0 1.6rem; }

/* Formulario */
[data-testid="stForm"] { background: transparent !important; border: none !important; padding: 0 !important; }
[data-testid="stWidgetLabel"] p, [data-testid="stWidgetLabel"] span {
  color: #e2e8f0 !important; font-size: .8rem !important; font-weight: 600 !important;
}
div[data-baseweb="input"], div[data-baseweb="base-input"] { background: transparent !important; }
div[data-baseweb="input"] {
  border: 1px solid rgba(255,255,255,.32) !important; border-radius: 999px !important;
  background: rgba(15,23,42,.78) !important;
}
div[data-baseweb="input"]:focus-within { border-color: #5fd6cb !important; }
div[data-baseweb="input"] input {
  color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
  background-color: transparent !important; padding-left: 18px !important;
}
div[data-baseweb="input"] input::placeholder {
  color: #94a3b8 !important; -webkit-text-fill-color: #94a3b8 !important; opacity: 1 !important;
}
[data-testid="stNumberInput"] button { color: #e2e8f0 !important; background: transparent !important; }

[data-testid="stFormSubmitButton"] > button {
  background: #ffffff !important; color: #121829 !important; -webkit-text-fill-color: #121829 !important;
  border: none !important; border-radius: 999px !important; font-weight: 700 !important;
  padding: .55rem 2.2rem !important; transition: transform .2s ease, box-shadow .2s ease !important;
}
[data-testid="stFormSubmitButton"] > button:hover {
  transform: translateY(-2px); box-shadow: 0 10px 24px -8px rgba(95,214,203,.55) !important;
}
[data-testid="stAlert"] {
  border-radius: 14px !important;
  background-color: #065f46 !important;
  border: 1px solid #34d399 !important;
}
[data-testid="stAlert"] *, [data-testid="stAlert"] p, [data-testid="stAlert"] div {
  color: #ffffff !important; -webkit-text-fill-color: #ffffff !important; font-weight: 400 !important;
}

@media (max-width: 760px) {
  .nav-items { display: none; }
  .nav-acceso { margin-bottom: 2.2rem; }
  .hero-t { font-size: 2.45rem; }
  .hero-s { font-size: 1.45rem; }
  .hero-p { font-size: .9rem; color: #e2e8f0 !important; }
  .olas { opacity: .45; }
}
</style>
"""

HTML_NAV = """
<div class="nav-acceso"><div class="nav-marca"><div class="nav-logo">🌿</div><span>EcoCampo</span></div><div class="nav-items"><span>Registro</span><span>Monitoreo</span><span>Exportar</span><span class="nav-pildora">📍 Georreferencia</span></div></div>
"""

HTML_HERO = """
<div class="hero-acceso"><p class="hero-t">EcoCampo</p><p class="hero-s">monitor ambiental</p><p class="hero-p">Registra puntos de muestreo, evalúa la calidad del agua y exporta tus datos desde el celular o la computadora.</p></div>
"""

# ---------------------------------------------------------------
# ESTADO DE SESIÓN Y ACCESO
# ---------------------------------------------------------------
if "entrar_app" not in st.session_state:
    st.session_state.entrar_app = False
if "nombre_usuario" not in st.session_state:
    st.session_state.nombre_usuario = ""
if "edad_usuario" not in st.session_state:
    st.session_state.edad_usuario = 20

if not st.session_state.entrar_app:
    st.markdown(
        CSS_ACCESO + f"<div class='olas'>{olas_svg()}</div>" + HTML_NAV,
        unsafe_allow_html=True,
    )

    izq, _ = st.columns([1.2, 1])
    with izq:
        st.markdown(HTML_HERO, unsafe_allow_html=True)
        with st.form("form_portada_acceso"):
            col_n, col_e = st.columns([2, 1])
            with col_n:
                nombre = st.text_input("Nombre", placeholder="Escribe tu nombre")
            with col_e:
                edad = st.number_input(
                    "Edad", min_value=1, max_value=120, value=st.session_state.edad_usuario, step=1
                )
            entrar = st.form_submit_button("Entrar")

        if entrar:
            if not nombre.strip():
                st.error("Escribe tu nombre para entrar.")
            else:
                st.session_state.nombre_usuario = nombre.strip()
                st.session_state.edad_usuario = int(edad)
                st.session_state.entrar_app = True
                st.rerun()

    st.stop()

# ===============================================================
# 2) APP (después de entrar)
# ===============================================================

ESCENA_DERECHA_SVG = """
<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 700 420' preserveAspectRatio='xMidYMid slice'>
  <defs>
    <linearGradient id='sky' x1='0' y1='0' x2='1' y2='1'>
      <stop offset='0%' stop-color='#10b981'/>
      <stop offset='55%' stop-color='#047857'/>
      <stop offset='100%' stop-color='#064e3b'/>
    </linearGradient>
    <linearGradient id='water' x1='0' y1='0' x2='1' y2='0'>
      <stop offset='0%' stop-color='#34d399'/>
      <stop offset='100%' stop-color='#6ee7b7'/>
    </linearGradient>
  </defs>
  <rect width='700' height='420' fill='url(#sky)'/>
  <circle cx='530' cy='110' r='68' fill='#a7f3d0' opacity='0.28'/>
  <polygon points='120,420 290,175 460,420' fill='#065f46' opacity='0.85'/>
  <polygon points='310,420 510,130 700,420' fill='#022c22' opacity='0.72'/>
  <path d='M0 325 Q180 285 350 325 T700 315 L700 420 L0 420 Z' fill='url(#water)' opacity='0.88'/>
  <path d='M0 355 Q210 325 410 358 T700 350 L700 420 L0 420 Z' fill='#064e3b' opacity='0.65'/>
  <polygon points='465,65 515,92 482,135' fill='#ffffff' opacity='0.22'/>
  <polygon points='185,115 225,135 198,172' fill='#a7f3d0' opacity='0.25'/>
  <g stroke='#ecfdf5' stroke-width='3' opacity='0.65'>
    <line x1='380' y1='85' x2='380' y2='107'/>
    <line x1='369' y1='96' x2='391' y2='96'/>
  </g>
</svg>
"""


def fondo_portada(foto):
    if foto and Path(foto).exists():
        ext = Path(foto).suffix.lower().strip(".")
        ext = "jpeg" if ext in ("jpg", "") else ext
        datos = base64.b64encode(Path(foto).read_bytes()).decode()
        return f"data:image/{ext};base64,{datos}"
    return "data:image/svg+xml;utf8," + quote(" ".join(ESCENA_DERECHA_SVG.split()))


nombre_seguro = html.escape(st.session_state.nombre_usuario)

st.markdown(
    f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@700;800;900&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap');

:root {{ color-scheme: light; }}

html, body, [class*="css"] {{
  font-family: 'Plus Jakarta Sans', sans-serif;
  color: #0f2419 !important;
  -webkit-text-fill-color: initial;
}}
h1, h2, h3, h4, h5 {{
  font-family: 'Montserrat', sans-serif !important;
  color: #064e3b !important;
  -webkit-text-fill-color: #064e3b !important;
}}

#MainMenu, footer {{ visibility: hidden; }}
.block-container {{ padding-top: 1.5rem; max-width: 820px; }}

.stApp, [data-testid="stAppViewContainer"] {{
  background: linear-gradient(180deg, #ecfdf5 0%, #f8fafc 45%, #f1f5f9 100%) !important;
  color: #0f2419 !important;
}}
header[data-testid="stHeader"] {{
  background: rgba(236, 253, 245, 0.88) !important;
}}

p, label, span, li, [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * {{
  color: #1e293b !important;
  -webkit-text-fill-color: #1e293b !important;
}}
[data-testid="stWidgetLabel"] p, [data-testid="stWidgetLabel"] span {{
  color: #0f2419 !important;
  -webkit-text-fill-color: #0f2419 !important;
  font-weight: 600 !important;
}}

/* Avisos con letra blanca y sin negrita */
[data-testid="stAlert"] {{
  border-radius: 14px !important;
  background-color: #065f46 !important;
  border: 1px solid #34d399 !important;
}}
[data-testid="stAlert"] *, [data-testid="stAlert"] p, [data-testid="stAlert"] div {{
  color: #ffffff !important;
  -webkit-text-fill-color: #ffffff !important;
  font-weight: 400 !important;
}}

/* Tabla y gráficos */
[data-testid="stDataFrame"] {{
  border-radius: 14px !important;
  overflow: hidden !important;
  border: 1px solid #cbd5e1 !important;
}}
[data-testid="stVegaLiteChart"] {{
  background: #ffffff !important;
  border: 1px solid #bbf7d0 !important;
  border-radius: 14px !important;
  padding: 8px !important;
}}

@keyframes aparecerBanner {{
  from {{ opacity: 0; transform: translateY(14px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}

@keyframes pulsoSuave {{
  0%, 100% {{ transform: translateY(0px); }}
  50% {{ transform: translateY(-3px); }}
}}

/* Banner estilo afiche con corte angular */
.banner-campo {{
  position: relative;
  display: grid;
  grid-template-columns: 1.18fr 0.82fr;
  min-height: 290px;
  border-radius: 22px;
  overflow: hidden;
  background: linear-gradient(135deg, #022c22 0%, #064e3b 68%, #047857 100%);
  box-shadow: 0 20px 38px -18px rgba(6, 78, 59, 0.55);
  margin-bottom: 1.5rem;
  border: 1px solid rgba(167, 243, 208, 0.35);
  animation: aparecerBanner 0.75s ease-out;
}}

.banner-izq {{
  position: relative;
  z-index: 2;
  padding: 26px 28px 24px 30px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  background: linear-gradient(105deg, #022c22 0%, #064e3b 86%, rgba(6,78,59,0.92) 100%);
  clip-path: polygon(0 0, 100% 0, 88% 100%, 0 100%);
}}

.banner-marca {{
  font-size: 0.76rem;
  font-weight: 800;
  letter-spacing: 1.6px;
  text-transform: uppercase;
  color: #6ee7b7 !important;
  -webkit-text-fill-color: #6ee7b7 !important;
}}

.banner-kicker {{
  font-size: 0.92rem;
  font-weight: 800;
  letter-spacing: 1.2px;
  text-transform: uppercase;
  color: #34d399 !important;
  -webkit-text-fill-color: #34d399 !important;
  margin-top: 8px;
}}

.banner-titulo {{
  font-family: 'Montserrat', sans-serif !important;
  font-size: 2.15rem;
  font-weight: 900;
  line-height: 1.03;
  color: #ffffff !important;
  -webkit-text-fill-color: #ffffff !important;
  margin: 4px 0 10px 0;
  text-transform: uppercase;
}}

.banner-texto {{
  font-size: 0.88rem;
  line-height: 1.45;
  color: #ecfdf5 !important;
  -webkit-text-fill-color: #ecfdf5 !important;
  margin: 0;
  max-width: 390px;
}}

.banner-pie-izq {{
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 0.78rem;
  font-weight: 700;
  margin-top: 14px;
}}
.banner-pie-izq span {{
  color: #a7f3d0 !important;
  -webkit-text-fill-color: #a7f3d0 !important;
}}

.banner-der {{
  position: relative;
  min-height: 290px;
  background-image:
    linear-gradient(135deg, rgba(16, 185, 129, 0.25) 0%, rgba(2, 44, 34, 0.45) 100%),
    url("{fondo_portada(FOTO_PORTADA)}");
  background-size: cover;
  background-position: center;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  align-items: flex-end;
  padding: 20px 22px;
}}

.banner-franja-acento {{
  position: absolute;
  top: 0;
  bottom: 0;
  left: -18px;
  width: 34px;
  background: linear-gradient(180deg, #34d399 0%, #10b981 100%);
  transform: skewX(-11deg);
  opacity: 0.92;
  z-index: 3;
}}

.banner-cta-sello {{
  position: relative;
  z-index: 4;
  text-align: right;
  background: rgba(2, 44, 34, 0.88);
  border: 1px solid rgba(110, 231, 183, 0.55);
  padding: 10px 14px;
  border-radius: 14px;
  backdrop-filter: blur(6px);
  animation: pulsoSuave 2.8s ease-in-out infinite;
}}

.banner-cta-sello .linea1 {{
  font-family: 'Montserrat', sans-serif;
  font-size: 0.98rem;
  font-weight: 900;
  color: #ffffff !important;
  -webkit-text-fill-color: #ffffff !important;
  line-height: 1.1;
}}

.banner-cta-sello .linea2 {{
  font-family: 'Montserrat', sans-serif;
  font-size: 0.85rem;
  font-weight: 800;
  color: #6ee7b7 !important;
  -webkit-text-fill-color: #6ee7b7 !important;
  margin-top: 2px;
}}

@media (max-width: 700px) {{
  .block-container {{ padding-left: 0.9rem !important; padding-right: 0.9rem !important; }}
  h5 {{ font-size: 1rem !important; }}
  .banner-campo {{
    grid-template-columns: 1fr;
    min-height: auto;
  }}
  .banner-izq {{
    clip-path: none;
    padding: 20px 18px;
  }}
  .banner-titulo {{
    font-size: 1.65rem;
  }}
  .banner-der {{
    min-height: 140px;
    align-items: center;
    justify-content: center;
  }}
  .banner-franja-acento {{
    display: none;
  }}
  .banner-cta-sello {{
    text-align: center;
  }}
}}

/* Pestañas */
.stTabs [data-baseweb="tab-list"] {{ gap: 6px; border-bottom: 1px solid #cbd5e1; }}
.stTabs [data-baseweb="tab"] {{
  padding: 10px 14px; font-weight: 700;
  color: #1e293b !important; -webkit-text-fill-color: #1e293b !important;
  border-radius: 10px 10px 0 0;
}}
.stTabs [aria-selected="true"] {{
  color: #065f46 !important; -webkit-text-fill-color: #065f46 !important;
  background: #d1fae5 !important;
}}
.stTabs [data-baseweb="tab-highlight"] {{ background-color: #059669 !important; height: 3px; }}

/* Formulario como tarjeta */
[data-testid="stForm"] {{
  background: #ffffff !important; border: 1px solid #bbf7d0 !important; border-radius: 18px;
  padding: 1.3rem 1.3rem .7rem; box-shadow: 0 10px 24px -16px rgba(6,78,59,.35);
}}
.stTextInput input, .stNumberInput input, .stTextArea textarea,
div[data-baseweb="input"] input, div[data-baseweb="textarea"] textarea {{
  background-color: #ffffff !important;
  color: #0f2419 !important;
  -webkit-text-fill-color: #0f2419 !important;
  border-radius: 12px !important;
}}
.stTextInput input::placeholder, .stTextArea textarea::placeholder,
div[data-baseweb="input"] input::placeholder, div[data-baseweb="textarea"] textarea::placeholder {{
  color: #64748b !important;
  -webkit-text-fill-color: #64748b !important;
  opacity: 1 !important;
}}
div[data-baseweb="input"], div[data-baseweb="textarea"] {{
  background-color: #ffffff !important;
  border-color: #cbd5e1 !important;
  border-radius: 12px !important;
}}

/* Botones */
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {{
  background: linear-gradient(135deg, #059669 0%, #064e3b 100%) !important;
  color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
  border: none !important; border-radius: 12px !important;
  font-weight: 700 !important; padding: .6rem 1.1rem !important;
  transition: transform .2s ease, box-shadow .2s ease !important;
}}
.stButton > button *, .stDownloadButton > button *, [data-testid="stFormSubmitButton"] > button * {{
  color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
}}
.stButton > button:hover, .stDownloadButton > button:hover, [data-testid="stFormSubmitButton"] > button:hover {{
  transform: translateY(-2px); box-shadow: 0 10px 20px -8px rgba(5,150,105,.5) !important;
}}

/* Métricas */
[data-testid="stMetric"] {{
  background: #ffffff !important; border: 1px solid #bbf7d0 !important; padding: 12px 14px;
  border-radius: 14px; box-shadow: 0 6px 16px -12px rgba(6,78,59,.35);
}}
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {{
  color: #334155 !important; -webkit-text-fill-color: #334155 !important;
}}
[data-testid="stMetricValue"], [data-testid="stMetricValue"] * {{
  color: #064e3b !important; -webkit-text-fill-color: #064e3b !important;
}}
</style>

<div class="banner-campo">
  <div class="banner-izq">
    <div class="banner-marca">🌿 ECOCAMPO • MONITOREO AMBIENTAL</div>
    <div>
      <div class="banner-kicker">REGISTRO EN CAMPO</div>
      <div class="banner-titulo">MONITOR<br>AMBIENTAL</div>
      <p class="banner-texto">
        Bitácora digital interactiva para registrar estaciones, evaluar parámetros del agua, graficar resultados y exportar CSV desde móvil o PC.
      </p>
    </div>
    <div class="banner-pie-izq">
      <span>📍 Georreferencia</span>
      <span>💧 Calidad del agua</span>
      <span>📱 Acceso móvil</span>
    </div>
  </div>
  <div class="banner-der">
    <div class="banner-franja-acento"></div>
    <div class="banner-cta-sello">
      <div class="linea1">Hola, {nombre_seguro}</div>
      <div class="linea2">Listo para registrar</div>
    </div>
  </div>
</div>
""",
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------
# DATOS COMPARTIDOS EN SESIÓN + SINCRONIZACIÓN CON GITHUB
# ---------------------------------------------------------------
if "registros" not in st.session_state or "gh_sha" not in st.session_state:
    df_inicial, sha_inicial, gh_activo = cargar_registros_compartidos()
    st.session_state.registros = df_inicial
    st.session_state.gh_sha = sha_inicial
    st.session_state.gh_activo = gh_activo

c_info, c_btn1, c_btn2 = st.columns([2.2, 1, 1])
with c_info:
    st.caption(f"Sesión activa: {st.session_state.nombre_usuario} ({st.session_state.edad_usuario} años)")
    if st.session_state.get("gh_activo"):
        st.caption("☁️ Datos compartidos activos en GitHub (visibles para todos).")
    else:
        st.caption("💾 Modo sesión local (configura GitHub en Secrets para compartir para todos).")
with c_btn1:
    if st.button("Actualizar datos"):
        df_fresco, sha_fresco, gh_ok = cargar_registros_compartidos()
        st.session_state.registros = df_fresco
        st.session_state.gh_sha = sha_fresco
        st.session_state.gh_activo = gh_ok
        st.rerun()
with c_btn2:
    if st.button("Cambiar usuario"):
        st.session_state.entrar_app = False
        st.rerun()


def evaluar_estado(row):
    alertas = []
    if not (6.5 <= row["pH"] <= 8.5):
        alertas.append("pH fuera de rango (6.5–8.5)")
    if row["Oxigeno_Disuelto_mgL"] < 5.0:
        alertas.append("OD bajo (< 5.0 mg/L)")
    if row["Turbidez_NTU"] > 20.0:
        alertas.append("Turbidez elevada (> 20 NTU)")
    return "OK" if not alertas else " | ".join(alertas)


def parsear_coordenadas(texto):
    try:
        lat, lon = [float(x) for x in str(texto).split(",")]
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (ValueError, TypeError):
        pass
    return None


tab1, tab2, tab3 = st.tabs(["📝 Registro campo", "📊 Monitoreo y gráficos", "📂 Cargar / exportar"])

# ---------------------------------------------------------------
# PESTAÑA 1: REGISTRO
# ---------------------------------------------------------------
with tab1:
    st.subheader("Nuevo registro en campo")
    with st.form("form_campo", clear_on_submit=True):
        punto = st.text_input("Punto o estación de muestreo", placeholder="Ej. Quebrada Tigre - Punto 1")
        coordenadas = st.text_input("Coordenadas (Lat, Lon) o referencia", placeholder="Ej. -10.575, -75.401")

        col1, col2 = st.columns(2)
        with col1:
            ph = st.number_input("pH", min_value=0.0, max_value=14.0, value=7.0, step=0.1)
            od = st.number_input("Oxígeno disuelto (mg/L)", min_value=0.0, max_value=25.0, value=7.5, step=0.1)
        with col2:
            temp = st.number_input("Temperatura (°C)", min_value=-5.0, max_value=50.0, value=18.0, step=0.1)
            turb = st.number_input("Turbidez (NTU)", min_value=0.0, max_value=1000.0, value=5.0, step=0.5)

        observacion = st.text_area("Observaciones", placeholder="Color del agua, clima, actividad cercana…")
        guardar = st.form_submit_button("Guardar registro")

    if guardar:
        if not punto.strip():
            st.error("Escribe el nombre del punto de muestreo para guardar el registro.")
        else:
            nuevo = pd.DataFrame([{
                "Fecha": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "Responsable": f"{st.session_state.nombre_usuario} ({st.session_state.edad_usuario}a)",
                "Punto": punto.strip(),
                "Coordenadas": coordenadas.strip(),
                "pH": ph,
                "Temperatura_C": temp,
                "Oxigeno_Disuelto_mgL": od,
                "Turbidez_NTU": turb,
                "Observacion": observacion.strip(),
            }])
            actualizado = pd.concat([st.session_state.registros, nuevo], ignore_index=True)
            st.session_state.registros = normalizar_df(actualizado)

            ok_gh, nuevo_sha, msg_gh = guardar_registros_compartidos(
                st.session_state.registros,
                st.session_state.get("gh_sha"),
                mensaje=f"Registro de {punto.strip()} por {st.session_state.nombre_usuario}",
            )
            st.session_state.gh_sha = nuevo_sha
            st.session_state.gh_activo = ok_gh

            estado = evaluar_estado(nuevo.iloc[0])
            if estado == "OK":
                st.success("Registro guardado. Todos los parámetros están dentro de rango.")
            else:
                st.warning(f"Registro guardado con alertas: {estado}")

            if ok_gh:
                st.info(msg_gh)
            else:
                st.caption(msg_gh)

# ---------------------------------------------------------------
# PESTAÑA 2: MONITOREO
# ---------------------------------------------------------------
with tab2:
    if st.session_state.get("gh_activo"):
        df_sync, sha_sync, _ = cargar_registros_compartidos()
        st.session_state.registros = df_sync
        st.session_state.gh_sha = sha_sync

    df = st.session_state.registros.copy()
    st.subheader("Resumen de monitoreo")

    if df.empty:
        st.info("Aún no hay registros. Guarda el primero en la pestaña Registro campo.")
    else:
        df["Estado"] = df.apply(evaluar_estado, axis=1)
        con_alerta = int((df["Estado"] != "OK").sum())

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Registros", len(df))
        m2.metric("pH promedio", f"{df['pH'].mean():.1f}")
        m3.metric("OD promedio", f"{df['Oxigeno_Disuelto_mgL'].mean():.1f} mg/L")
        m4.metric("Con alertas", con_alerta)

        st.markdown("##### Registros")

        def resaltar(fila):
            if fila["Estado"] != "OK":
                estilo = "background-color: #4a1922; color: #fecdd3"
            else:
                estilo = "background-color: #162032; color: #f8fafc"
            return [estilo] * len(fila)

        st.dataframe(df.style.apply(resaltar, axis=1), hide_index=True, use_container_width=True)

        st.markdown("##### Oxígeno disuelto por punto")
        st.bar_chart(df.set_index("Punto")["Oxigeno_Disuelto_mgL"], color="#34d399")

        st.markdown("##### Turbidez por punto")
        st.bar_chart(df.set_index("Punto")["Turbidez_NTU"], color="#6ee7b7")

        puntos = [(parsear_coordenadas(c)) for c in df["Coordenadas"]]
        mapa = pd.DataFrame([p for p in puntos if p], columns=["lat", "lon"])
        if not mapa.empty:
            st.markdown("##### Ubicación de los puntos")
            st.map(mapa)

# ---------------------------------------------------------------
# PESTAÑA 3: CARGAR / EXPORTAR
# ---------------------------------------------------------------
with tab3:
    st.subheader("Cargar y exportar datos")

    archivo = st.file_uploader("Cargar registros desde un CSV", type="csv")
    if archivo is not None:
        try:
            cargado = pd.read_csv(archivo)
            faltan = [c for c in COLUMNAS if c not in cargado.columns and c != "Responsable"]
            if faltan:
                st.error("Al CSV le faltan estas columnas: " + ", ".join(faltan))
            else:
                if "Responsable" not in cargado.columns:
                    cargado["Responsable"] = f"{st.session_state.nombre_usuario} ({st.session_state.edad_usuario}a)"
                if st.button("Agregar los registros del archivo"):
                    combinado = pd.concat(
                        [st.session_state.registros, cargado[COLUMNAS]], ignore_index=True
                    )
                    st.session_state.registros = normalizar_df(combinado)
                    ok_gh, nuevo_sha, msg_gh = guardar_registros_compartidos(
                        st.session_state.registros,
                        st.session_state.get("gh_sha"),
                        mensaje=f"Importar {len(cargado)} registros CSV",
                    )
                    st.session_state.gh_sha = nuevo_sha
                    st.session_state.gh_activo = ok_gh
                    st.success(f"Se agregaron {len(cargado)} registros.")
                    if ok_gh:
                        st.info(msg_gh)
        except Exception:
            st.error("No se pudo leer el archivo. Verifica que sea un CSV válido.")

    st.markdown("##### Exportar")
    csv = st.session_state.registros.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "Descargar registros (CSV)",
        data=csv,
        file_name=f"ecocampo_{datetime.now():%Y%m%d_%H%M}.csv",
        mime="text/csv",
    )
