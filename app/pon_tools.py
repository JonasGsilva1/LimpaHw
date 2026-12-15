"""
Lógica dos módulos de acompanhamento de PON do NocKit:
- Leitura de sinal óptico (display ont optical-info <pon> all)
- Levantamento de cancelados na CTO (comparação de ONTs online entre leituras)

Este arquivo não depende do Streamlit, para poder ser testado com pytest.
"""
import os
import re
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Dict, List, Optional

from app.models import OltTarget, OntRecord
from app.parsers import parse_ont_summary

logger = logging.getLogger("nockit.pon")

# Faixas padrão de sinal óptico (Rx recebido pela ONT, em dBm)
DEFAULT_RX_OK_LIMIT = -25.0  # até -25 dBm: OK
DEFAULT_RX_CRIT_LIMIT = -27.0  # entre -25 e -27: atenção; abaixo de -27: crítico
DEFAULT_RX_MAX_LIMIT = -8.0  # acima de -8 dBm: sinal forte demais (saturação), crítico

STATUS_OK = "OK"
STATUS_ATENCAO = "ATENÇÃO"
STATUS_CRITICO = "CRÍTICO"
STATUS_SEM_LEITURA = "SEM LEITURA"
STATUS_OFFLINE = "OFFLINE"


@dataclass
class OpticalReading:
    ont_id: int
    rx_power: Optional[float] = None  # Rx recebido pela ONT (dBm)
    tx_power: Optional[float] = None  # Tx da ONT (dBm)
    olt_rx_power: Optional[float] = None  # Rx da ONT medido na OLT (dBm)
    temperature: str = ""
    voltage: str = ""
    current: str = ""
    distance: str = ""
    sn: str = ""
    login: str = ""
    run_state: str = "online"


def _to_float(value: str) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_ont_optical_info(output: str) -> List[OpticalReading]:
    """
    Interpreta a saída de `display ont optical-info <pon> all` (dentro de interface gpon 0/<slot>).
    Exemplo de linha:
      0      -20.31   2.18     -22.41       45           3.280    10       1234
    ONTs sem leitura aparecem com '-' nas colunas.
    """
    readings: List[OpticalReading] = []
    seen = set()
    num = r"(-?\d+(?:\.\d+)?|-)"
    row_re = re.compile(
        rf"^\s*(\d+)\s+{num}\s+{num}\s+{num}(?:\s+(\S+))?(?:\s+(\S+))?(?:\s+(\S+))?(?:\s+(\S+))?\s*$"
    )
    for line in output.splitlines():
        m = row_re.match(line)
        if not m:
            continue
        ont_id = int(m.group(1))
        if ont_id in seen:
            continue
        seen.add(ont_id)
        readings.append(
            OpticalReading(
                ont_id=ont_id,
                rx_power=_to_float(m.group(2)),
                tx_power=_to_float(m.group(3)),
                olt_rx_power=_to_float(m.group(4)),
                temperature=m.group(5) or "",
                voltage=m.group(6) or "",
                current=m.group(7) or "",
                distance=m.group(8) or "",
            )
        )
    return readings


def classify_rx(
    rx: Optional[float],
    ok_limit: float = DEFAULT_RX_OK_LIMIT,
    crit_limit: float = DEFAULT_RX_CRIT_LIMIT,
    max_limit: float = DEFAULT_RX_MAX_LIMIT,
) -> str:
    """Classifica o Rx da ONT em OK / ATENÇÃO / CRÍTICO / SEM LEITURA."""
    if rx is None:
        return STATUS_SEM_LEITURA
    if rx > max_limit:
        return STATUS_CRITICO
    if rx >= ok_limit:
        return STATUS_OK
    if rx >= crit_limit:
        return STATUS_ATENCAO
    return STATUS_CRITICO


def summarize_optical(
    readings: List[OpticalReading],
    ok_limit: float = DEFAULT_RX_OK_LIMIT,
    crit_limit: float = DEFAULT_RX_CRIT_LIMIT,
    max_limit: float = DEFAULT_RX_MAX_LIMIT,
) -> Dict:
    """Resumo da PON: contagens por status, média e pior sinal."""
    counts = {STATUS_OK: 0, STATUS_ATENCAO: 0, STATUS_CRITICO: 0, STATUS_SEM_LEITURA: 0, STATUS_OFFLINE: 0}
    rx_values = []
    worst: Optional[OpticalReading] = None
    for r in readings:
        if r.run_state == "offline":
            counts[STATUS_OFFLINE] += 1
            continue
        status = classify_rx(r.rx_power, ok_limit, crit_limit, max_limit)
        counts[status] += 1
        if r.rx_power is not None:
            rx_values.append(r.rx_power)
            if worst is None or r.rx_power < worst.rx_power:
                worst = r
    measured = len(rx_values)
    out_of_range = counts[STATUS_ATENCAO] + counts[STATUS_CRITICO]
    return {
        "counts": counts,
        "measured": measured,
        "avg_rx": round(sum(rx_values) / measured, 2) if measured else None,
        "worst": worst,
        "out_of_range": out_of_range,
        "out_of_range_ratio": (out_of_range / measured) if measured else 0.0,
    }


def merge_optical_with_summary(readings: List[OpticalReading], summary: List[OntRecord]) -> List[OpticalReading]:
    """Adiciona SN/login às leituras e inclui as ONTs offline (que não aparecem no optical-info)."""
    by_id = {r.ont_id: r for r in readings}
    for ont in summary:
        r = by_id.get(ont.ont_id)
        if r is None:
            if ont.run_state.lower() == "offline":
                by_id[ont.ont_id] = OpticalReading(
                    ont_id=ont.ont_id, sn=ont.sn, login=ont.display_login, run_state="offline"
                )
            continue
        r.sn = r.sn or ont.sn
        r.login = r.login or (ont.customer_login or ont.description)
        r.run_state = ont.run_state.lower() or r.run_state
    return sorted(by_id.values(), key=lambda x: x.ont_id)


def online_ids(onts: List[OntRecord]) -> set:
    return {o.ont_id for o in onts if o.run_state.lower() == "online"}


def compare_online_snapshots(previous: List[OntRecord], current: List[OntRecord]) -> Dict:
    """
    Compara duas leituras da mesma PON.
    - dropped: ONTs que estavam online na leitura anterior e não estão mais online agora
    - recovered: ONTs que não estavam online antes e agora estão online
    """
    prev_online = online_ids(previous)
    curr_online = online_ids(current)
    curr_by_id = {o.ont_id: o for o in current}
    prev_by_id = {o.ont_id: o for o in previous}

    dropped = [curr_by_id.get(i) or prev_by_id[i] for i in sorted(prev_online - curr_online)]
    recovered = [curr_by_id[i] for i in sorted(curr_online - prev_online)]
    return {
        "online_before": len(prev_online),
        "online_after": len(curr_online),
        "dropped": dropped,
        "recovered": recovered,
    }


class PonSession:
    """
    Mantém uma conexão aberta com a OLT durante o acompanhamento,
    para que cada leitura não precise reconectar no JumpServer.
    """

    def __init__(self, target: OltTarget, client_factory: Callable[[OltTarget], object], is_demo: bool = False):
        self.target = target
        self.client_factory = client_factory
        self.is_demo = is_demo
        self.client = None

    def _connect(self) -> None:
        self.client = self.client_factory(self.target)
        if self.is_demo:
            setattr(self.client, "pon_demo", True)
        self.client.connect()

    def ensure_connected(self) -> None:
        if self.client is None:
            self._connect()

    def _run(self, func):
        """Executa uma leitura; se a conexão tiver caído, reconecta uma vez e tenta de novo."""
        self.ensure_connected()
        try:
            return func()
        except Exception as e:
            logger.warning(f"Leitura falhou em {self.target.display_name} ({e}); reconectando...")
            self.close()
            self._connect()
            return func()

    def read_summary(self, slot: int, pon: int, frame: int = 0) -> List[OntRecord]:
        def _do():
            try:
                self.client.exit_interface_mode()
            except Exception:
                pass
            out = self.client.send_command(f"display ont info summary {frame}/{slot}/{pon}")
            low = out.lower()
            if "parameter error" in low or "unknown command" in low:
                out = self.client.send_command(f"display ont info summary {frame} {slot} {pon}")
            onts = parse_ont_summary(out, frame=frame, slot=slot, port=pon)
            if not onts:
                snippet = " | ".join(l.strip() for l in out.splitlines() if l.strip())[:300]
                logger.warning(f"Nenhuma ONT interpretada em {frame}/{slot}/{pon}. Saída: {snippet}")
            return onts

        return self._run(_do)

    def read_optical(self, slot: int, pon: int, frame: int = 0) -> List[OpticalReading]:
        def _do():
            self.client.enter_gpon_interface(frame, slot)
            try:
                out = self.client.send_command(f"display ont optical-info {pon} all")
            finally:
                try:
                    self.client.exit_interface_mode()
                except Exception:
                    pass
            readings = parse_ont_optical_info(out)
            if not readings:
                snippet = " | ".join(l.strip() for l in out.splitlines() if l.strip())[:300]
                logger.warning(f"Nenhuma leitura óptica interpretada em {frame}/{slot}/{pon}. Saída: {snippet}")
            return readings

        return self._run(_do)

    def close(self) -> None:
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:
                pass
        self.client = None


def save_cto_survey_txt(survey: Dict, output_dir: str = "./levantamentos_cto") -> str:
    """Salva o histórico de um levantamento de CTO em levantamentos_cto/AAAA-MM-DD_HH-MM-SS.txt."""
    os.makedirs(output_dir, exist_ok=True)
    now = datetime.now()
    base = now.strftime("%Y-%m-%d_%H-%M-%S")
    path = os.path.join(output_dir, f"{base}.txt")
    n = 1
    while os.path.exists(path):
        path = os.path.join(output_dir, f"{base}_{n}.txt")
        n += 1

    with open(path, "w", encoding="utf-8") as f:
        f.write("# ============================================================\n")
        f.write("# NOCKIT - LEVANTAMENTO DE CANCELADOS NA CTO\n")
        f.write(f"# SALVO_EM: {now.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"# OLT: {survey.get('target_label', '-')}\n")
        f.write(f"# PON: 0/{survey.get('slot')}/{survey.get('pon')}\n")
        f.write(f"# CTO: {survey.get('cto_name') or '-'}\n")
        f.write(f"# INICIO: {survey.get('started_at', '-')}\n")
        f.write(f"# ONLINE_INICIAL: {len(online_ids(survey.get('baseline', [])))}\n")
        f.write("# ============================================================\n\n")
        for item in survey.get("history", []):
            f.write(f"--- Verificação {item['n']} | {item['time']} | {item.get('label') or '-'} ---\n")
            f.write(f"Online antes: {item['online_before']} | Online depois: {item['online_after']}\n")
            f.write(f"Resultado: {item['result']}\n")
            for o in item.get("dropped", []):
                f.write(f"  QUEDA: ONT {o['ont_id']} | SN {o['sn'] or '-'} | Login {o['login'] or '-'}\n")
            for o in item.get("recovered", []):
                f.write(f"  VOLTOU: ONT {o['ont_id']} | SN {o['sn'] or '-'} | Login {o['login'] or '-'}\n")
            f.write("\n")
    logger.info(f"Levantamento de CTO salvo em: {path}")
    return path
