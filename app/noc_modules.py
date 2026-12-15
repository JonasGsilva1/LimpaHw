"""
Telas (Streamlit) dos módulos de acompanhamento de PON do NocKit:
- 📶 Sinal Óptico da PON
- 🔌 Levantamento de Cancelados (CTO)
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

STATUS_ICON = {
    STATUS_OK: "🟢 OK",
    STATUS_ATENCAO: "🟡 ATENÇÃO",
    STATUS_CRITICO: "🔴 CRÍTICO",
    STATUS_SEM_LEITURA: "⚪ SEM LEITURA",
    STATUS_OFFLINE: "⚫ OFFLINE",
}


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
            return "Informe o Host, Usuário e Senha do JumpServer na barra lateral esquerda."
        if not self.use_jumpserver and (not self.direct_user or not self.direct_pass):
            return "Informe o Usuário e a Senha SSH da OLT na barra lateral esquerda."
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
        st.info("🧪 Modo Demonstração: usando uma OLT simulada.")
        return OltTarget(host="192.168.1.100", name="OLT Simulada", username="admin", password="mock")

    if ctx.use_jumpserver:
        c1, c2 = st.columns([3, 1])
        with c2:
            st.write("")
            st.write("")
            if st.button("🔄 Carregar OLTs do JumpServer", key=f"{prefix}_load_js", use_container_width=True):
                err = ctx.validate()
                if err:
                    st.error(f"⚠️ {err}")
                else:
                    from app.jumpserver_client import JumpServerOltClient

                    with st.spinner("Listando equipamentos disponíveis no JumpServer..."):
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
                            st.error(f"❌ Erro ao listar OLTs: {e}")
        assets = st.session_state.get("js_assets", [])
        manual_opt = "✏️ Digitar nome/IP manualmente"
        labels = [f"{a['name']} ({a['address']})" if a.get("address") else a.get("name") for a in assets]
        with c1:
            choice = st.selectbox(
                f"OLT ({len(assets)} carregada(s) do JumpServer)",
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

    c1, c2 = st.columns([1, 1])
    with c1:
        ip = st.text_input("IP da OLT", key=f"{prefix}_olt_ip", placeholder="ex: 10.0.0.1").strip()
    with c2:
        name = st.text_input("Nome da OLT (opcional)", key=f"{prefix}_olt_name").strip()
    if not ip:
        return None
    return OltTarget(
        host=ip,
        name=name,
        port=int(ctx.direct_port),
        username=ctx.direct_user,
        password=ctx.direct_pass,
    )


def _render_slot_pon(prefix: str):
    c1, c2 = st.columns([1, 1])
    with c1:
        slot = int(st.number_input("Slot / Placa", min_value=0, max_value=32, value=1, step=1, key=f"{prefix}_slot"))
    with c2:
        pon = int(st.number_input("Porta PON", min_value=0, max_value=15, value=0, step=1, key=f"{prefix}_pon"))
    return slot, pon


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
    with st.expander("📋 Logs de Diagnóstico (últimas 100 linhas)", expanded=False):
        if ctx.log_file.exists():
            lines = ctx.log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
            st.code("\n".join(lines) or "(vazio)", language="text")
        else:
            st.caption("Nenhum log gerado ainda.")


def _ont_row(o) -> dict:
    return {"ont_id": o.ont_id, "sn": o.sn or "", "login": o.customer_login or o.description or ""}


# ------------------------------------------------------------------ 📶 Sinal óptico


def render_optical_module(ctx: ConnectionContext) -> None:
    st.subheader("📶 Acompanhamento de Sinal Óptico da PON")
    st.caption(
        "Executa `config` → `interface gpon 0/<slot>` → `display ont optical-info <pon> all` "
        "e classifica o sinal recebido por cada ONT."
    )

    target = _render_olt_picker("opt", ctx)
    slot, pon = _render_slot_pon("opt")

    with st.expander("⚙️ Faixas de sinal (Rx da ONT, em dBm)", expanded=False):
        t1, t2, t3 = st.columns(3)
        with t1:
            ok_limit = st.number_input("OK até", value=DEFAULT_RX_OK_LIMIT, step=0.5, format="%.1f")
        with t2:
            crit_limit = st.number_input("Crítico abaixo de", value=DEFAULT_RX_CRIT_LIMIT, step=0.5, format="%.1f")
        with t3:
            max_limit = st.number_input("Crítico acima de (saturação)", value=DEFAULT_RX_MAX_LIMIT, step=0.5, format="%.1f")
        st.caption(f"🟢 OK: {max_limit} a {ok_limit} | 🟡 Atenção: {ok_limit} a {crit_limit} | 🔴 Crítico: abaixo de {crit_limit} ou acima de {max_limit}")

    with_logins = st.checkbox(
        "Trazer login/SN dos clientes e ONTs offline (executa também `display ont info summary`)", value=True
    )

    b1, b2 = st.columns([3, 1])
    with b1:
        read_clicked = st.button("📶 Ler sinal óptico da PON", type="primary", use_container_width=True, disabled=target is None)
    with b2:
        if st.button("⏏️ Encerrar conexão", key="opt_close", use_container_width=True):
            _close_session("optical_session")
            st.success("Conexão encerrada.")

    if read_clicked and target is not None:
        err = ctx.validate()
        if err:
            st.error(f"⚠️ {err}")
        else:
            sess = _get_session("optical_session", target, ctx)
            with st.spinner(f"Lendo sinal óptico de 0/{slot}/{pon} em {target.display_name}..."):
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
                    st.error(f"❌ Erro na leitura: {e}")

    result = st.session_state.get("optical_result")
    if result:
        readings = result["readings"]
        st.markdown(f"**Leitura:** {result['target']} — PON `0/{result['slot']}/{result['pon']}` — {result['time']}")
        if not readings:
            st.warning("Nenhuma ONT retornada na leitura. Verifique slot/PON e os logs abaixo.")
        else:
            summ = summarize_optical(readings, ok_limit, crit_limit, max_limit)
            c = summ["counts"]
            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("ONTs com leitura", summ["measured"])
            m2.metric("Média Rx", f"{summ['avg_rx']} dBm" if summ["avg_rx"] is not None else "-")
            m3.metric(
                "Pior Rx",
                f"{summ['worst'].rx_power} dBm" if summ["worst"] else "-",
                f"ONT {summ['worst'].ont_id}" if summ["worst"] else None,
                delta_color="off",
            )
            m4.metric("🟡 Atenção / 🔴 Crítico", f"{c[STATUS_ATENCAO]} / {c[STATUS_CRITICO]}")
            m5.metric("⚫ Offline", c[STATUS_OFFLINE])

            if summ["measured"] and summ["out_of_range_ratio"] >= 0.5:
                st.error(
                    f"🚨 {summ['out_of_range']} de {summ['measured']} ONTs fora da faixa: a PON inteira está com sinal alto. "
                    "Isso costuma indicar problema no tronco, fusão ou splitter primário, e não em um cliente isolado."
                )
            elif c[STATUS_CRITICO]:
                st.warning(f"⚠️ {c[STATUS_CRITICO]} ONT(s) em nível crítico. O restante da PON está dentro da faixa.")
            elif c[STATUS_ATENCAO]:
                st.info(f"ℹ️ {c[STATUS_ATENCAO]} ONT(s) em atenção. Nenhuma crítica.")
            else:
                st.success("✅ Todas as ONTs com leitura estão dentro da faixa.")

            only_bad = st.checkbox("Mostrar apenas ONTs fora da faixa", value=False)
            rows = []
            for r in readings:
                status = STATUS_OFFLINE if r.run_state == "offline" else classify_rx(r.rx_power, ok_limit, crit_limit, max_limit)
                if only_bad and status not in (STATUS_ATENCAO, STATUS_CRITICO):
                    continue
                rows.append(
                    {
                        "ONT ID": r.ont_id,
                        "Status": STATUS_ICON[status],
                        "Rx ONT (dBm)": r.rx_power,
                        "Rx na OLT (dBm)": r.olt_rx_power,
                        "Tx ONT (dBm)": r.tx_power,
                        "Login / Descrição": r.login or "-",
                        "SN": r.sn or "-",
                        "Distância (m)": r.distance or "-",
                        "Temp (°C)": r.temperature or "-",
                    }
                )
            df = pd.DataFrame(rows)
            st.dataframe(df, use_container_width=True, hide_index=True)

            if rows:
                buf = io.BytesIO()
                df.to_excel(buf, index=False, sheet_name="Sinal Optico")
                st.download_button(
                    "📥 Exportar leitura (.xlsx)",
                    data=buf.getvalue(),
                    file_name=f"sinal_optico_0-{result['slot']}-{result['pon']}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )

    _render_logs_expander(ctx)


# ------------------------------------------------------------------ 🔌 Levantamento de cancelados (CTO)


def render_cto_module(ctx: ConnectionContext) -> None:
    st.subheader("🔌 Levantamento de Cancelados na CTO")
    st.caption(
        "Acompanha a retirada de splitters junto ao técnico: tira uma leitura inicial da PON e, a cada splitter removido, "
        "compara com a leitura anterior para saber se algum cliente caiu."
    )

    survey = st.session_state.get("cto_survey")

    if not survey:
        target = _render_olt_picker("cto", ctx)
        slot, pon = _render_slot_pon("cto")
        cto_name = st.text_input("Identificação da CTO (opcional)", placeholder="ex: CTO-15 Rua das Flores")

        if st.button("📸 Iniciar levantamento (leitura inicial)", type="primary", use_container_width=True, disabled=target is None):
            err = ctx.validate()
            if err:
                st.error(f"⚠️ {err}")
            else:
                sess = _get_session("cto_session", target, ctx)
                with st.spinner(f"Lendo ONTs de 0/{slot}/{pon} em {target.display_name}..."):
                    try:
                        onts = sess.read_summary(slot, pon)
                    except Exception as e:
                        onts = None
                        st.error(f"❌ Erro na leitura: {e}")
                if onts is not None and not onts:
                    st.error("Nenhuma ONT retornada nessa PON. Confira slot/PON e os logs abaixo.")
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
    st.markdown(
        f"**OLT:** {survey['target_label']} | **PON:** `0/{survey['slot']}/{survey['pon']}` | "
        f"**CTO:** {survey['cto_name'] or '-'} | **Início:** {survey['started_at']}"
    )
    m1, m2, m3 = st.columns(3)
    m1.metric("Online na leitura inicial", baseline_online)
    m2.metric("Online na última leitura", last_online, last_online - baseline_online)
    m3.metric("Verificações feitas", len(survey["history"]))

    st.info(
        "⏱️ A OLT pode levar alguns segundos para marcar a ONT como offline. "
        "Peça ao técnico para retirar o splitter, aguarde uns 10–15 s e então clique em verificar."
    )

    v1, v2 = st.columns([2, 3])
    with v1:
        port_label = st.text_input(
            "Porta / splitter removido",
            placeholder="ex: Porta 3",
            key=f"cto_port_label_{len(survey['history'])}",
        )
    with v2:
        st.write("")
        st.write("")
        verify_clicked = st.button(
            "🔄 Splitter removido — verificar novamente", type="primary", use_container_width=True
        )

    if verify_clicked:
        sess: Optional[PonSession] = st.session_state.get("cto_session")
        if sess is None:
            st.error("A conexão com a OLT foi perdida. Encerre o levantamento e inicie novamente.")
        else:
            with st.spinner("Lendo ONTs da PON novamente..."):
                try:
                    current = sess.read_summary(survey["slot"], survey["pon"])
                except Exception as e:
                    current = None
                    st.error(f"❌ Erro na leitura: {e}")
            if current is not None and not current:
                st.error(
                    "⚠️ A leitura voltou vazia (nenhuma ONT interpretada). Por segurança ela foi descartada; "
                    "tente verificar novamente e confira os logs."
                )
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
                f"✅ Verificação {last['n']}{label}: nenhuma ONT caiu desde a leitura anterior. "
                "**A porta da CTO está livre** e pode ser liberada ao técnico."
            )
        else:
            st.error(
                f"❌ Verificação {last['n']}{label}: **{len(last['dropped'])} dispositivo(s) ficou(aram) offline** "
                "após a retirada. Peça ao técnico para recolocar o splitter."
            )
            st.dataframe(
                pd.DataFrame(
                    [{"ONT ID": d["ont_id"], "SN": d["sn"] or "-", "Login / Descrição": d["login"] or "-"} for d in last["dropped"]]
                ),
                use_container_width=True,
                hide_index=True,
            )
        if last["recovered"]:
            st.info(
                "🔁 Voltaram a ficar online desde a leitura anterior: "
                + ", ".join(f"ONT {r['ont_id']} ({r['login'] or r['sn'] or '-'})" for r in last["recovered"])
            )

    if survey["history"]:
        st.markdown("#### Histórico do levantamento")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "#": h["n"],
                        "Hora": h["time"],
                        "Porta / splitter": h["label"] or "-",
                        "Online antes": h["online_before"],
                        "Online depois": h["online_after"],
                        "Resultado": ("✅ " if h["result"] == "PORTA LIVRE" else "❌ ") + h["result"],
                        "Quedas": ", ".join(f"ONT {d['ont_id']} ({d['login'] or d['sn'] or '-'})" for d in h["dropped"]) or "-",
                    }
                    for h in survey["history"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    with st.expander("📋 ONTs da PON na última leitura", expanded=False):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "ONT ID": o.ont_id,
                        "Estado": "🟢 online" if o.run_state.lower() == "online" else "⚫ offline",
                        "SN": o.sn or "-",
                        "Login / Descrição": o.customer_login or o.description or "-",
                    }
                    for o in survey["last"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    f1, f2 = st.columns([1, 1])
    with f1:
        if st.button("💾 Salvar levantamento (.txt)", use_container_width=True, disabled=not survey["history"]):
            path = save_cto_survey_txt(survey, str(ctx.root_dir / "levantamentos_cto"))
            st.session_state.cto_saved_path = path
    with f2:
        if st.button("🏁 Encerrar levantamento", use_container_width=True):
            _close_session("cto_session")
            st.session_state.cto_survey = None
            st.session_state.cto_saved_path = None
            st.rerun()

    saved = st.session_state.get("cto_saved_path")
    if saved and os.path.exists(saved):
        st.success(f"Levantamento salvo em `{saved}`")
        with open(saved, "rb") as f:
            st.download_button("📥 Baixar levantamento (.txt)", data=f.read(), file_name=os.path.basename(saved), mime="text/plain")

    _render_logs_expander(ctx)
