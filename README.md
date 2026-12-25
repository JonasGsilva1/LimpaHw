# NocKit - Suíte de Ferramentas para NOC (OLTs Huawei GPON)

Aplicação em Python criada para facilitar a rotina operacional do NOC em OLTs Huawei (família **SmartAX MA5600, MA5608T, MA5680T, MA5800, MA5800-X7**), com suporte nativo tanto a **JumpServer / Bastion PAM** (porta 2222) quanto a **SSH Direto**.

---

## 🧩 Módulos Disponíveis no Painel

### 1. 🧹 Limpeza de ONTs Offline
- **Seleção Direta via JumpServer ou Planilha Excel:** Carregue automaticamente todas as OLTs disponíveis no seu JumpServer (escolhendo varredura geral, por placa/slot ou por porta PON específica) ou importe uma planilha `.xlsx`.
- **Descoberta Inteligente de Placas (`display board 0`):** Identifica apenas slots com placas PON ativas e a quantidade exata de portas de cada modelo antes de iniciar a varredura.
- **Conferência de Contratos & Filtros:** Filtra por OLT, Slot/Placa, Porta PON e texto (Login/SN/MAC) para validar no ERP antes de excluir.
- **Rotina Segura com Backup & Rollback em 1 Clique:**
  1. `display current-configuration ont 0/{slot}/{port} {ont_id}` (salva backup completo)
  2. `undo service-port <id>`
  3. `interface gpon 0/{slot}` -> `ont delete {port} {ont_id}`
- **Registro Obrigatório em `.txt` (`historico_exclusoes/`):** Toda exclusão gera automaticamente um arquivo `AAAA-MM-DD_HH-MM-SS.txt` que pode ser reimportado a qualquer momento para **reincluir uma ONT individualmente com 1 clique**.

### 2. 📶 Sinal Óptico da PON
- Seleciona a OLT, entra em `config` -> `interface gpon 0/{slot}` e executa `display ont optical-info {pon} all`.
- Classifica cada ONT por faixa configurável (padrão: **🟢 OK** até `-25 dBm`, **🟡 Atenção** entre `-25` e `-27 dBm`, **🔴 Crítico** abaixo de `-27 dBm` ou acima de `-8 dBm`).
- Destaca automaticamente quando **a PON inteira está com sinal alto** (indicando atenuação em tronco, fusão ou splitter primário) versus casos isolados de cliente.
- Cruza com `display ont info summary` para exibir **Login/SN** e ONTs offline, com exportação em `.xlsx`.

### 3. 🔌 Levantamento de Cancelados na CTO
- Pensado para o atendimento em tempo real junto ao técnico de rua quando a CTO está cheia:
  1. Executa `display ont info summary 0/{slot}/{pon}` e registra a **leitura inicial** de clientes online na PON.
  2. A cada splitter desconectado pelo técnico na CTO, basta clicar em **"🔄 Splitter removido — verificar novamente"**.
  3. O sistema compara com a última leitura:
     - **Nenhuma ONT caiu:** sinaliza em verde **✅ PORTA LIVRE** para o técnico utilizar.
     - **Alguma ONT caiu:** alerta em vermelho **❌ QUEDA DETECTADA**, listando exatamente o `ONT ID`, `SN` e `Login` do cliente afetado para recolocar o splitter.
  4. Mantém a sessão SSH aberta para respostas rápidas (1–2 s por verificação) e permite salvar todo o histórico do levantamento em `.txt` (`levantamentos_cto/`).

---

## 🖥️ Como Iniciar a Interface Web

### No Windows 10 / 11 (`.bat` com auto-instalação portátil)
- **Iniciar Serviço:** Dê dois cliques em **`iniciar_nockit.bat`** (na primeira execução detecta proxy corporativo, baixa automaticamente um Python 3.12 portátil sem precisar de Administrador caso o PC não tenha Python, instala as dependências e abre `http://localhost:8501`). Em caso de falha de rede, o diagnóstico completo fica em `logs\instalacao.log`.
- **Finalizar Serviço:** Dê dois cliques em **`parar_nockit.bat`**.
- **PC Corporativo com Internet/Firewall Totalmente Bloqueado (Modo Offline):** Em qualquer computador com internet livre, execute **`baixar_pacotes_offline.bat`**. Ele criará as pastas `python_portatil\` e `pacotes_offline\` dentro do projeto — basta copiar a pasta inteira (via rede ou pen-drive) para o PC corporativo e abrir `iniciar_nockit.bat` (instalará 100% offline).

### Ou via Terminal
```powershell
uv run streamlit run app/web_app.py
```
*(ou `uv run python main.py --web`)*

---

## 💻 Uso via Terminal (CLI - Limpeza em Lote)

```powershell
# Gerar planilha modelo (modelo_olts.xlsx):
uv run python main.py --gerar-modelo

# Simulação via JumpServer:
uv run python main.py --jumpserver --js-host jump.seuprovedor.com.br --excel modelo_olts.xlsx --time 30 --unit dias

# Modo Demonstração (sem OLT real):
uv run python main.py --demo --time 1 --unit meses
```

---

## 🧪 Testes Automatizados

```powershell
uv run pytest
```
