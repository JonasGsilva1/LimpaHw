"""
Telas (Streamlit) dos módulos de acompanhamento de PON do NocKit:
- Sinal Óptico da PON
- Levantamento de Cancelados (CTO)
"""
import io
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st

from app.backup_manager import BackupManager
from app.cleaner import MultiOltCoordinator
from app.config import CleanupSettings
from app.models import OltTarget
from app.pon_tools import (
    DEFAULT_RX_CRIT_LIMIT,
    DEFAULT_RX_MAX_LIMIT,
    DEFAULT_RX_OK_LIMIT,
    STATUS_ATENCAO,
    STATUS_CRITICO,
    STATUS_OFFLINE,
    STATUS_OK,
    STATUS_SEM_LEITURA,
    PonSession,
    classify_rx,
    compare_online_snapshots,
    merge_optical_with_summary,
    online_ids,
    save_cto_survey_txt,
    summarize_optical,
)

STATUS_LABEL = {
    STATUS_OK: "OK",
    STATUS_ATENCAO: "ATENÇÃO",
    STATUS_CRITICO: "CRÍTICO",
    STATUS_SEM_LEITURA: "SEM LEITURA",
    STATUS_OFFLINE: "OFFLINE",
}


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


@dataclass
class ConnectionContext:
    use_jumpserver: bool
    is_demo: bool
    js_host: str
    js_port: int
    js_user: str
    js_pass: str
    js_account: str
    direct_user: str
    direct_pass: str
    direct_port: int
    root_dir: Path
    log_file: Path

    def validate(self) -> Optional[str]:
        if self.is_demo:
            return None
        if self.use_jumpserver and (not self.js_host or not self.js_user or not self.js_pass):
            return "Preencha Host, Usuário e Senha do JumpServer no menu lateral."
        if not self.use_jumpserver and (not self.direct_user or not self.direct_pass):
            return "Preencha Usuário e Senha SSH da OLT no menu lateral."
        return None

    def client_factory(self):
        coordinator = MultiOltCoordinator(
            backup_manager=BackupManager(str(self.root_dir / "backups")),
            settings=CleanupSettings(),
            is_demo=self.is_demo,
            use_jumpserver=self.use_jumpserver,
            jumpserver_host=self.js_host,
            jumpserver_port=int(self.js_port),
            jumpserver_user=self.js_user,
            jumpserver_password=self.js_pass,
            jumpserver_account=self.js_account,
        )
        return coordinator.create_client


# ------------------------------------------------------------------ helpers comuns


def _render_olt_picker(prefix: str, ctx: ConnectionContext) -> Optional[OltTarget]:
    """Seleção da OLT: lista do JumpServer, IP manual (SSH direto) ou OLT simulada."""
    if ctx.is_demo:
        st.caption("Modo simulação ativo: utilizando OLT simulada local (192.168.1.100).")
        return OltTarget(host="192.168.1.100", name="OLT Simulada", username="admin", password="mock")

    if ctx.use_jumpserver:
        c1, c2 = _cols([3.5, 1.2], bottom=True, gap="medium")
        with c2:
            if st.button("Carregar OLTs", key=f"{prefix}_load_js", use_container_width=True):
                err = ctx.validate()
                if err:
                    st.error(err)
                else:
                    from app.jumpserver_client import JumpServerOltClient

                    with st.spinner("Consultando ativos no JumpServer..."):
                        try:
                            st.session_state.js_assets = JumpServerOltClient(
                                jumpserver_host=ctx.js_host,
                                jumpserver_port=int(ctx.js_port),
                                username=ctx.js_user,
                                password=ctx.js_pass,
                                system_user=ctx.js_account,
                                timeout=30,
                            ).list_assets()
                        except Exception as e:
                            st.error(f"Falha ao listar OLTs: {e}")
        assets = st.session_state.get("js_assets", [])
        manual_opt = "Digitar nome ou IP manualmente"
        labels = [f"{a['name']} ({a['address']})" if a.get("address") else a.get("name") for a in assets]
        with c1:
            choice = st.selectbox(
                f"OLT ({len(assets)} carregadas)" if assets else "OLT",
                options=labels + [manual_opt],
                key=f"{prefix}_olt_choice",
            )
        if choice == manual_opt:
            manual = st.text_input("Nome ou IP da OLT no JumpServer", key=f"{prefix}_olt_manual").strip()
            return OltTarget(host=manual, name=manual) if manual else None
        asset = assets[labels.index(choice)]
        return OltTarget(
            host=asset.get("address") or asset.get("name"),
            name=asset.get("name") or asset.get("address"),
            username="",
            password="",
        )

    c1, c2 = _cols([1, 1], gap="medium")
    with c1:
        ip = st.text_input("IP da OLT", key=f"{prefix}_olt_ip", placeholder="10.0.0.1").strip()
    with c2:
        name = st.text_input("Identificação (opcional)", key=f"{prefix}_olt_name").strip()
    if not ip:
        return None
    return OltTarget(
        host=ip,
        name=name,
        port=int(ctx.direct_port),
        username=ctx.direct_user,
        password=ctx.direct_pass,
    )


def _get_session(key: str, target: OltTarget, ctx: ConnectionContext) -> PonSession:
    """Reaproveita a conexão aberta se a OLT for a mesma; senão fecha a antiga e cria outra."""
    sess: Optional[PonSession] = st.session_state.get(key)
    if sess is not None and (sess.target.host != target.host or sess.target.name != target.name):
        sess.close()
        sess = None
    if sess is None:
        sess = PonSession(target, ctx.client_factory(), is_demo=ctx.is_demo)
        st.session_state[key] = sess
    return sess


def _close_session(key: str) -> None:
    sess: Optional[PonSession] = st.session_state.get(key)
    if sess is not None:
        sess.close()
    st.session_state[key] = None


def _render_logs_expander(ctx: ConnectionContext) -> None:
    with st.expander("Logs de diagnóstico (últimas 100 linhas)", expanded=False):
        if ctx.log_file.exists():
            lines = ctx.log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
            st.code("\n".join(lines) or "(vazio)", language="text")
        else:
            st.caption("Nenhum log registrado.")


def _ont_row(o) -> dict:
    return {"ont_id": o.ont_id, "sn": o.sn or "", "login": o.customer_login or o.description or ""}


# ------------------------------------------------------------------ Sinal óptico


def render_optical_module(ctx: ConnectionContext) -> None:
    st.markdown(
        """
        <div class="page-header-row">
            <div>
                <div class="page-title">Sinal Óptico da PON</div>
                <p class="page-subtitle">Consulta <code>display ont optical-info &lt;pon&gt; all</code> na interface GPON selecionada e avalia atenuação por ONT.</p>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        target = _render_olt_picker("opt", ctx)
        c_slot, c_pon, c_opt, c_lim = _cols([1, 1, 2.2, 1.4], bottom=True, gap="medium")
        with c_slot:
            slot = int(st.number_input("Slot", min_value=0, max_value=32, value=1, step=1, key="opt_slot"))
        with c_pon:
            pon = int(st.number_input("Porta PON", min_value=0, max_value=15, value=0, step=1, key="opt_pon"))
        with c_opt:
            with_logins = st.checkbox("Cruzar login/SN e listar ONTs offline", value=True)
        with c_lim:
            with _popover_or_expander("Faixas de sinal (dBm)"):
                ok_limit = st.number_input("Limite OK", value=DEFAULT_RX_OK_LIMIT, step=0.5, format="%.1f")
                crit_limit = st.number_input("Crítico inferior", value=DEFAULT_RX_CRIT_LIMIT, step=0.5, format="%.1f")
                max_limit = st.number_input("Crítico superior (saturação)", value=DEFAULT_RX_MAX_LIMIT, step=0.5, format="%.1f")
                st.caption(
                    f"OK: {max_limit} a {ok_limit}  ·  Atenção: {ok_limit} a {crit_limit}  ·  Crítico: < {crit_limit} ou > {max_limit}"
                )

        b1, b2 = _cols([3.5, 1.2], gap="medium")
        with b1:
            read_clicked = st.button("Ler sinal óptico", type="primary", use_container_width=True, disabled=target is None)
        with b2:
            if st.button("Encerrar sessão", key="opt_close", use_container_width=True):
                _close_session("optical_session")
                st.toast("Sessão SSH encerrada.")

    if read_clicked and target is not None:
        err = ctx.validate()
        if err:
            st.error(err)
        else:
            sess = _get_session("optical_session", target, ctx)
            with st.spinner(f"Consultando 0/{slot}/{pon} em {target.display_name}..."):
                try:
                    readings = sess.read_optical(slot, pon)
                    if with_logins:
                        readings = merge_optical_with_summary(readings, sess.read_summary(slot, pon))
                    st.session_state.optical_result = {
                        "target": target.display_name,
                        "slot": slot,
                        "pon": pon,
                        "time": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                        "readings": readings,
                    }
                except Exception as e:
                    st.error(f"Falha na leitura: {e}")

    result = st.session_state.get("optical_result")
    if result:
        readings = result["readings"]
        st.caption(f"{result['target']}  ·  PON 0/{result['slot']}/{result['pon']}  ·  {result['time']}")
        if not readings:
            st.warning("Nenhuma ONT retornada na leitura. Confira slot/PON e os logs.")
        else:
            summ = summarize_optical(readings, ok_limit, crit_limit, max_limit)
            c = summ["counts"]
            m1, m2, m3, m4, m5 = _cols(5, gap="medium")
            m1.metric("Com leitura", summ["measured"])
            m2.metric("Média Rx", f"{summ['avg_rx']} dBm" if summ["avg_rx"] is not None else "-")
            m3.metric(
                "Pior Rx",
                f"{summ['worst'].rx_power} dBm" if summ["worst"] else "-",
                f"ONT {summ['worst'].ont_id}" if summ["worst"] else None,
                delta_color="off",
            )
            m4.metric("Atenção / Crítico", f"{c[STATUS_ATENCAO]} / {c[STATUS_CRITICO]}")
            m5.metric("Offline", c[STATUS_OFFLINE])

            if summ["measured"] and summ["out_of_range_ratio"] >= 0.5:
                st.error(
                    f"PON degradada: {summ['out_of_range']} de {summ['measured']} ONTs fora da faixa. "
                    "Verifique tronco, fusão ou splitter primário."
                )
            elif c[STATUS_CRITICO]:
                st.warning(f"{c[STATUS_CRITICO]} ONT(s) em nível crítico. Demais leituras dentro da faixa.")
            elif c[STATUS_ATENCAO]:
                st.info(f"{c[STATUS_ATENCAO]} ONT(s) em faixa de atenção.")

            f_col, exp_col = _cols([3.5, 1.2], bottom=True, gap="medium")
            with f_col:
                only_bad = st.checkbox("Exibir apenas ONTs fora da faixa", value=False)

            rows = []
            for r in readings:
                status = STATUS_OFFLINE if r.run_state == "offline" else classify_rx(r.rx_power, ok_limit, crit_limit, max_limit)
                if only_bad and status not in (STATUS_ATENCAO, STATUS_CRITICO):
                    continue
                rows.append(
                    {
                        "ONT": r.ont_id,
                        "Status": STATUS_LABEL[status],
                        "Rx ONT (dBm)": r.rx_power,
                        "Rx OLT (dBm)": r.olt_rx_power,
                        "Tx ONT (dBm)": r.tx_power,
                        "Login / Descrição": r.login or "-",
                        "SN": r.sn or "-",
                        "Distância (m)": r.distance or "-",
                        "Temp (°C)": r.temperature or "-",
                    }
                )
            df = pd.DataFrame(rows)
            with exp_col:
                if rows:
                    buf = io.BytesIO()
                    df.to_excel(buf, index=False, sheet_name="Sinal Optico")
                    st.download_button(
                        "Exportar Excel",
                        data=buf.getvalue(),
                        file_name=f"sinal_optico_0-{result['slot']}-{result['pon']}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )
            st.dataframe(df, use_container_width=True, hide_index=True)

    _render_logs_expander(ctx)


# ------------------------------------------------------------------ Levantamento de cancelados (CTO)


def render_cto_module(ctx: ConnectionContext) -> None:
    st.markdown(
        """
        <div class="page-header-row">
            <div>
                <div class="page-title">Levantamento de Cancelados na CTO</div>
                <p class="page-subtitle">Registra as ONTs online da PON e compara cada desconexão de splitter feita em campo com a leitura anterior.</p>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    survey = st.session_state.get("cto_survey")

    if not survey:
        with st.container(border=True):
            target = _render_olt_picker("cto", ctx)
            c1, c2, c3 = _cols([1, 1, 2.5], gap="medium")
            with c1:
                slot = int(st.number_input("Slot", min_value=0, max_value=32, value=1, step=1, key="cto_slot"))
            with c2:
                pon = int(st.number_input("Porta PON", min_value=0, max_value=15, value=0, step=1, key="cto_pon"))
            with c3:
                cto_name = st.text_input("Identificação da CTO (opcional)", placeholder="CTO-15")

            start_clicked = st.button("Iniciar levantamento", type="primary", use_container_width=True, disabled=target is None)

        if start_clicked:
            err = ctx.validate()
            if err:
                st.error(err)
            else:
                sess = _get_session("cto_session", target, ctx)
                with st.spinner(f"Consultando ONTs em 0/{slot}/{pon} ({target.display_name})..."):
                    try:
                        onts = sess.read_summary(slot, pon)
                    except Exception as e:
                        onts = None
                        st.error(f"Falha na leitura: {e}")
                if onts is not None and not onts:
                    st.error("Nenhuma ONT retornada nessa PON. Confira slot/PON e os logs.")
                elif onts:
                    st.session_state.cto_survey = {
                        "target_label": target.display_name,
                        "slot": slot,
                        "pon": pon,
                        "cto_name": cto_name.strip(),
                        "started_at": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                        "baseline": onts,
                        "last": onts,
                        "history": [],
                        "last_result": None,
                    }
                    st.rerun()
        _render_logs_expander(ctx)
        return

    # ---- Levantamento em andamento
    baseline_online = len(online_ids(survey["baseline"]))
    last_online = len(online_ids(survey["last"]))
    st.caption(
        f"{survey['target_label']}  ·  PON 0/{survey['slot']}/{survey['pon']}  ·  "
        f"CTO: {survey['cto_name'] or '-'}  ·  Início: {survey['started_at']}"
    )
    m1, m2, m3 = _cols(3, gap="medium")
    m1.metric("Online inicial", baseline_online)
    m2.metric("Online atual", last_online, last_online - baseline_online)
    m3.metric("Verificações", len(survey["history"]))

    with st.container(border=True):
        v1, v2 = _cols([2, 3], bottom=True, gap="medium")
        with v1:
            port_label = st.text_input(
                "Identificação da porta (opcional)",
                placeholder="Porta 3",
                key=f"cto_port_label_{len(survey['history'])}",
            )
        with v2:
            verify_clicked = st.button(
                "Splitter removido — verificar novamente", type="primary", use_container_width=True
            )
        st.caption("Após o técnico desconectar o splitter na CTO, aguarde 10–15 s para atualização de estado na OLT antes de verificar.")

    if verify_clicked:
        sess: Optional[PonSession] = st.session_state.get("cto_session")
        if sess is None:
            st.error("Sessão com a OLT perdida. Encerre o levantamento e inicie novamente.")
        else:
            with st.spinner("Consultando estado atual da PON..."):
                try:
                    current = sess.read_summary(survey["slot"], survey["pon"])
                except Exception as e:
                    current = None
                    st.error(f"Falha na leitura: {e}")
            if current is not None and not current:
                st.error("Leitura retornou vazia e foi descartada por segurança. Tente novamente.")
            elif current:
                cmp = compare_online_snapshots(survey["last"], current)
                result = "PORTA LIVRE" if not cmp["dropped"] else "QUEDA DETECTADA"
                entry = {
                    "n": len(survey["history"]) + 1,
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "label": port_label.strip(),
                    "online_before": cmp["online_before"],
                    "online_after": cmp["online_after"],
                    "dropped": [_ont_row(o) for o in cmp["dropped"]],
                    "recovered": [_ont_row(o) for o in cmp["recovered"]],
                    "result": result,
                }
                survey["history"].append(entry)
                survey["last"] = current
                survey["last_result"] = entry
                st.rerun()

    last = survey.get("last_result")
    if last:
        label = f" ({last['label']})" if last["label"] else ""
        if last["result"] == "PORTA LIVRE":
            st.success(
                f"Verificação {last['n']}{label} — PORTA LIVRE: nenhuma ONT ficou offline desde a última leitura."
            )
        else:
            st.error(
                f"Verificação {last['n']}{label} — QUEDA DETECTADA: {len(last['dropped'])} ONT(s) ficou(aram) offline. Recoloque o splitter."
            )
            st.dataframe(
                pd.DataFrame(
                    [{"ONT": d["ont_id"], "SN": d["sn"] or "-", "Login / Descrição": d["login"] or "-"} for d in last["dropped"]]
                ),
                use_container_width=True,
                hide_index=True,
            )
        if last["recovered"]:
            st.info(
                "Voltaram a ficar online: "
                + ", ".join(f"ONT {r['ont_id']} ({r['login'] or r['sn'] or '-'})" for r in last["recovered"])
            )

    if survey["history"]:
        st.markdown("##### Histórico")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "#": h["n"],
                        "Hora": h["time"],
                        "Porta": h["label"] or "-",
                        "Antes": h["online_before"],
                        "Depois": h["online_after"],
                        "Resultado": h["result"],
                        "Quedas": ", ".join(f"ONT {d['ont_id']} ({d['login'] or d['sn'] or '-'})" for d in h["dropped"]) or "-",
                    }
                    for h in survey["history"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    with st.expander("ONTs da PON na última leitura", expanded=False):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "ONT": o.ont_id,
                        "Estado": o.run_state.lower(),
                        "SN": o.sn or "-",
                        "Login / Descrição": o.customer_login or o.description or "-",
                    }
                    for o in survey["last"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    f1, f2 = _cols([1, 1], gap="medium")
    with f1:
        if st.button("Salvar registro (.txt)", use_container_width=True, disabled=not survey["history"]):
            path = save_cto_survey_txt(survey, str(ctx.root_dir / "levantamentos_cto"))
            st.session_state.cto_saved_path = path
    with f2:
        if st.button("Encerrar levantamento", use_container_width=True):
            _close_session("cto_session")
            st.session_state.cto_survey = None
            st.session_state.cto_saved_path = None
            st.rerun()

    saved = st.session_state.get("cto_saved_path")
    if saved and os.path.exists(saved):
        st.caption(f"Salvo em: {saved}")
        with open(saved, "rb") as f:
            st.download_button("Baixar registro (.txt)", data=f.read(), file_name=os.path.basename(saved), mime="text/plain")

    _render_logs_expander(ctx)
