import os
import sys
import logging
from pathlib import Path

# Garante que a raiz do projeto esteja no sys.path mesmo se o Streamlit for executado de dentro da pasta app/
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

LOG_FILE_PATH = ROOT_DIR / "logs" / "nockit.log"
HISTORY_DIR_PATH = ROOT_DIR / "historico_exclusoes"


def configure_web_logging() -> None:
    """Garante que todas as operações da interface Web sejam gravadas em logs/nockit.log."""
    LOG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    app_logger = logging.getLogger("nockit")
    app_logger.setLevel(logging.DEBUG)
    has_file_handler = any(
        isinstance(h, logging.FileHandler)
        and Path(getattr(h, "baseFilename", "")).resolve() == LOG_FILE_PATH.resolve()
        for h in app_logger.handlers
    )
    if not has_file_handler:
        fh = logging.FileHandler(LOG_FILE_PATH, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
        )
        app_logger.addHandler(fh)


configure_web_logging()

import streamlit as st
import pandas as pd
from datetime import datetime

import importlib

try:
    from app.config import CleanupSettings, update_env_file
except ImportError:
    # Se o processo do Streamlit estava aberto em segundo plano com cache antigo na memória, força o recarregamento
    import app.config
    importlib.reload(app.config)
    from app.config import CleanupSettings, update_env_file

from app.models import OltTarget, CleanupCandidate, CleanupResult
from app.excel_manager import (
    create_template_excel,
    read_olts_from_excel,
    export_cleanup_report_excel,
)
from app.backup_manager import BackupManager
from app.cleaner import MultiOltCoordinator, OntCleaner

st.set_page_config(
    page_title="NocKit - Ferramentas para NOC (Huawei GPON)",
    page_icon="🌐",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _apply_streamlit_theme(is_dark: bool) -> bool:
    """Atualiza o tema nativo do Streamlit em memória sem sujar arquivos rastreados pelo Git."""
    desired_base = "dark" if is_dark else "light"
    palette = (
        {
            "theme.base": "dark",
            "theme.primaryColor": "#3B82F6",
            "theme.backgroundColor": "#0E1117",
            "theme.secondaryBackgroundColor": "#161B26",
            "theme.textColor": "#F1F5F9",
        }
        if is_dark
        else {
            "theme.base": "light",
            "theme.primaryColor": "#1F497D",
            "theme.backgroundColor": "#FFFFFF",
            "theme.secondaryBackgroundColor": "#F4F6F9",
            "theme.textColor": "#1E293B",
        }
    )
    changed = st._config.get_option("theme.base") != desired_base
    if changed:
        for opt_key, opt_val in palette.items():
            st._config.set_option(opt_key, opt_val)
    return changed


if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = os.getenv("UI_THEME", "dark").strip().lower() != "light"

if _apply_streamlit_theme(st.session_state.dark_mode):
    st.rerun()

_header_color = "#60A5FA" if st.session_state.dark_mode else "#1F497D"
_sub_color = "#94A3B8" if st.session_state.dark_mode else "#555555"
_metric_bg = "#161B26" if st.session_state.dark_mode else "#f8f9fa"
_metric_border = "#3B82F6" if st.session_state.dark_mode else "#1F497D"

# Custom Styling
st.markdown(
    f"""
    <style>
    /* Oculta completamente vestígios do Streamlit (Botão Deploy, menu três pontos, cabeçalho e rodapé) */
    #MainMenu {{visibility: hidden !important; display: none !important;}}
    footer {{visibility: hidden !important; display: none !important;}}
    header[data-testid="stHeader"] {{visibility: hidden !important; height: 0 !important; margin: 0 !important; padding: 0 !important;}}
    .stDeployButton {{display: none !important; visibility: hidden !important;}}
    [data-testid="stToolbar"] {{display: none !important; visibility: hidden !important;}}
    [data-testid="stToolbarActions"] {{display: none !important; visibility: hidden !important;}}
    [data-testid="stDecoration"] {{display: none !important; visibility: hidden !important;}}
    [data-testid="stStatusWidget"] {{visibility: hidden !important; display: none !important;}}
    .stAppToolbar {{display: none !important; visibility: hidden !important;}}

    /* Reduz o espaçamento superior deixado pelo cabeçalho oculto */
    .block-container {{
        padding-top: 2rem !important;
        padding-bottom: 2rem !important;
    }}

    .main-header {{
        font-size: 26px;
        font-weight: 700;
        color: {_header_color};
        margin-bottom: 5px;
    }}
    .sub-header {{
        font-size: 14px;
        color: {_sub_color};
        margin-bottom: 20px;
    }}
    .stButton>button {{
        border-radius: 6px;
        font-weight: 600;
    }}
    .metric-box {{
        background-color: {_metric_bg};
        border-left: 4px solid {_metric_border};
        padding: 12px;
        border-radius: 4px;
        margin-bottom: 10px;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

# Initialize Session State
if "candidates" not in st.session_state:
    st.session_state.candidates = []
if "targets" not in st.session_state:
    st.session_state.targets = []
if "results" not in st.session_state:
    st.session_state.results = []
if "excel_report_path" not in st.session_state:
    st.session_state.excel_report_path = None
if "session_rollback_path" not in st.session_state:
    st.session_state.session_rollback_path = None
if "scan_errors" not in st.session_state:
    st.session_state.scan_errors = []
if "rollback_status" not in st.session_state:
    st.session_state.rollback_status = {}
if "board_reports" not in st.session_state:
    st.session_state.board_reports = {}
if "js_assets" not in st.session_state:
    st.session_state.js_assets = []
if "history_txt_path" not in st.session_state:
    st.session_state.history_txt_path = None
if "last_cleanup_summary" not in st.session_state:
    st.session_state.last_cleanup_summary = None


def get_template_bytes():
    template_path = "modelo_olts.xlsx"
    if not os.path.exists(template_path):
        create_template_excel(template_path)
    with open(template_path, "rb") as f:
        return f.read()


# Sidebar: Configuration
st.sidebar.image("https://img.icons8.com/color/96/router.png", width=64)
sb_title_col, sb_theme_col = st.sidebar.columns([3, 2])
with sb_title_col:
    st.markdown("### NocKit")
with sb_theme_col:
    st.write("")
    dark_choice = st.toggle(
        "🌙 Escuro",
        value=st.session_state.dark_mode,
        help="Alternar entre Modo Escuro e Modo Claro",
    )

if dark_choice != st.session_state.dark_mode:
    st.session_state.dark_mode = dark_choice
    update_env_file({"UI_THEME": "dark" if dark_choice else "light"}, str(ROOT_DIR / ".env"))
    _apply_streamlit_theme(dark_choice)
    st.rerun()

MODULE_CLEANUP = "🧹 Limpeza de ONTs Offline"
MODULE_OPTICAL = "📶 Sinal Óptico da PON"
MODULE_CTO = "🔌 Levantamento de Cancelados (CTO)"
selected_module = st.sidebar.radio(
    "Módulo",
    [MODULE_CLEANUP, MODULE_OPTICAL, MODULE_CTO],
    key="nockit_module",
)
is_cleanup_module = selected_module == MODULE_CLEANUP
st.sidebar.divider()

# Limite Offline (somente no módulo de limpeza)
saved_time_val = int(float(os.getenv("CLEANUP_TIME_VALUE", "30")))
saved_time_unit = os.getenv("CLEANUP_TIME_UNIT", "Dias").capitalize()
unit_options = ["Dias", "Semanas", "Meses"]
unit_idx = unit_options.index(saved_time_unit) if saved_time_unit in unit_options else 0
time_val, time_unit = saved_time_val, unit_options[unit_idx]

if is_cleanup_module:
    st.sidebar.subheader("Limite Offline")
    col_val, col_unit = st.sidebar.columns([1, 1])
    with col_val:
        time_val = st.number_input("Quantidade", min_value=1, value=saved_time_val, step=1, format="%d")
    with col_unit:
        time_unit = st.selectbox("Unidade", unit_options, index=unit_idx)

cleanup_settings = CleanupSettings()
cleanup_settings.set_time_threshold(int(time_val), time_unit)

if is_cleanup_module:
    st.sidebar.info(
        f"⏱️ **Critério:** Equipamentos offline há **>= {int(cleanup_settings.days_offline_threshold)} dias**"
    )

# Connection Method
st.sidebar.subheader("Acesso à Rede")
saved_js_enabled = os.getenv("JUMPSERVER_ENABLED", "true").lower() in ("true", "1", "yes")
conn_default_idx = 0 if saved_js_enabled else 1

conn_method = st.sidebar.radio(
    "Método de Conexão",
    ["JumpServer (Bastion / PAM)", "SSH Direto nas OLTs", "Modo Demonstração (Simulado)"],
    index=conn_default_idx,
    help="O modo JumpServer conecta via Bastion SSH usando seu login corporativo, sem precisar de senhas de OLT na planilha.",
)

use_jumpserver = conn_method.startswith("JumpServer")
is_demo = conn_method.startswith("Modo Demonstração")

js_host = os.getenv("JUMPSERVER_HOST", "")
js_port = int(os.getenv("JUMPSERVER_PORT", "2222"))
js_user = ""
js_pass = ""
js_account = os.getenv("JUMPSERVER_ACCOUNT", "")

direct_user = ""
direct_pass = ""
direct_port = int(os.getenv("OLT_PORT", "22"))
direct_timeout = int(os.getenv("OLT_TIMEOUT", "30"))

save_js_clicked = False
save_direct_clicked = False

if use_jumpserver:
    st.sidebar.markdown("**Acesso JumpServer / Bastion:**")
    js_host = st.sidebar.text_input(
        "Host do JumpServer",
        value=js_host,
        placeholder="ex: jump.seuprovedor.com.br",
        help="Endereço IP ou hostname do servidor JumpServer / Bastion.",
    )
    col_u, col_p = st.sidebar.columns([1, 1])
    with col_u:
        js_user = st.sidebar.text_input(
            "Usuário",
            value="",
            placeholder="ex: seu.login",
            help="Seu login pessoal de acesso ao JumpServer (mantido apenas nesta sessão)",
        )
    with col_p:
        js_pass = st.sidebar.text_input(
            "Senha",
            type="password",
            value="",
            help="Sua senha de acesso ao JumpServer (nunca é salva em disco)",
        )
    with st.sidebar.expander("⚙️ Opções Avançadas do JumpServer", expanded=False):
        js_port = st.number_input("Porta SSH Bastion", value=js_port, step=1)
        js_account = st.text_input(
            "Conta de Sistema da OLT",
            value=js_account,
            placeholder="ex: auth.olt (opcional)",
            help="Nome da conta cadastrada no cofre do JumpServer para as OLTs (opcional se houver apenas uma cadastrada)",
        )
    st.sidebar.caption("🔐 Por segurança, usuário e senha ficam apenas na sessão atual do navegador e nunca são salvos em disco.")
    save_js_clicked = st.sidebar.button("💾 Salvar Parâmetros (sem senha)", use_container_width=True)
    save_msg_placeholder = st.sidebar.empty()

elif not is_demo:
    st.sidebar.markdown("**Credenciais SSH Direto da OLT:**")
    direct_user = st.sidebar.text_input(
        "Usuário Padrão",
        value="",
        placeholder="ex: admin",
        help="Usuário SSH para esta sessão (não é salvo em disco)",
    )
    direct_pass = st.sidebar.text_input(
        "Senha Padrão",
        type="password",
        value="",
        help="Senha SSH para esta sessão (nunca é salva em disco)",
    )
    with st.sidebar.expander("⚙️ Opções Avançadas SSH", expanded=False):
        direct_port = st.number_input("Porta SSH", value=direct_port, step=1)
        direct_timeout = st.number_input("Timeout (seg)", value=direct_timeout, step=5)

    st.sidebar.caption("🔐 Por segurança, usuário e senha ficam apenas na sessão atual do navegador e nunca são salvos em disco.")
    save_direct_clicked = st.sidebar.button("💾 Salvar Parâmetros (sem senha)", use_container_width=True)
    save_msg_placeholder = st.sidebar.empty()

# Segurança & Whitelist (somente no módulo de limpeza)
del_never = os.getenv("CLEANUP_DELETE_NEVER_CONNECTED", "false").lower() in ("true", "1", "yes")
whitelist_input = os.getenv("CLEANUP_WHITELIST", "VIP, DEDICADO, GOVERNO, EMPRESA, TESTE")
cleanup_settings.dry_run = True

if is_cleanup_module:
    st.sidebar.subheader("Segurança")
    mode_choice = st.sidebar.radio(
        "Modo de Operação",
        ["Simulação (Dry-Run)", "Deleção Real (OLT)"],
        index=0,
        help="No modo simulação, o sistema varre e simula todas as etapas sem enviar comandos destrutivos à OLT.",
    )
    cleanup_settings.dry_run = mode_choice.startswith("Simulação")

    del_never = st.sidebar.checkbox(
        "Deletar ONTs que nunca subiram",
        value=del_never,
        help="Se ativado, inclui ONTs provisionadas que nunca tiveram primeiro registro.",
    )

    whitelist_input = st.sidebar.text_input(
        "Whitelist (palavras protegidas)",
        value=whitelist_input,
        help="Separe por vírgula termos que impeçam a deleção caso estejam na descrição da ONT.",
    )
cleanup_settings.delete_never_connected = del_never
cleanup_settings.description_whitelist = [
    w.strip().upper() for w in whitelist_input.split(",") if w.strip()
]

# Handle Save Buttons after all sidebar inputs are defined (never persists credentials to disk)
if save_js_clicked:
    updates = {
        "JUMPSERVER_ENABLED": "true",
        "JUMPSERVER_HOST": js_host.strip(),
        "JUMPSERVER_PORT": str(int(js_port)),
        "JUMPSERVER_USER": "",
        "JUMPSERVER_PASSWORD": "",
        "JUMPSERVER_ACCOUNT": js_account.strip(),
        "CLEANUP_TIME_VALUE": str(int(time_val)),
        "CLEANUP_TIME_UNIT": time_unit,
        "CLEANUP_DELETE_NEVER_CONNECTED": str(del_never).lower(),
        "CLEANUP_WHITELIST": whitelist_input,
    }
    update_env_file(updates, str(ROOT_DIR / ".env"))
    save_msg_placeholder.success("✅ Parâmetros salvos (usuário e senha não são gravados em disco)!")

if save_direct_clicked:
    updates = {
        "JUMPSERVER_ENABLED": "false",
        "OLT_USERNAME": "",
        "OLT_PASSWORD": "",
        "OLT_PORT": str(int(direct_port)),
        "OLT_TIMEOUT": str(int(direct_timeout)),
        "CLEANUP_TIME_VALUE": str(int(time_val)),
        "CLEANUP_TIME_UNIT": time_unit,
        "CLEANUP_DELETE_NEVER_CONNECTED": str(del_never).lower(),
        "CLEANUP_WHITELIST": whitelist_input,
    }
    update_env_file(updates, str(ROOT_DIR / ".env"))
    save_msg_placeholder.success("✅ Parâmetros salvos (usuário e senha não são gravados em disco)!")


# Main Area
st.markdown('<div class="main-header">NocKit - Ferramentas para NOC (OLTs Huawei GPON)</div>', unsafe_allow_html=True)

if not is_cleanup_module:
    from app.noc_modules import ConnectionContext, render_cto_module, render_optical_module

    noc_ctx = ConnectionContext(
        use_jumpserver=use_jumpserver,
        is_demo=is_demo,
        js_host=js_host,
        js_port=int(js_port),
        js_user=js_user,
        js_pass=js_pass,
        js_account=js_account,
        direct_user=direct_user,
        direct_pass=direct_pass,
        direct_port=int(direct_port),
        root_dir=ROOT_DIR,
        log_file=LOG_FILE_PATH,
    )
    if selected_module == MODULE_OPTICAL:
        render_optical_module(noc_ctx)
    else:
        render_cto_module(noc_ctx)
    st.stop()

st.markdown(
    '<div class="sub-header">🧹 Limpeza de ONTs offline: varredura das OLTs, validação de login/contrato do cliente e exclusão segura com Rollback.</div>',
    unsafe_allow_html=True,
)

tab_scan, tab_review, tab_results, tab_logs = st.tabs(
    [
        "1. Importar & Varrer",
        "2. Revisar Clientes & Confirmar",
        "3. Relatório & Rollback",
        "4. Logs de Diagnóstico",
    ]
)

# ---------------- TAB 1: Importar & Varrer ----------------
with tab_scan:
    def _execute_scan_workflow(scan_targets: list) -> None:
        if use_jumpserver and not is_demo and (not js_host or not js_user or not js_pass):
            st.error("⚠️ Informe o Host, Usuário e Senha do JumpServer na barra lateral esquerda antes de iniciar a varredura.")
            return

        backup_mgr = BackupManager(cleanup_settings.backup_dir, history_dir=str(HISTORY_DIR_PATH))
        coordinator = MultiOltCoordinator(
            backup_manager=backup_mgr,
            settings=cleanup_settings,
            is_demo=is_demo,
            use_jumpserver=use_jumpserver,
            jumpserver_host=js_host,
            jumpserver_port=int(js_port),
            jumpserver_user=js_user,
            jumpserver_password=js_pass,
            jumpserver_account=js_account,
        )

        progress_bar = st.progress(0)
        status_text = st.empty()

        def update_progress(msg: str):
            status_text.text(msg)

        candidates = coordinator.scan_all(scan_targets, progress_callback=update_progress)
        st.session_state.targets = scan_targets
        st.session_state.candidates = candidates
        st.session_state.scan_errors = coordinator.scan_errors
        st.session_state.board_reports = coordinator.board_reports
        st.session_state.last_cleanup_summary = None
        progress_bar.progress(100)
        status_text.text("Varredura concluída!")

        if coordinator.scan_errors:
            for err in coordinator.scan_errors:
                st.error(f"❌ {err}")
            st.warning(
                "💡 Consulte a aba **'4. Logs de Diagnóstico'** (ou o arquivo `logs/nockit.log`) para ver o retorno detalhado do JumpServer/OLT."
            )

        if candidates:
            st.success(f"Varredura finalizada! **{len(candidates)} ONTs offline** encontradas.")
            st.info("Acesse a aba **'2. Revisar Clientes & Confirmar'** para verificar os logins e aprovar as deleções.")
        elif not coordinator.scan_errors:
            st.warning(
                "⚠️ A varredura terminou sem erros de conexão, mas **0 ONTs offline** atenderam aos critérios informados. "
                "Verifique a aba **'4. Logs de Diagnóstico'** para conferir os comandos executados na OLT."
            )

    if is_demo:
        st.warning("⚠️ Você ativou o Modo Demonstração (OLT Simulada). Você pode clicar abaixo para testar sem planilha real:")
        if st.button("🧪 Executar Varredura com OLT de Teste", type="primary"):
            mock_target = OltTarget(
                host="192.168.1.100",
                port=22,
                username="admin",
                password="mock",
                name="OLT Central (Simulada)",
                slot=1,
                port_gpon=0,
            )
            _execute_scan_workflow([mock_target])
    else:
        source_mode = "📊 Importar Planilha Excel (.xlsx)"
        if use_jumpserver:
            source_mode = st.radio(
                "Como deseja selecionar as OLTs?",
                [
                    "🔍 Buscar direto do JumpServer (sem planilha)",
                    "📊 Importar Planilha Excel (.xlsx)",
                ],
                horizontal=True,
            )

        if use_jumpserver and source_mode.startswith("🔍"):
            st.subheader("Seleção de OLTs direto do JumpServer")

            j_col1, j_col2 = st.columns([2, 1])
            with j_col1:
                js_query_hint = st.text_input(
                    "Filtro inicial na busca do JumpServer (opcional)",
                    value="",
                    placeholder="Deixe vazio para puxar todos os ativos ou digite ex: OLT",
                )
            with j_col2:
                st.write("")
                st.write("")
                load_js_btn = st.button("🔄 Carregar OLTs do JumpServer", type="primary", use_container_width=True)

            if load_js_btn:
                if not js_host or not js_user or not js_pass:
                    st.error("⚠️ Informe o Host, Usuário e Senha do JumpServer na barra lateral esquerda.")
                else:
                    from app.jumpserver_client import JumpServerOltClient

                    with st.spinner(f"Conectando ao JumpServer ({js_host}) e listando equipamentos disponíveis..."):
                        try:
                            js_client = JumpServerOltClient(
                                jumpserver_host=js_host,
                                jumpserver_port=int(js_port),
                                username=js_user,
                                password=js_pass,
                                system_user=js_account,
                                timeout=30,
                            )
                            assets = js_client.list_assets(search_filter=js_query_hint)
                            st.session_state.js_assets = assets
                            if assets:
                                st.success(f"✅ **{len(assets)} equipamento(s)** carregado(s) do JumpServer!")
                            else:
                                st.warning(
                                    "⚠️ Nenhum ativo foi identificado na resposta do JumpServer. "
                                    "Consulte a aba **'4. Logs de Diagnóstico'** para verificar o retorno do comando."
                                )
                        except Exception as e:
                            st.error(f"❌ Erro ao carregar OLTs do JumpServer: {e}")

            if st.session_state.js_assets:
                flt_c1, flt_c2 = st.columns([2, 1])
                with flt_c1:
                    local_asset_filter = st.text_input(
                        "Filtrar lista carregada (Nome / IP / Comentário)",
                        value="",
                        placeholder="ex: OLT, 10.10., CENTRO...",
                    ).strip().lower()
                with flt_c2:
                    st.write("")
                    st.write("")
                    only_olt_name = st.checkbox("Apenas com 'OLT' no nome", value=False)

                filtered_assets = []
                for a in st.session_state.js_assets:
                    haystack = f"{a.get('name', '')} {a.get('address', '')} {a.get('comment', '')}".lower()
                    if only_olt_name and "olt" not in (a.get("name", "") + " " + a.get("comment", "")).lower():
                        continue
                    if local_asset_filter and local_asset_filter not in haystack:
                        continue
                    filtered_assets.append(a)

                asset_labels = [
                    f"{a['name']} ({a['address']})" if a.get("name") and a.get("address") else (a.get("name") or a.get("address"))
                    for a in filtered_assets
                ]
                label_to_asset = dict(zip(asset_labels, filtered_assets))

                selected_labels = st.multiselect(
                    f"Selecione a(s) OLT(s) para varredura ({len(filtered_assets)} disponíveis)",
                    options=asset_labels,
                    placeholder="Escolha uma ou mais OLTs...",
                )

                scope_mode = st.radio(
                    "Escopo da Varredura",
                    [
                        "🌐 Varredura Geral (todas as placas PON ativas)",
                        "🧩 Somente uma Placa / Slot específico",
                        "🔌 Somente uma Porta PON específica",
                    ],
                    horizontal=True,
                )

                chosen_slot = None
                chosen_pon = None
                if scope_mode.startswith("🧩"):
                    chosen_slot = int(st.number_input("Número do Slot / Placa", min_value=0, max_value=32, value=1, step=1))
                elif scope_mode.startswith("🔌"):
                    sc_c1, sc_c2 = st.columns([1, 1])
                    with sc_c1:
                        chosen_slot = int(st.number_input("Número do Slot / Placa", min_value=0, max_value=32, value=1, step=1))
                    with sc_c2:
                        chosen_pon = int(st.number_input("Número da Porta PON", min_value=0, max_value=15, value=0, step=1))

                if selected_labels:
                    js_targets = []
                    for lbl in selected_labels:
                        asset = label_to_asset[lbl]
                        js_targets.append(
                            OltTarget(
                                host=asset.get("address") or asset.get("name"),
                                port=22,
                                username="",
                                password="",
                                name=asset.get("name") or asset.get("address"),
                                slot=chosen_slot,
                                port_gpon=chosen_pon,
                            )
                        )

                    if st.button(
                        f"🚀 Iniciar Varredura ({len(js_targets)} OLT(s) selecionada(s))",
                        type="primary",
                        use_container_width=True,
                        key="btn_scan_js_direct",
                    ):
                        _execute_scan_workflow(js_targets)
            else:
                st.info("Clique em **'🔄 Carregar OLTs do JumpServer'** acima para listar os equipamentos disponíveis sem precisar de planilha.")

        else:
            st.subheader("Importação da Planilha de OLTs")

            c1, c2 = st.columns([2, 1])
            with c1:
                uploaded_file = st.file_uploader(
                    "Selecione a planilha Excel com as OLTs (.xlsx)",
                    type=["xlsx"],
                    help="A planilha deve conter as colunas: IP_OLT, Usuario, Senha (e opcionais: Nome_OLT, Porta_SSH, Slot, Porta_PON).",
                )
            with c2:
                st.write("**Planilha Modelo:**")
                st.download_button(
                    label="📥 Baixar Planilha Modelo (.xlsx)",
                    data=get_template_bytes(),
                    file_name="modelo_olts.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                )

            if uploaded_file:
                try:
                    targets = read_olts_from_excel(uploaded_file)

                    # Preenche credenciais padrão se estiver em SSH Direto e campos vazios
                    if not use_jumpserver and not is_demo:
                        for t in targets:
                            if not t.username and direct_user:
                                t.username = direct_user
                            if not t.password and direct_pass:
                                t.password = direct_pass
                            if (not t.port or t.port == 22) and direct_port:
                                t.port = int(direct_port)

                    st.session_state.targets = targets
                    st.success(f"Planilha carregada com sucesso! **{len(targets)} OLT(s)** identificada(s).")

                    # Show targets table
                    target_df = pd.DataFrame(
                        [
                            {
                                "Nome": t.name or "-",
                                "IP OLT": t.host,
                                "Porta": t.port,
                                "Usuário": t.username,
                                "Slot Filtrado": t.slot if t.slot is not None else "Todos",
                                "Porta PON Filtrada": t.port_gpon if t.port_gpon is not None else "Todas",
                            }
                            for t in targets
                        ]
                    )
                    st.dataframe(target_df, use_container_width=True, hide_index=True)

                    if st.button("🚀 Iniciar Varredura de ONTs Offline", type="primary", use_container_width=True):
                        _execute_scan_workflow(targets)

                except Exception as e:
                    st.error(f"Erro ao processar a planilha: {e}")

    # Resumo das placas detectadas pelo 'display board 0' na última varredura
    if st.session_state.get("board_reports"):
        with st.expander("🧩 Placas detectadas na última varredura (display board)", expanded=False):
            for olt_label, boards in st.session_state.board_reports.items():
                pon_boards = [b for b in boards if b.get("is_pon")]
                st.markdown(f"**{olt_label}**")
                if not pon_boards:
                    st.caption("Nenhuma placa PON identificada.")
                    continue
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "Slot": b["slot"],
                                "Placa": b["board_name"],
                                "Status": b["status"],
                                "Portas PON": b["port_count"] or "auto",
                                "Varrida?": "Sim" if b["is_active"] else "Não (inativa)",
                            }
                            for b in pon_boards
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )


# ---------------- TAB 2: Revisar Clientes & Confirmar ----------------
with tab_review:
    st.subheader("Conferência de Clientes / Logins e Seleção para Limpeza")

    if st.session_state.get("last_cleanup_summary"):
        summary_info = st.session_state.last_cleanup_summary
        st.success(
            f"✅ Última rotina concluída! **{summary_info['count']} ONT(s)** processada(s) e removida(s) da listagem pendente."
        )
        if summary_info.get("history_txt"):
            st.info(f"📝 Registro obrigatório salvo em: `{summary_info['history_txt']}`")
        st.info("Acesse a aba **'3. Relatório & Rollback'** para baixar o relatório em Excel ou fazer rollback individual.")

    if not st.session_state.candidates:
        st.info("Nenhuma ONT pendente na listagem. Realize uma nova varredura na aba anterior se desejar.")
    else:
        candidates = st.session_state.candidates
        eval_cleaner = OntCleaner(client=None, backup_manager=None, settings=cleanup_settings)

        # Elegíveis pelo critério de tempo/whitelist atual
        eligible_idx = []
        for i, c in enumerate(candidates):
            is_elig, _ = eval_cleaner.evaluate_eligibility(c.ont)
            c.eligible_for_deletion = is_elig
            if not is_elig:
                c.selected_by_user = False
            else:
                eligible_idx.append(i)

        def _olt_label(o):
            return f"{o.olt_name} ({o.olt_host})" if o.olt_name else (o.olt_host or "-")

        # ---------- Filtros de Revisão ----------
        with st.expander("🔎 Filtros da Revisão (OLT / Slot / Porta PON / Busca)", expanded=True):
            f_c1, f_c2, f_c3, f_c4 = st.columns([2, 1, 1, 2])
            olt_opts = sorted({_olt_label(candidates[i].ont) for i in eligible_idx})
            with f_c1:
                sel_olts = st.multiselect("OLT", olt_opts, default=[], placeholder="Todas")
            base_idx = [i for i in eligible_idx if not sel_olts or _olt_label(candidates[i].ont) in sel_olts]

            slot_opts = sorted({candidates[i].ont.slot for i in base_idx})
            with f_c2:
                sel_slots = st.multiselect("Slot / Placa", slot_opts, default=[], placeholder="Todos")
            base_idx = [i for i in base_idx if not sel_slots or candidates[i].ont.slot in sel_slots]

            port_opts = sorted({candidates[i].ont.port for i in base_idx})
            with f_c3:
                sel_ports = st.multiselect("Porta PON", port_opts, default=[], placeholder="Todas")
            base_idx = [i for i in base_idx if not sel_ports or candidates[i].ont.port in sel_ports]

            with f_c4:
                search_txt = st.text_input("Buscar Login / SN / MAC", value="", placeholder="ex: joao.silva").strip().lower()
            if search_txt:
                base_idx = [
                    i
                    for i in base_idx
                    if search_txt
                    in " ".join(
                        [
                            candidates[i].ont.customer_login or "",
                            candidates[i].ont.description or "",
                            candidates[i].ont.sn or "",
                            candidates[i].ont.mac or "",
                        ]
                    ).lower()
                ]

            b_c1, b_c2, _ = st.columns([1, 1, 3])
            with b_c1:
                if st.button("☑️ Marcar todas filtradas", use_container_width=True):
                    for i in base_idx:
                        candidates[i].selected_by_user = True
            with b_c2:
                if st.button("⬜ Desmarcar todas filtradas", use_container_width=True):
                    for i in base_idx:
                        candidates[i].selected_by_user = False

        visible_idx = base_idx
        filters_active = bool(sel_olts or sel_slots or sel_ports or search_txt)

        # Prepare DataFrame for data_editor with ONLY candidates that match the current filter criteria
        data_rows = []
        for i in visible_idx:
            c = candidates[i]
            ont = c.ont
            data_rows.append(
                {
                    "Deletar": c.selected_by_user,
                    "OLT": _olt_label(ont),
                    "Slot": ont.slot,
                    "PON": ont.port,
                    "Local": ont.location,
                    "Login / Descrição (ERP)": ont.customer_login or ont.description or "-",
                    "Serial (SN)": ont.sn or "-",
                    "MAC": ont.mac or "-",
                    "Dias Offline": f"{int(ont.calculated_offline_days)} dias" if ont.calculated_offline_days is not None else "Nunca",
                    "Service-Ports": ", ".join(map(str, c.service_ports)) if c.service_ports else "-",
                    "Motivo Queda": ont.last_down_cause or "-",
                    "Status": "Elegível",
                    "_idx": i,
                }
            )

        if not data_rows:
            if eligible_idx and filters_active:
                st.warning("Nenhuma ONT corresponde aos filtros selecionados. Ajuste ou limpe os filtros acima.")
            else:
                st.warning(
                    f"Nenhuma ONT da varredura atende ao filtro atual (>= {int(cleanup_settings.days_offline_threshold)} dias offline)."
                )
        else:
            st.markdown(
                """
                > **Atenção:** Verifique abaixo o **Login / Descrição** de cada cliente no seu ERP para confirmar se o contrato 
                > está realmente inativo. Desmarque as caixas de seleção daquelas que **NÃO** devem ser deletadas.
                """
            )

            df_editor = pd.DataFrame(data_rows)

            edited_df = st.data_editor(
                df_editor,
                column_config={
                    "Deletar": st.column_config.CheckboxColumn(
                        "Confirmar Deleção?",
                        help="Marque para confirmar a exclusão deste equipamento",
                        default=False,
                    ),
                    "_idx": None,  # Hide internal index
                },
                disabled=[
                    "OLT",
                    "Slot",
                    "PON",
                    "Local",
                    "Login / Descrição (ERP)",
                    "Serial (SN)",
                    "MAC",
                    "Dias Offline",
                    "Service-Ports",
                    "Motivo Queda",
                    "Status",
                ],
                use_container_width=True,
                hide_index=True,
            )

            # Update candidate selections based on edited_df
            selected_count = 0
            for _, row in edited_df.iterrows():
                idx = int(row["_idx"])
                is_checked = bool(row["Deletar"])
                candidates[idx].selected_by_user = is_checked
                if is_checked:
                    selected_count += 1

            col_m1, col_m2, col_m3 = st.columns(3)
            col_m1.metric(
                f"Elegíveis (>= {int(cleanup_settings.days_offline_threshold)} dias)",
                len(eligible_idx),
            )
            col_m2.metric("Exibidas pelos Filtros", len(data_rows))
            col_m3.metric("Confirmadas p/ Exclusão", selected_count)
            if filters_active:
                st.caption("ℹ️ Somente as ONTs exibidas pelos filtros acima serão processadas na limpeza.")

            # Apenas candidatos visíveis (filtrados) e marcados entram na execução
            exec_candidates = [candidates[i] for i in visible_idx]

            st.divider()

            if selected_count == 0:
                st.warning("Nenhuma ONT selecionada para limpeza.")
            else:
                if cleanup_settings.dry_run:
                    btn_label = f"🟡 Executar SIMULAÇÃO de Limpeza ({selected_count} ONTs)"
                    btn_type = "primary"
                else:
                    btn_label = f"🔴 EXECUTAR LIMPEZA REAL NA OLT ({selected_count} ONTs)"
                    btn_type = "primary"
                    st.error("⚠️ MODO REAL ATIVADO: As ONTs selecionadas e seus service-ports serão excluídos da OLT!")

                if st.button(btn_label, type=btn_type, use_container_width=True):
                    backup_mgr = BackupManager(cleanup_settings.backup_dir, history_dir=str(HISTORY_DIR_PATH))
                    coordinator = MultiOltCoordinator(
                        backup_manager=backup_mgr,
                        settings=cleanup_settings,
                        is_demo=is_demo,
                        use_jumpserver=use_jumpserver,
                        jumpserver_host=js_host,
                        jumpserver_port=int(js_port),
                        jumpserver_user=js_user,
                        jumpserver_password=js_pass,
                        jumpserver_account=js_account,
                    )

                    targets_by_ip = {t.host: t for t in st.session_state.targets}

                    exec_status = st.empty()
                    exec_progress = st.progress(0)

                    def update_exec(msg: str):
                        exec_status.text(msg)

                    results = coordinator.execute_cleanups(
                        targets_by_ip=targets_by_ip,
                        candidates=exec_candidates,
                        progress_callback=update_exec,
                    )
                    st.session_state.results = results
                    exec_progress.progress(100)

                    # Generate reports
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    excel_report_file = os.path.join(
                        cleanup_settings.backup_dir, f"relatorio_limpeza_{timestamp}.xlsx"
                    )
                    export_cleanup_report_excel(results, excel_report_file)
                    st.session_state.excel_report_path = excel_report_file

                    session_rollback = backup_mgr.save_session_rollback(
                        [c for c in exec_candidates if c.selected_by_user and c.eligible_for_deletion]
                    )
                    st.session_state.session_rollback_path = session_rollback

                    # Registro obrigatório em .txt na pasta historico_exclusoes/
                    history_txt = backup_mgr.save_deletion_history_txt(
                        results, is_dry_run=cleanup_settings.dry_run
                    )
                    st.session_state.history_txt_path = history_txt

                    # Remove imediatamente da listagem de revisão as ONTs já deletadas com sucesso
                    deleted_keys = {
                        (r.ont.olt_host, r.ont.location)
                        for r in results
                        if r.success and r.ont_deleted
                    }
                    st.session_state.candidates = [
                        c
                        for c in st.session_state.candidates
                        if (c.ont.olt_host, c.ont.location) not in deleted_keys
                    ]
                    st.session_state.last_cleanup_summary = {
                        "count": len(deleted_keys),
                        "history_txt": history_txt,
                    }
                    st.rerun()


# ---------------- TAB 3: Relatório & Rollback ----------------
with tab_results:
    st.subheader("Relatório da Execução e Scripts de Rollback Individual")

    def _render_rollback_cards(card_results: list, key_prefix: str) -> None:
        targets_by_ip = {t.host: t for t in st.session_state.targets}
        for idx_res, res in enumerate(card_results):
            ont = res.ont
            rb_key = f"{key_prefix}_{ont.olt_host}_{ont.location}_{idx_res}"
            already_restored = st.session_state.rollback_status.get(rb_key, {}).get("ok", False)
            status_icon = "🔄 Reincluído" if already_restored else ("✅ Removido" if res.success else "❌ Falha")

            with st.expander(
                f"{status_icon} | ONT {ont.location} | Cliente: {ont.customer_login or ont.description or '-'} | SN: {ont.sn or '-'}",
                expanded=True,
            ):
                info_c1, info_c2 = st.columns([1, 1])
                with info_c1:
                    st.write(f"**OLT:** {ont.olt_name or '-'} (`{ont.olt_host or '-'}`)")
                    st.write(f"**Localização GPON:** `{ont.location}`")
                    st.write(f"**Login / Descrição:** `{ont.customer_login or ont.description or '-'}`")
                with info_c2:
                    st.write(f"**Serial (SN):** `{ont.sn or '-'}` | **MAC:** `{ont.mac or '-'}`")
                    st.write(f"**Service-Ports Removidos:** `{res.service_ports_deleted}`")
                    dias_off_str = f"{int(ont.calculated_offline_days)} dias" if ont.calculated_offline_days is not None else "Nunca"
                    st.write(f"**Tempo Offline:** {dias_off_str}")

                if res.rollback_commands:
                    with st.expander("📄 Ver Comandos CLI de Restauração", expanded=False):
                        st.code("\n".join(res.rollback_commands), language="bash")

                    btn_col1, btn_col2 = st.columns([1, 1])
                    with btn_col1:
                        exec_rb_clicked = st.button(
                            f"🔄 Reincluir Equipamento na OLT ({ont.location})",
                            key=f"exec_rb_{rb_key}",
                            type="primary",
                            use_container_width=True,
                            help="Conecta na OLT agora e executa automaticamente os comandos de rollback para readicionar esta ONT e seus service-ports.",
                        )
                    with btn_col2:
                        if res.rollback_file and os.path.exists(res.rollback_file):
                            with open(res.rollback_file, "r", encoding="utf-8") as f:
                                st.download_button(
                                    label=f"📥 Baixar Script de Rollback ({ont.location})",
                                    data=f.read(),
                                    file_name=os.path.basename(res.rollback_file),
                                    key=f"dl_rb_{rb_key}",
                                    use_container_width=True,
                                )
                        else:
                            st.download_button(
                                label=f"📥 Baixar Script de Rollback ({ont.location})",
                                data=("\n".join(res.rollback_commands) + "\n").encode("utf-8"),
                                file_name=f"rollback_{ont.location.replace('/', '_').replace(':', '_')}.txt",
                                key=f"dl_rb_{rb_key}",
                                use_container_width=True,
                            )

                    if exec_rb_clicked:
                        target_olt = targets_by_ip.get(ont.olt_host) or OltTarget(
                            host=ont.olt_host or "",
                            name=ont.olt_name or "",
                            port=int(direct_port),
                            username=direct_user,
                            password=direct_pass,
                        )
                        backup_mgr = BackupManager(cleanup_settings.backup_dir, history_dir=str(HISTORY_DIR_PATH))
                        rb_coordinator = MultiOltCoordinator(
                            backup_manager=backup_mgr,
                            settings=cleanup_settings,
                            is_demo=is_demo,
                            use_jumpserver=use_jumpserver,
                            jumpserver_host=js_host,
                            jumpserver_port=int(js_port),
                            jumpserver_user=js_user,
                            jumpserver_password=js_pass,
                            jumpserver_account=js_account,
                        )
                        rb_status_box = st.empty()
                        with st.spinner(f"Reincluindo ONT {ont.location} na OLT {target_olt.display_name}..."):
                            ok_rb, msg_rb = rb_coordinator.execute_rollback(
                                target=target_olt,
                                rollback_commands=res.rollback_commands,
                                progress_callback=lambda m: rb_status_box.text(m),
                            )
                        rb_status_box.empty()
                        st.session_state.rollback_status[rb_key] = {"ok": ok_rb, "msg": msg_rb}

                    if rb_key in st.session_state.rollback_status:
                        st_info = st.session_state.rollback_status[rb_key]
                        if st_info["ok"]:
                            st.success(f"✅ Rollback concluído para ONT {ont.location}!")
                        else:
                            st.error(f"❌ Falha no Rollback da ONT {ont.location}:")
                        st.code(st_info["msg"], language="text")

    if not st.session_state.results:
        st.info("Nenhuma execução realizada nesta sessão. Você ainda pode importar um arquivo de histórico (.txt) abaixo para fazer rollback individual.")
    else:
        results = st.session_state.results

        r_col1, r_col2, r_col3 = st.columns([1, 1, 1])
        with r_col1:
            if st.session_state.excel_report_path and os.path.exists(st.session_state.excel_report_path):
                with open(st.session_state.excel_report_path, "rb") as f:
                    st.download_button(
                        label="📊 Baixar Relatório em Excel (.xlsx)",
                        data=f.read(),
                        file_name=os.path.basename(st.session_state.excel_report_path),
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )
        with r_col2:
            if st.session_state.history_txt_path and os.path.exists(st.session_state.history_txt_path):
                with open(st.session_state.history_txt_path, "rb") as f:
                    st.download_button(
                        label="📝 Baixar Registro de Exclusões (.txt)",
                        data=f.read(),
                        file_name=os.path.basename(st.session_state.history_txt_path),
                        mime="text/plain",
                        use_container_width=True,
                    )
        with r_col3:
            if st.session_state.session_rollback_path and os.path.exists(st.session_state.session_rollback_path):
                with open(st.session_state.session_rollback_path, "rb") as f:
                    st.download_button(
                        label="📜 Baixar Rollback da Sessão (.txt)",
                        data=f.read(),
                        file_name=os.path.basename(st.session_state.session_rollback_path),
                        mime="text/plain",
                        use_container_width=True,
                    )

        st.write("---")
        st.write("### Equipamentos Processados nesta Sessão:")
        _render_rollback_cards(results, key_prefix="sess")

    # ---------- Seção de Importação de Histórico (.txt) para Rollback Individual ----------
    st.write("---")
    st.subheader("📂 Rollback Individual a partir de Registro de Exclusões (.txt)")
    st.caption(
        f"Todas as exclusões geram automaticamente um arquivo `.txt` com data e hora em `{HISTORY_DIR_PATH}`. "
        "Importe qualquer arquivo `.txt` abaixo (ou selecione um salvo localmente) para reincluir ONTs individualmente."
    )

    hist_mgr = BackupManager(cleanup_settings.backup_dir, history_dir=str(HISTORY_DIR_PATH))
    saved_history_files = hist_mgr.list_deletion_history_files()

    h_col1, h_col2 = st.columns([1, 1])
    with h_col1:
        uploaded_hist_txt = st.file_uploader(
            "Importar arquivo de registro (.txt)",
            type=["txt"],
            key="upload_history_txt",
        )
    with h_col2:
        saved_options = ["-- Selecione um registro salvo --"] + [os.path.basename(p) for p in saved_history_files]
        selected_saved_name = st.selectbox(
            f"Ou escolha da pasta historico_exclusoes/ ({len(saved_history_files)} arquivo(s))",
            options=saved_options,
            index=0,
        )

    hist_content = ""
    hist_source_label = ""
    if uploaded_hist_txt is not None:
        hist_content = uploaded_hist_txt.getvalue().decode("utf-8", errors="replace")
        hist_source_label = uploaded_hist_txt.name
    elif selected_saved_name != "-- Selecione um registro salvo --":
        chosen_path = os.path.join(str(HISTORY_DIR_PATH), selected_saved_name)
        if os.path.exists(chosen_path):
            with open(chosen_path, "r", encoding="utf-8", errors="replace") as f:
                hist_content = f.read()
            hist_source_label = selected_saved_name

    if hist_content:
        hist_meta, hist_results = BackupManager.parse_deletion_history_txt(hist_content)
        if not hist_results:
            st.warning(
                f"O arquivo `{hist_source_label}` não contém registros de ONTs no formato do NocKit."
            )
        else:
            st.success(
                f"Registro `{hist_source_label}` carregado: **{len(hist_results)} ONT(s)** "
                f"| Data/Hora: **{hist_meta.get('DATA_HORA', '-')}** | Modo: **{hist_meta.get('MODO', '-')}**"
            )
            hist_search = st.text_input(
                "🔎 Filtrar ONTs do registro (Login / SN / OLT / Localização)",
                value="",
                placeholder="ex: joao.silva, 0/1/0:1, 4857...",
                key="hist_search_input",
            ).strip().lower()

            if hist_search:
                hist_filtered = [
                    r
                    for r in hist_results
                    if hist_search
                    in " ".join(
                        [
                            r.ont.olt_name or "",
                            r.ont.olt_host or "",
                            r.ont.location,
                            r.ont.customer_login or "",
                            r.ont.description or "",
                            r.ont.sn or "",
                            r.ont.mac or "",
                        ]
                    ).lower()
                ]
            else:
                hist_filtered = hist_results

            if not hist_filtered:
                st.warning("Nenhuma ONT corresponde à busca informada.")
            else:
                _render_rollback_cards(hist_filtered, key_prefix=f"hist_{hist_source_label}")


# ---------------- TAB 4: Logs de Diagnóstico ----------------
with tab_logs:
    st.subheader("📋 Logs de Diagnóstico e Auditoria")
    st.caption(f"Caminho do arquivo de log no disco: `{LOG_FILE_PATH}`")

    col_l1, col_l2, col_l3, col_l4 = st.columns([1, 1, 1, 1])
    with col_l1:
        max_lines = st.selectbox("Exibir últimas linhas", [100, 250, 500, 1000], index=1)
    with col_l2:
        level_filter = st.selectbox("Filtrar por Nível", ["TODOS", "DEBUG", "INFO", "WARNING", "ERROR"], index=0)
    with col_l3:
        st.write("")
        refresh_logs = st.button("🔄 Atualizar Logs", use_container_width=True)
    with col_l4:
        st.write("")
        if st.button("🗑️ Limpar Arquivo de Log", use_container_width=True):
            if LOG_FILE_PATH.exists():
                LOG_FILE_PATH.write_text("", encoding="utf-8")
                st.success("Arquivo de log limpo!")

    if LOG_FILE_PATH.exists():
        try:
            raw_content = LOG_FILE_PATH.read_text(encoding="utf-8", errors="replace")
            lines = raw_content.splitlines()
            if level_filter != "TODOS":
                lines = [ln for ln in lines if f"| {level_filter}" in ln]
            tail_lines = lines[-int(max_lines):]
            display_text = "\n".join(tail_lines) if tail_lines else "(Nenhum registro encontrado para o filtro selecionado)"
            st.code(display_text, language="text")

            st.download_button(
                label="📥 Baixar Arquivo Completo (nockit.log)",
                data=raw_content.encode("utf-8"),
                file_name="nockit.log",
                mime="text/plain",
            )
        except Exception as e:
            st.error(f"Erro ao ler arquivo de log: {e}")
    else:
        st.info("O arquivo de log ainda não foi criado.")


