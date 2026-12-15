import os
import pytest
from app.models import OltTarget, OntRecord
from app.mock_client import MockOltClient
from app.pon_tools import (
    STATUS_ATENCAO,
    STATUS_CRITICO,
    STATUS_OFFLINE,
    STATUS_OK,
    STATUS_SEM_LEITURA,
    OpticalReading,
    PonSession,
    classify_rx,
    compare_online_snapshots,
    merge_optical_with_summary,
    online_ids,
    parse_ont_optical_info,
    save_cto_survey_txt,
    summarize_optical,
)

SAMPLE_OPTICAL_OUTPUT = """
  -----------------------------------------------------------------------------
  ONT    Rx       Tx       OLT Rx       Temperature  Voltage  Current  Distance
  ID     Power    Power    ONT Power    (C)          (V)      (mA)     (m)
         (dBm)    (dBm)    (dBm)
  -----------------------------------------------------------------------------
  0      -19.85   2.21     -21.40       44           3.280    11       850
  1      -25.80   2.05     -27.10       46           3.270    12       1900
  2      -28.45   1.98     -30.30       48           3.260    13       2600
  3      -6.50    2.30     -9.00        43           3.300    11       50
  4      -        -        -            -            -        -        -
  -----------------------------------------------------------------------------
"""


def test_parse_ont_optical_info():
    readings = parse_ont_optical_info(SAMPLE_OPTICAL_OUTPUT)
    assert len(readings) == 5
    assert readings[0].ont_id == 0
    assert readings[0].rx_power == pytest.approx(-19.85)
    assert readings[0].tx_power == pytest.approx(2.21)
    assert readings[0].olt_rx_power == pytest.approx(-21.40)
    assert readings[0].temperature == "44"
    assert readings[0].distance == "850"
    assert readings[4].ont_id == 4
    assert readings[4].rx_power is None


def test_classify_and_summarize_optical():
    assert classify_rx(-20.0) == STATUS_OK
    assert classify_rx(-25.0) == STATUS_OK
    assert classify_rx(-26.2) == STATUS_ATENCAO
    assert classify_rx(-27.0) == STATUS_ATENCAO
    assert classify_rx(-27.1) == STATUS_CRITICO
    assert classify_rx(-7.5) == STATUS_CRITICO
    assert classify_rx(None) == STATUS_SEM_LEITURA

    readings = parse_ont_optical_info(SAMPLE_OPTICAL_OUTPUT)
    summary_onts = [
        OntRecord(frame=0, slot=1, port=0, ont_id=0, run_state="online", sn="SN0", description="ana.login"),
        OntRecord(frame=0, slot=1, port=0, ont_id=5, run_state="offline", sn="SN5", description="fabio.off"),
    ]
    merged = merge_optical_with_summary(readings, summary_onts)
    assert len(merged) == 6
    assert merged[0].login == "ana.login"
    assert merged[5].run_state == "offline"

    summ = summarize_optical(merged)
    assert summ["measured"] == 4
    assert summ["counts"][STATUS_OK] == 1
    assert summ["counts"][STATUS_ATENCAO] == 1
    assert summ["counts"][STATUS_CRITICO] == 2
    assert summ["counts"][STATUS_SEM_LEITURA] == 1
    assert summ["counts"][STATUS_OFFLINE] == 1
    assert summ["worst"].ont_id == 2
    assert summ["out_of_range"] == 3


def test_compare_online_snapshots_for_cto_survey():
    before = [
        OntRecord(frame=0, slot=1, port=0, ont_id=0, run_state="online", sn="SN0", description="cliente.0"),
        OntRecord(frame=0, slot=1, port=0, ont_id=1, run_state="online", sn="SN1", description="cliente.1"),
        OntRecord(frame=0, slot=1, port=0, ont_id=2, run_state="online", sn="SN2", description="cliente.2"),
        OntRecord(frame=0, slot=1, port=0, ont_id=3, run_state="offline", sn="SN3", description="cliente.3"),
    ]
    # Splitter 1 removido -> nenhuma queda (porta livre)
    after_free = [
        OntRecord(frame=0, slot=1, port=0, ont_id=0, run_state="online", sn="SN0", description="cliente.0"),
        OntRecord(frame=0, slot=1, port=0, ont_id=1, run_state="online", sn="SN1", description="cliente.1"),
        OntRecord(frame=0, slot=1, port=0, ont_id=2, run_state="online", sn="SN2", description="cliente.2"),
        OntRecord(frame=0, slot=1, port=0, ont_id=3, run_state="offline", sn="SN3", description="cliente.3"),
    ]
    cmp_free = compare_online_snapshots(before, after_free)
    assert cmp_free["online_before"] == 3
    assert cmp_free["online_after"] == 3
    assert cmp_free["dropped"] == []

    # Splitter 2 removido -> ONT 2 caiu
    after_drop = [
        OntRecord(frame=0, slot=1, port=0, ont_id=0, run_state="online", sn="SN0", description="cliente.0"),
        OntRecord(frame=0, slot=1, port=0, ont_id=1, run_state="online", sn="SN1", description="cliente.1"),
        OntRecord(frame=0, slot=1, port=0, ont_id=2, run_state="offline", sn="SN2", description="cliente.2"),
        OntRecord(frame=0, slot=1, port=0, ont_id=3, run_state="offline", sn="SN3", description="cliente.3"),
    ]
    cmp_drop = compare_online_snapshots(after_free, after_drop)
    assert cmp_drop["online_before"] == 3
    assert cmp_drop["online_after"] == 2
    assert len(cmp_drop["dropped"]) == 1
    assert cmp_drop["dropped"][0].ont_id == 2
    assert cmp_drop["dropped"][0].customer_login == "cliente.2"

    # Splitter 2 recolocado -> ONT 2 voltou a ficar online
    cmp_rec = compare_online_snapshots(after_drop, after_free)
    assert cmp_rec["dropped"] == []
    assert len(cmp_rec["recovered"]) == 1
    assert cmp_rec["recovered"][0].ont_id == 2


def test_pon_session_demo_and_save_cto_survey(tmp_path):
    target = OltTarget(host="192.168.1.100", name="OLT Simulada")
    sess = PonSession(target, lambda t: MockOltClient(), is_demo=True)

    optical = sess.read_optical(slot=1, pon=0)
    assert len(optical) == 5

    snap1 = sess.read_summary(slot=1, pon=0)
    snap2 = sess.read_summary(slot=1, pon=0)
    snap3 = sess.read_summary(slot=1, pon=0)  # Na 3a leitura do demo, ONT 2 fica offline
    assert len(online_ids(snap1)) == 5
    assert len(online_ids(snap2)) == 5
    cmp3 = compare_online_snapshots(snap2, snap3)
    assert len(cmp3["dropped"]) == 1
    assert cmp3["dropped"][0].ont_id == 2
    sess.close()

    survey = {
        "target_label": target.display_name,
        "slot": 1,
        "pon": 0,
        "cto_name": "CTO-10",
        "started_at": "14/12/2026 22:00:00",
        "baseline": snap1,
        "history": [
            {
                "n": 1,
                "time": "22:01:00",
                "label": "Porta 1",
                "online_before": 5,
                "online_after": 5,
                "result": "PORTA LIVRE",
                "dropped": [],
                "recovered": [],
            },
            {
                "n": 2,
                "time": "22:02:00",
                "label": "Porta 2",
                "online_before": 5,
                "online_after": 4,
                "result": "QUEDA DETECTADA",
                "dropped": [{"ont_id": 2, "sn": "48575443AAAA0002", "login": "cliente.carla"}],
                "recovered": [],
            },
        ],
    }
    saved = save_cto_survey_txt(survey, output_dir=str(tmp_path / "levantamentos_cto"))
    assert os.path.exists(saved)
    text = open(saved, "r", encoding="utf-8").read()
    assert "NOCKIT - LEVANTAMENTO DE CANCELADOS NA CTO" in text
    assert "PORTA LIVRE" in text
    assert "cliente.carla" in text
