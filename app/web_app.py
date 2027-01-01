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

import importlib
from datetime import datetime
import pandas as pd
import streamlit as st

try:
    from app.config import CleanupSettings, update_env_file
except ImportError:
    import app.config
    importlib.reload(app.config)
    from app.config import CleanupSettings, update_env_file

from app.models import OltTarget
from app.excel_manager import (
    create_template_excel,
    read_olts_from_excel,
    export_cleanup_report_excel,
)
from app.backup_manager import BackupManager
from app.cleaner import MultiOltCoordinator, OntCleaner

st.set_page_config(
    page_title="NocKit · Huawei GPON",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _cols(spec, bottom: bool = False, gap: str = "medium"):
    kwargs = {"gap": gap}
    if bottom:
        kwargs["vertical_alignment"] = "bottom"
    try:
        return st.columns(spec, **kwargs)
    except TypeError:
        return st.columns(spec)


def _popover_or_expander(label: str):
    if hasattr(st, "popover"):
        return st.popover(label, use_container_width=True)
    return st.expander(label, expanded=False)


def _apply_streamlit_theme(is_dark: bool) -> bool:
    """Atualiza o tema nativo do Streamlit em memória sem alterar arquivos rastreados pelo Git."""
    desired_base = "dark" if is_dark else "light"
    palette = (
        {
            "theme.base": "dark",
            "theme.primaryColor": "#2563EB",
            "theme.backgroundColor": "#111315",
            "theme.secondaryBackgroundColor": "#171A1E",
            "theme.textColor": "#E5E7EB",
            "theme.borderColor": "#2A2F37",
            "theme.dataframeBorderColor": "#2A2F37",
            "theme.dataframeHeaderBackgroundColor": "#1A1E24",
            "theme.showWidgetBorder": True,
            "theme.showSidebarBorder": True,
        }
        if is_dark
        else {
            "theme.base": "light",
            "theme.primaryColor": "#1D4ED8",
            "theme.backgroundColor": "#FFFFFF",
            "theme.secondaryBackgroundColor": "#F6F7F9",
            "theme.textColor": "#111827",
            "theme.borderColor": "#D1D5DB",
            "theme.dataframeBorderColor": "#E5E7EB",
            "theme.dataframeHeaderBackgroundColor": "#F3F4F6",
            "theme.showWidgetBorder": True,
            "theme.showSidebarBorder": True,
        }
    )
    changed = st._config.get_option("theme.base") != desired_base
    if changed:
        for opt_key, opt_val in palette.items():
            try:
                st._config.set_option(opt_key, opt_val)
            except Exception:
                pass
    return changed


if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = os.getenv("UI_THEME", "dark").strip().lower() != "light"

if _apply_streamlit_theme(st.session_state.dark_mode):
    st.rerun()

_is_dark = st.session_state.dark_mode
_fg_primary = "#F3F4F6" if _is_dark else "#111827"
_fg_muted = "#9CA3AF" if _is_dark else "#6B7280"
_border_col = "#2A2F37" if _is_dark else "#E5E7EB"
_surface_col = "#171A1E" if _is_dark else "#F6F7F9"
_pill_bg = "#1E242D" if _is_dark else "#EEF2F6"

st.markdown(
    f"""
    <style>
    #MainMenu {{visibility: hidden !important; display: none !important;}}
    footer {{visibility: hidden !important; display: none !important;}}
    header[data-testid="stHeader"] {{visibility: hidden !important; height: 0 !important; margin: 0 !important; padding: 0 !important;}}
    .stDeployButton, [data-testid="stToolbar"], [data-testid="stToolbarActions"],
    [data-testid="stDecoration"], [data-testid="stStatusWidget"], .stAppToolbar {{
        display: none !important; visibility: hidden !important;
    }}

    /* Aproveitamento real de largura em monitores Desktop (1080p / Ultrawide) sem vazios laterais gigantes */
    [data-testid="stMainBlockContainer"],
    .main .block-container,
    [data-testid="stAppViewBlockContainer"] {{
        max-width: 100% !important;
        width: 100% !important;
        padding-top: 1.5rem !important;
        padding-left: 2.5rem !important;
        padding-right: 2.5rem !important;
        padding-bottom: 2.5rem !important;
    }}

    /* Menu lateral com largura confortável no Desktop e sem espaço morto no topo */
    section[data-testid="stSidebar"] {{
        width: 296px !important;
        min-width: 296px !important;
        border-right: 1px solid {_border_col};
    }}
    section[data-testid="stSidebar"] > div:first-child {{
        width: 296px !important;
    }}
    [data-testid="stSidebarHeader"] {{
        min-height: 0 !important;
        height: 1.5rem !important;
        padding: 0.35rem 0.75rem 0 0.75rem !important;
    }}
    [data-testid="stSidebarUserContent"],
    section[data-testid="stSidebar"] .block-container {{
        padding: 0.5rem 1.25rem 1.5rem 1.25rem !important;
    }}

    /* Ajuste responsivo para telas menores */
    @media (max-width: 1200px) {{
        [data-testid="stMainBlockContainer"],
        .main .block-container {{
            padding-left: 1.5rem !important;
            padding-right: 1.5rem !important;
        }}
        section[data-testid="stSidebar"] {{
            width: 264px !important;
            min-width: 264px !important;
        }}
        section[data-testid="stSidebar"] > div:first-child {{
            width: 264px !important;
        }}
    }}

    .brand-header {{
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 0.35rem;
    }}
    .brand-title {{
        font-size: 19px;
        font-weight: 600;
        letter-spacing: -0.02em;
        color: {_fg_primary};
    }}
    .brand-tag {{
        font-size: 11px;
        font-weight: 500;
        letter-spacing: 0.05em;
        text-transform: uppercase;
        color: {_fg_muted};
        background: {_pill_bg};
        border: 1px solid {_border_col};
        padding: 2px 7px;
        border-radius: 4px;
    }}
    .sidebar-section {{
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        color: {_fg_muted};
        margin: 1rem 0 0.45rem 0;
    }}
    .page-header-row {{
        display: flex;
        align-items: flex-end;
        justify-content: space-between;
        gap: 1rem;
        flex-wrap: wrap;
        margin-bottom: 1.15rem;
    }}
    .page-title {{
        font-size: 22px;
        font-weight: 600;
        letter-spacing: -0.02em;
        color: {_fg_primary};
        margin: 0 0 4px 0;
        line-height: 1.25;
    }}
    .page-subtitle {{
        font-size: 13.5px;
        color: {_fg_muted};
        margin: 0;
    }}
    .status-pill {{
        font-size: 12px;
        font-weight: 500;
        font-variant-numeric: tabular-nums;
        color: {_fg_primary};
        background: {_surface_col};
        border: 1px solid {_border_col};
        padding: 6px 12px;
        border-radius: 6px;
        white-space: nowrap;
    }}

    /* Cards bordered nativos (st.container(border=True)) com superfície destacada e respiro interno */
    [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"][style*="border"],
    [data-testid="stVerticalBlockBorderWrapper"] {{
        background: {_surface_col};
        border-radius: 8px !important;
        padding: 1.25rem 1.5rem !important;
    }}

    [data-testid="stMetric"] {{
        background: {_surface_col};
        border: 1px solid {_border_col};
        border-radius: 8px;
        padding: 12px 16px;
        font-variant-numeric: tabular-nums;
    }}
    [data-testid="stMetricValue"] {{
        font-size: 24px !important;
        font-weight: 600 !important;
    }}

    /* Espaçamento das abas no Desktop */
    .stTabs [data-baseweb="tab-list"] {{
        gap: 1.75rem;
        margin-bottom: 0.85rem;
    }}
    .stTabs [data-baseweb="tab"] {{
        padding-top: 0.6rem;
        padding-bottom: 0.6rem;
        font-size: 14px;
        font-weight: 500;
    }}

    [data-testid="stDataFrame"], [data-testid="stExpander"] {{
        font-variant-numeric: tabular-nums;
    }}
    .stButton > button, [data-testid="stPopover"] > button {{
        border-radius: 6px;
        font-weight: 500;
    }}
    hr {{
        margin: 1rem 0 !important;
        border-color: {_border_col} !important;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

# Initialize Session State
for _k, _v in {
    "candidates": [],
    "targets": [],
    "results": [],
    "excel_report_path": None,
    "session_rollback_path": None,
    "scan_errors": [],
    "rollback_status": {},
    "board_reports": {},
    "js_assets": [],
    "history_txt_path": None,
    "last_cleanup_summary": None,
}.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v


def get_template_bytes() -> bytes:
    template_path = "modelo_olts.xlsx"
    if not os.path.exists(template_path):
        create_template_excel(template_path)
    with open(template_path, "rb") as f:
        return f.read()


# ======================== MENU LATERAL (LARGURA CONFORTÁVEL, CAMPOS 100%) ========================
with st.sidebar:
    st.markdown(
        '<div class="brand-header"><span class="brand-title">NocKit</span>'
        '<span class="brand-tag">Huawei GPON</span></div>',
        unsafe_allow_html=True,
    )

    st.markdown('<div class="sidebar-section">Módulo</div>', unsafe_allow_html=True)
    MODULE_CLEANUP = "Limpeza de ONTs"
    MODULE_OPTICAL = "Sinal Óptico"
    MODULE_CTO = "Levantamento CTO"
    selected_module = st.radio(
        "Módulo",
        [MODULE_CLEANUP, MODULE_OPTICAL, MODULE_CTO],
        key="nockit_module",
        label_visibility="collapsed",
    )
    is_cleanup_module = selected_module == MODULE_CLEANUP

    st.divider()
    st.markdown('<div class="sidebar-section">Conexão</div>', unsafe_allow_html=True)

    saved_js_enabled = os.getenv("JUMPSERVER_ENABLED", "true").lower() in ("true", "1", "yes")
    conn_options = ["JumpServer (Bastion)", "SSH Direto", "Simulação"]
    conn_method = st.selectbox(
        "Modo de acesso",
        conn_options,
        index=0 if saved_js_enabled else 1,
    )

    use_jumpserver = conn_method.startswith("JumpServer")
    is_demo = conn_method == "Simulação"

    js_host = os.getenv("JUMPSERVER_HOST", "")
    js_port = int(os.getenv("JUMPSERVER_PORT", "2222"))
    js_user = ""
    js_pass = ""
    js_account = os.getenv("JUMPSERVER_ACCOUNT", "")

    direct_user = ""
    direct_pass = ""
    direct_port = int(os.getenv("OLT_PORT", "22"))
    direct_timeout = int(os.getenv("OLT_TIMEOUT", "30"))

    save_conn_clicked = False

    if use_jumpserver:
        js_host = st.text_input(
            "Host Bastion",
            value=js_host,
            placeholder="jump.provedor.com.br",
        )
        js_user = st.text_input("Usuário", value="", placeholder="seu.login")
        js_pass = st.text_input("Senha", type="password", value="")

        with _popover_or_expander("Opções avançadas"):
            js_port = st.number_input("Porta SSH Bastion", value=js_port, step=1)
            js_account = st.text_input(
                "Conta de sistema da OLT",
                value=js_account,
                placeholder="auth.olt (opcional)",
            )
            save_conn_clicked = st.button("Salvar host e porta padrão", key="save_js_btn", use_container_width=True)
        st.caption("Usuário e senha valem apenas nesta sessão.")

    elif not is_demo:
        direct_user = st.text_input("Usuário SSH", value="", placeholder="admin")
        direct_pass = st.text_input("Senha SSH", type="password", value="")

        with _popover_or_expander("Opções avançadas"):
            direct_port = st.number_input("Porta SSH", value=direct_port, step=1)
            direct_timeout = st.number_input("Timeout (segundos)", value=direct_timeout, step=5)
            save_conn_clicked = st.button("Salvar porta e timeout", key="save_direct_btn", use_container_width=True)
        st.caption("Usuário e senha valem apenas nesta sessão.")

    else:
        st.caption("OLT simulada local ativa (sem conexão SSH externa).")

    if save_conn_clicked:
        if use_jumpserver:
            update_env_file(
                {
                    "JUMPSERVER_ENABLED": "true",
                    "JUMPSERVER_HOST": js_host.strip(),
                    "JUMPSERVER_PORT": str(int(js_port)),
                    "JUMPSERVER_USER": "",
                    "JUMPSERVER_PASSWORD": "",
                    "JUMPSERVER_ACCOUNT": js_account.strip(),
                },
                str(ROOT_DIR / ".env"),
            )
        else:
            update_env_file(
                {
                    "JUMPSERVER_ENABLED": "false",
                    "OLT_USERNAME": "",
                    "OLT_PASSWORD": "",
                    "OLT_PORT": str(int(direct_port)),
                    "OLT_TIMEOUT": str(int(direct_timeout)),
                },
                str(ROOT_DIR / ".env"),
            )
        st.toast("Parâmetros de conexão salvos.")

    st.divider()
    dark_choice = st.toggle("Modo escuro", value=st.session_state.dark_mode)
    if dark_choice != st.session_state.dark_mode:
        st.session_state.dark_mode = dark_choice
        update_env_file({"UI_THEME": "dark" if dark_choice else "light"}, str(ROOT_DIR / ".env"))
        _apply_streamlit_theme(dark_choice)
        st.rerun()


# ======================== ROTEAMENTO DOS MÓDULOS ========================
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


# ======================== MÓDULO: LIMPEZA DE ONTs ========================
saved_time_val = int(float(os.getenv("CLEANUP_TIME_VALUE", "30")))
saved_time_unit = os.getenv("CLEANUP_TIME_UNIT", "Dias").capitalize()
unit_options = ["Dias", "Semanas", "Meses"]
unit_idx = unit_options.index(saved_time_unit) if saved_time_unit in unit_options else 0

del_never_default = os.getenv("CLEANUP_DELETE_NEVER_CONNECTED", "false").lower() in ("true", "1", "yes")
whitelist_default = os.getenv("CLEANUP_WHITELIST", "VIP, DEDICADO, GOVERNO, EMPRESA, TESTE")

header_placeholder = st.empty()

with st.container(border=True):
    p_c1, p_c2, p_c3, p_c4 = _cols([1.1, 1.2, 2.2, 1.5], bottom=True, gap="medium")
    with p_c1:
        time_val = st.number_input("Inatividade mínima", min_value=1, value=saved_time_val, step=1, format="%d")
    with p_c2:
        time_unit = st.selectbox("Unidade", unit_options, index=unit_idx)
    with p_c3:
        mode_choice = st.selectbox(
            "Modo de operação",
            ["Simulação (Dry-Run)", "Execução real na OLT"],
            index=0,
            help="No modo Simulação nenhum comando destrutivo é enviado à OLT.",
        )

    cleanup_settings = CleanupSettings()
    cleanup_settings.set_time_threshold(int(time_val), time_unit)
    cleanup_settings.dry_run = mode_choice.startswith("Simulação")

    with p_c4:
        with _popover_or_expander("Regras e Whitelist"):
            del_never = st.checkbox(
                "Incluir ONTs que nunca subiram",
                value=del_never_default,
            )
            whitelist_input = st.text_input(
                "Termos protegidos (Whitelist)",
                value=whitelist_default,
                help="Termos separados por vírgula que bloqueiam a remoção.",
            )
            if st.button("Salvar regras padrão", use_container_width=True):
                update_env_file(
                    {
                        "CLEANUP_TIME_VALUE": str(int(time_val)),
                        "CLEANUP_TIME_UNIT": time_unit,
                        "CLEANUP_DELETE_NEVER_CONNECTED": str(del_never).lower(),
                        "CLEANUP_WHITELIST": whitelist_input,
                    },
                    str(ROOT_DIR / ".env"),
                )
                st.toast("Regras padrão salvas.")

cleanup_settings.delete_never_connected = del_never
cleanup_settings.description_whitelist = [
    w.strip().upper() for w in whitelist_input.split(",") if w.strip()
]

_mode_pill = "Simulação (Dry-Run)" if cleanup_settings.dry_run else "Execução Real"
header_placeholder.markdown(
    f"""
    <div class="page-header-row">
        <div>
            <div class="page-title">Limpeza de ONTs Offline</div>
            <p class="page-subtitle">Varredura de portas GPON, conferência de login no ERP e remoção segura com backup e rollback individual.</p>
        </div>
        <div class="status-pill">Corte &ge; {int(cleanup_settings.days_offline_threshold)} dias &nbsp;&middot;&nbsp; {_mode_pill}</div>
    </div>
    """,
    unsafe_allow_html=True,
)

_pending_count = len(st.session_state.candidates)
_review_tab_label = f"Revisão ({_pending_count})" if _pending_count else "Revisão"

tab_scan, tab_review, tab_results, tab_logs = st.tabs(
    ["Varredura", _review_tab_label, "Relatório e Rollback", "Logs"]
)

# ---------------- TAB 1: Varredura ----------------
with tab_scan:
    def _execute_scan_workflow(scan_targets: list) -> None:
        if use_jumpserver and not is_demo and (not js_host or not js_user or not js_pass):
            st.error("Preencha Host, Usuário e Senha do JumpServer no menu lateral antes de iniciar.")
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

        candidates = coordinator.scan_all(
            scan_targets,
            progress_callback=lambda msg: status_text.caption(msg),
        )
        st.session_state.targets = scan_targets
        st.session_state.candidates = candidates
        st.session_state.scan_errors = coordinator.scan_errors
        st.session_state.board_reports = coordinator.board_reports
        st.session_state.last_cleanup_summary = None
        progress_bar.progress(100)
        status_text.empty()

        if coordinator.scan_errors:
            for err in coordinator.scan_errors:
                st.error(err)
            st.caption("Consulte a aba 'Logs' para inspecionar o retorno completo do JumpServer/OLT.")

        if candidates:
            st.success(f"Varredura concluída: {len(candidates)} ONT(s) elegível(is). Prossiga na aba 'Revisão'.")
        elif not coordinator.scan_errors:
            st.info("Varredura concluída sem erros: 0 ONTs atenderam ao critério de corte.")

    with st.container(border=True):
        if is_demo:
            d_c1, d_c2 = _cols([3, 1], bottom=True)
            with d_c1:
                st.caption("Modo simulação ativo: executa a rotina sobre uma OLT simulada local (192.168.1.100, Slot 1, PON 0).")
            with d_c2:
                run_demo = st.button("Executar varredura simulada", type="primary", use_container_width=True)
            if run_demo:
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
            source_mode = "Planilha Excel (.xlsx)"
            if use_jumpserver:
                source_mode = st.radio(
                    "Origem das OLTs",
                    ["JumpServer (seleção direta)", "Planilha Excel (.xlsx)"],
                    horizontal=True,
                )

            if use_jumpserver and source_mode.startswith("JumpServer"):
                j_col1, j_col2 = _cols([4, 1.2], bottom=True, gap="medium")
                with j_col1:
                    js_query_hint = st.text_input(
                        "Filtro inicial no JumpServer (opcional)",
                        value="",
                        placeholder="Deixe vazio para listar todos os ativos ou digite ex: OLT",
                    )
                with j_col2:
                    load_js_btn = st.button("Carregar OLTs", type="primary", use_container_width=True)

                if load_js_btn:
                    if not js_host or not js_user or not js_pass:
                        st.error("Preencha Host, Usuário e Senha do JumpServer no menu lateral.")
                    else:
                        from app.jumpserver_client import JumpServerOltClient

                        with st.spinner(f"Listando ativos disponíveis em {js_host}..."):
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
                                if not assets:
                                    st.warning("Nenhum ativo retornado pelo JumpServer. Verifique a aba 'Logs'.")
                            except Exception as e:
                                st.error(f"Falha ao listar OLTs: {e}")

                if st.session_state.js_assets:
                    st.divider()
                    flt_c1, flt_c2 = _cols([4, 1.2], bottom=True, gap="medium")
                    with flt_c1:
                        local_asset_filter = st.text_input(
                            "Filtrar lista carregada",
                            value="",
                            placeholder="Nome, IP ou comentário",
                        ).strip().lower()
                    with flt_c2:
                        only_olt_name = st.checkbox("Somente 'OLT'", value=False)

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

                    sel_c1, sel_c2 = _cols([2.5, 2], gap="medium")
                    with sel_c1:
                        selected_labels = st.multiselect(
                            f"OLTs para varredura ({len(filtered_assets)} disponíveis)",
                            options=asset_labels,
                            placeholder="Selecione uma ou mais OLTs",
                        )
                    with sel_c2:
                        scope_mode = st.selectbox(
                            "Escopo da varredura",
                            [
                                "Geral (todas as placas PON ativas)",
                                "Slot específico",
                                "Porta PON específica",
                            ],
                        )

                    chosen_slot = None
                    chosen_pon = None
                    if scope_mode == "Slot específico":
                        s_col, _ = _cols([1, 3])
                        with s_col:
                            chosen_slot = int(st.number_input("Slot", min_value=0, max_value=32, value=1, step=1))
                    elif scope_mode == "Porta PON específica":
                        sc_c1, sc_c2, _ = _cols([1, 1, 2], gap="medium")
                        with sc_c1:
                            chosen_slot = int(st.number_input("Slot", min_value=0, max_value=32, value=1, step=1))
                        with sc_c2:
                            chosen_pon = int(st.number_input("Porta PON", min_value=0, max_value=15, value=0, step=1))

                    if selected_labels:
                        js_targets = [
                            OltTarget(
                                host=label_to_asset[lbl].get("address") or label_to_asset[lbl].get("name"),
                                port=22,
                                username="",
                                password="",
                                name=label_to_asset[lbl].get("name") or label_to_asset[lbl].get("address"),
                                slot=chosen_slot,
                                port_gpon=chosen_pon,
                            )
                            for lbl in selected_labels
                        ]

                        if st.button(
                            f"Iniciar varredura ({len(js_targets)} OLT selecionada)" if len(js_targets) == 1 else f"Iniciar varredura ({len(js_targets)} OLTs selecionadas)",
                            type="primary",
                            use_container_width=True,
                            key="btn_scan_js_direct",
                        ):
                            _execute_scan_workflow(js_targets)
                else:
                    st.caption("Clique em 'Carregar OLTs' para buscar os equipamentos disponíveis no seu JumpServer.")

            else:
                c1, c2 = _cols([3.5, 1.2], bottom=True, gap="medium")
                with c1:
                    uploaded_file = st.file_uploader(
                        "Planilha de OLTs (.xlsx)",
                        type=["xlsx"],
                        help="Colunas aceitas: IP_OLT, Nome_OLT, Porta_SSH, Usuario, Senha, Slot, Porta_PON.",
                    )
                with c2:
                    st.download_button(
                        label="Baixar planilha modelo",
                        data=get_template_bytes(),
                        file_name="modelo_olts.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )

                if uploaded_file:
                    try:
                        targets = read_olts_from_excel(uploaded_file)

                        if not use_jumpserver and not is_demo:
                            for t in targets:
                                if not t.username and direct_user:
                                    t.username = direct_user
                                if not t.password and direct_pass:
                                    t.password = direct_pass
                                if (not t.port or t.port == 22) and direct_port:
                                    t.port = int(direct_port)

                        st.session_state.targets = targets
                        st.caption(f"{len(targets)} OLT(s) identificada(s) na planilha.")

                        target_df = pd.DataFrame(
                            [
                                {
                                    "Nome": t.name or "-",
                                    "IP": t.host,
                                    "Porta": t.port,
                                    "Usuário": t.username or "-",
                                    "Slot": t.slot if t.slot is not None else "Todos",
                                    "PON": t.port_gpon if t.port_gpon is not None else "Todas",
                                }
                                for t in targets
                            ]
                        )
                        st.dataframe(target_df, use_container_width=True, hide_index=True)

                        if st.button("Iniciar varredura", type="primary", use_container_width=True):
                            _execute_scan_workflow(targets)

                    except Exception as e:
                        st.error(f"Erro ao ler planilha: {e}")

    if st.session_state.get("board_reports"):
        with st.expander("Placas PON detectadas na última varredura (display board)", expanded=False):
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
                                "Portas": b["port_count"] or "auto",
                                "Varrida": "Sim" if b["is_active"] else "Não (inativa)",
                            }
                            for b in pon_boards
                        ]
                    ),
                    use_container_width=True,
                    hide_index=True,
                )


# ---------------- TAB 2: Revisão ----------------
with tab_review:
    if st.session_state.get("last_cleanup_summary"):
        summary_info = st.session_state.last_cleanup_summary
        msg = f"Última execução: {summary_info['count']} ONT(s) processada(s) e removida(s) da fila."
        if summary_info.get("history_txt"):
            msg += f" Registro salvo em {summary_info['history_txt']}."
        st.success(msg)

    if not st.session_state.candidates:
        st.caption("Nenhuma ONT pendente para revisão. Execute uma varredura na aba 'Varredura'.")
    else:
        candidates = st.session_state.candidates
        eval_cleaner = OntCleaner(client=None, backup_manager=None, settings=cleanup_settings)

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

        with st.container(border=True):
            f_c1, f_c2, f_c3, f_c4 = _cols([2.2, 1, 1, 2.2], gap="medium")
            olt_opts = sorted({_olt_label(candidates[i].ont) for i in eligible_idx})
            with f_c1:
                sel_olts = st.multiselect("OLT", olt_opts, default=[], placeholder="Todas")
            base_idx = [i for i in eligible_idx if not sel_olts or _olt_label(candidates[i].ont) in sel_olts]

            slot_opts = sorted({candidates[i].ont.slot for i in base_idx})
            with f_c2:
                sel_slots = st.multiselect("Slot", slot_opts, default=[], placeholder="Todos")
            base_idx = [i for i in base_idx if not sel_slots or candidates[i].ont.slot in sel_slots]

            port_opts = sorted({candidates[i].ont.port for i in base_idx})
            with f_c3:
                sel_ports = st.multiselect("Porta PON", port_opts, default=[], placeholder="Todas")
            base_idx = [i for i in base_idx if not sel_ports or candidates[i].ont.port in sel_ports]

            with f_c4:
                search_txt = st.text_input("Buscar Login / SN / MAC", value="", placeholder="joao.silva").strip().lower()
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

            b_c1, b_c2, b_info = _cols([1.1, 1.1, 3.5], bottom=True, gap="medium")
            with b_c1:
                if st.button("Marcar filtradas", use_container_width=True):
                    for i in base_idx:
                        candidates[i].selected_by_user = True
            with b_c2:
                if st.button("Desmarcar filtradas", use_container_width=True):
                    for i in base_idx:
                        candidates[i].selected_by_user = False
            with b_info:
                st.caption("Confira o login de cada cliente no ERP e desmarque contratos ativos antes de confirmar.")

        visible_idx = base_idx
        filters_active = bool(sel_olts or sel_slots or sel_ports or search_txt)

        data_rows = []
        for i in visible_idx:
            c = candidates[i]
            ont = c.ont
            data_rows.append(
                {
                    "Remover": c.selected_by_user,
                    "OLT": _olt_label(ont),
                    "Slot": ont.slot,
                    "PON": ont.port,
                    "Local": ont.location,
                    "Login / Descrição (ERP)": ont.customer_login or ont.description or "-",
                    "Serial (SN)": ont.sn or "-",
                    "MAC": ont.mac or "-",
                    "Dias Offline": f"{int(ont.calculated_offline_days)} dias" if ont.calculated_offline_days is not None else "Nunca",
                    "Service-Ports": ", ".join(map(str, c.service_ports)) if c.service_ports else "-",
                    "Causa Queda": ont.last_down_cause or "-",
                    "_idx": i,
                }
            )

        if not data_rows:
            if eligible_idx and filters_active:
                st.warning("Nenhuma ONT corresponde aos filtros aplicados.")
            else:
                st.warning(
                    f"Nenhuma ONT atende ao corte atual (>= {int(cleanup_settings.days_offline_threshold)} dias offline)."
                )
        else:
            edited_df = st.data_editor(
                pd.DataFrame(data_rows),
                column_config={
                    "Remover": st.column_config.CheckboxColumn(
                        "Remover",
                        help="Marque para incluir na remoção",
                        default=False,
                    ),
                    "_idx": None,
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
                    "Causa Queda",
                ],
                use_container_width=True,
                hide_index=True,
            )

            selected_count = 0
            for _, row in edited_df.iterrows():
                idx = int(row["_idx"])
                is_checked = bool(row["Remover"])
                candidates[idx].selected_by_user = is_checked
                if is_checked:
                    selected_count += 1

            col_m1, col_m2, col_m3 = _cols(3, gap="medium")
            col_m1.metric(f"Elegíveis (>= {int(cleanup_settings.days_offline_threshold)}d)", len(eligible_idx))
            col_m2.metric("Visíveis no filtro", len(data_rows))
            col_m3.metric("Selecionadas para remoção", selected_count)
            if filters_active:
                st.caption("Somente as ONTs visíveis no filtro atual entram nesta execução.")

            exec_candidates = [candidates[i] for i in visible_idx]

            if selected_count > 0:
                if cleanup_settings.dry_run:
                    btn_label = f"Executar simulação ({selected_count} ONTs)"
                else:
                    btn_label = f"Executar remoção real na OLT ({selected_count} ONTs)"
                    st.warning("Execução real selecionada: as ONTs marcadas e seus service-ports serão removidos da OLT.")

                if st.button(btn_label, type="primary", use_container_width=True):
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

                    results = coordinator.execute_cleanups(
                        targets_by_ip=targets_by_ip,
                        candidates=exec_candidates,
                        progress_callback=lambda m: exec_status.caption(m),
                    )
                    st.session_state.results = results
                    exec_progress.progress(100)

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

                    history_txt = backup_mgr.save_deletion_history_txt(
                        results, is_dry_run=cleanup_settings.dry_run
                    )
                    st.session_state.history_txt_path = history_txt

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


# ---------------- TAB 3: Relatório e Rollback ----------------
with tab_results:
    def _render_rollback_cards(card_results: list, key_prefix: str) -> None:
        targets_by_ip = {t.host: t for t in st.session_state.targets}
        for idx_res, res in enumerate(card_results):
            ont = res.ont
            rb_key = f"{key_prefix}_{ont.olt_host}_{ont.location}_{idx_res}"
            already_restored = st.session_state.rollback_status.get(rb_key, {}).get("ok", False)
            status_tag = "REINCLUÍDO" if already_restored else ("REMOVIDO" if res.success else "FALHA")

            with st.expander(
                f"[{status_tag}]  {ont.location}  ·  {ont.customer_login or ont.description or '-'}  ·  SN {ont.sn or '-'}",
                expanded=False,
            ):
                info_c1, info_c2 = _cols([1, 1], gap="medium")
                with info_c1:
                    st.write(f"**OLT:** {ont.olt_name or '-'} (`{ont.olt_host or '-'}`)")
                    st.write(f"**Localização:** `{ont.location}`")
                    st.write(f"**Login / Descrição:** `{ont.customer_login or ont.description or '-'}`")
                with info_c2:
                    st.write(f"**SN:** `{ont.sn or '-'}`  ·  **MAC:** `{ont.mac or '-'}`")
                    st.write(f"**Service-Ports:** `{res.service_ports_deleted}`")
                    dias_off_str = f"{int(ont.calculated_offline_days)} dias" if ont.calculated_offline_days is not None else "Nunca"
                    st.write(f"**Inatividade:** {dias_off_str}")

                if res.rollback_commands:
                    st.code("\n".join(res.rollback_commands), language="bash")

                    btn_col1, btn_col2 = _cols([1, 1], gap="medium")
                    with btn_col1:
                        exec_rb_clicked = st.button(
                            f"Reincluir na OLT ({ont.location})",
                            key=f"exec_rb_{rb_key}",
                            type="primary",
                            use_container_width=True,
                        )
                    with btn_col2:
                        if res.rollback_file and os.path.exists(res.rollback_file):
                            with open(res.rollback_file, "r", encoding="utf-8") as f:
                                st.download_button(
                                    label="Baixar comandos (.txt)",
                                    data=f.read(),
                                    file_name=os.path.basename(res.rollback_file),
                                    key=f"dl_rb_{rb_key}",
                                    use_container_width=True,
                                )
                        else:
                            st.download_button(
                                label="Baixar comandos (.txt)",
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
                        with st.spinner(f"Reincluindo {ont.location} em {target_olt.display_name}..."):
                            ok_rb, msg_rb = rb_coordinator.execute_rollback(
                                target=target_olt,
                                rollback_commands=res.rollback_commands,
                                progress_callback=lambda m: rb_status_box.caption(m),
                            )
                        rb_status_box.empty()
                        st.session_state.rollback_status[rb_key] = {"ok": ok_rb, "msg": msg_rb}

                    if rb_key in st.session_state.rollback_status:
                        st_info = st.session_state.rollback_status[rb_key]
                        if st_info["ok"]:
                            st.success(f"Rollback concluído para {ont.location}.")
                        else:
                            st.error(f"Falha no rollback de {ont.location}.")
                        st.code(st_info["msg"], language="text")

    if st.session_state.results:
        results = st.session_state.results
        r_col1, r_col2, r_col3 = _cols([1, 1, 1], gap="medium")
        with r_col1:
            if st.session_state.excel_report_path and os.path.exists(st.session_state.excel_report_path):
                with open(st.session_state.excel_report_path, "rb") as f:
                    st.download_button(
                        label="Exportar relatório (.xlsx)",
                        data=f.read(),
                        file_name=os.path.basename(st.session_state.excel_report_path),
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )
        with r_col2:
            if st.session_state.history_txt_path and os.path.exists(st.session_state.history_txt_path):
                with open(st.session_state.history_txt_path, "rb") as f:
                    st.download_button(
                        label="Baixar registro (.txt)",
                        data=f.read(),
                        file_name=os.path.basename(st.session_state.history_txt_path),
                        mime="text/plain",
                        use_container_width=True,
                    )
        with r_col3:
            if st.session_state.session_rollback_path and os.path.exists(st.session_state.session_rollback_path):
                with open(st.session_state.session_rollback_path, "rb") as f:
                    st.download_button(
                        label="Baixar rollback da sessão (.txt)",
                        data=f.read(),
                        file_name=os.path.basename(st.session_state.session_rollback_path),
                        mime="text/plain",
                        use_container_width=True,
                    )

        st.markdown("##### Sessão atual")
        _render_rollback_cards(results, key_prefix="sess")

    with st.container(border=True):
        st.markdown("##### Restaurar a partir de registro anterior (.txt)")
        st.caption(f"Pasta local de registros automáticos: {HISTORY_DIR_PATH}")

        hist_mgr = BackupManager(cleanup_settings.backup_dir, history_dir=str(HISTORY_DIR_PATH))
        saved_history_files = hist_mgr.list_deletion_history_files()

        h_col1, h_col2 = _cols([1, 1], gap="medium")
        with h_col1:
            uploaded_hist_txt = st.file_uploader(
                "Importar arquivo .txt",
                type=["txt"],
                key="upload_history_txt",
            )
        with h_col2:
            saved_options = ["-- Selecionar registro local --"] + [os.path.basename(p) for p in saved_history_files]
            selected_saved_name = st.selectbox(
                f"Registros salvos ({len(saved_history_files)})",
                options=saved_options,
                index=0,
            )

        hist_content = ""
        hist_source_label = ""
        if uploaded_hist_txt is not None:
            hist_content = uploaded_hist_txt.getvalue().decode("utf-8", errors="replace")
            hist_source_label = uploaded_hist_txt.name
        elif selected_saved_name != "-- Selecionar registro local --":
            chosen_path = os.path.join(str(HISTORY_DIR_PATH), selected_saved_name)
            if os.path.exists(chosen_path):
                with open(chosen_path, "r", encoding="utf-8", errors="replace") as f:
                    hist_content = f.read()
                hist_source_label = selected_saved_name

        if hist_content:
            hist_meta, hist_results = BackupManager.parse_deletion_history_txt(hist_content)
            if not hist_results:
                st.warning(f"O arquivo `{hist_source_label}` não contém registros válidos do NocKit.")
            else:
                st.caption(
                    f"{hist_source_label}  ·  {len(hist_results)} ONT(s)  ·  "
                    f"Data: {hist_meta.get('DATA_HORA', '-')}  ·  Modo: {hist_meta.get('MODO', '-')}"
                )
                hist_search = st.text_input(
                    "Filtrar registro (Login / SN / OLT / Localização)",
                    value="",
                    placeholder="joao.silva, 0/1/0:1...",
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
                    st.warning("Nenhuma ONT corresponde à busca.")
                else:
                    _render_rollback_cards(hist_filtered, key_prefix=f"hist_{hist_source_label}")


# ---------------- TAB 4: Logs ----------------
with tab_logs:
    with st.container(border=True):
        col_l1, col_l2, col_l3, col_l4 = _cols([1.2, 1.2, 1, 1], bottom=True, gap="medium")
        with col_l1:
            max_lines = st.selectbox("Últimas linhas", [100, 250, 500, 1000], index=1)
        with col_l2:
            level_filter = st.selectbox("Nível", ["TODOS", "DEBUG", "INFO", "WARNING", "ERROR"], index=0)
        with col_l3:
            st.button("Atualizar", use_container_width=True)
        with col_l4:
            if st.button("Limpar log", use_container_width=True):
                if LOG_FILE_PATH.exists():
                    LOG_FILE_PATH.write_text("", encoding="utf-8")
                    st.toast("Arquivo de log limpo.")

        st.caption(f"Caminho: {LOG_FILE_PATH}")

        if LOG_FILE_PATH.exists():
            try:
                raw_content = LOG_FILE_PATH.read_text(encoding="utf-8", errors="replace")
                lines = raw_content.splitlines()
                if level_filter != "TODOS":
                    lines = [ln for ln in lines if f"| {level_filter}" in ln]
                tail_lines = lines[-int(max_lines):]
                display_text = "\n".join(tail_lines) if tail_lines else "(Sem registros para o filtro selecionado)"
                st.code(display_text, language="text")

                st.download_button(
                    label="Baixar nockit.log",
                    data=raw_content.encode("utf-8"),
                    file_name="nockit.log",
                    mime="text/plain",
                )
            except Exception as e:
                st.error(f"Erro ao ler log: {e}")
        else:
            st.caption("O arquivo de log ainda não foi criado.")
